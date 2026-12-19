"""Named search and display entries outside the original contextual POI scope."""

import unicodedata

import geopandas as gpd
from shapely import STRtree
from shapely.geometry import Point

from safetynavigation.alltheplaces_extract import ARCHIVE, RELEASE
from safetynavigation.api.geography import PUBLIC_LICENSES
from safetynavigation.enrichment_sources import read_json
from safetynavigation.location_inventory import (
    candidate,
    joined,
    osm_details,
    overture_details,
    place_feature,
)
from safetynavigation.osm_features import PROJECT, UTM, element_geometry, poi_category
from safetynavigation.place_matching import (
    deduplicate,
    match_family,
    normalized_name,
    text,
    upstream_keys,
)

SCHOOLS = {
    "school",
    "primary_school",
    "elementary_school",
    "middle_school",
    "high_school",
    "secondary_school",
    "kindergarten",
    "preschool",
    "international_school",
    "prep_school",
}
COLLEGES = {"college", "university", "college_university", "community_college"}
COMPLEXES = {"mall", "shopping_centre", "shopping_center", "shopping_mall", "commercial_complex"}
LANDMARKS = {
    "park",
    "stadium",
    "museum",
    "monument",
    "memorial",
    "viewpoint",
    "botanical_garden",
    "public_square",
    "tourist_attraction",
    "cinema",
    "movie_theater",
}
PUBLIC = {"community_centre", "community_center", "library", "post_office", "fire_station"}
MORE_COMMERCE = {
    "personal_or_beauty_service",
    "hair_salon",
    "beauty_salon",
    "tailor",
    "dry_cleaning",
    "printing_service",
    "auto_repair",
    "automotive_service",
    "auto_dealer",
    "vehicle_dealer",
    "bank_or_credit_union",
    "fitness_studio",
    "gym",
    "hotel",
    "hotel_or_motel",
}


def supplemental_category(values):
    choice = category(values)
    if choice:
        return choice
    if values & {"grocery", "grocer", "supermarket", "grocery_store", "hypermarket"}:
        return "supermarket"
    if values & {"bakery", "ice_cream", "ice_cream_shop", "tea_house", "tea_room"}:
        return "food_drink"
    if values & {
        "doctor",
        "doctors",
        "dentist",
        "dental_clinic",
        "outpatient_care_facility",
        "diagnostics_imaging_or_lab_service",
    }:
        return "clinic"
    if values & MORE_COMMERCE:
        return "other_commercial"
    return None


def category(values):
    if values & SCHOOLS:
        return "school"
    if values & COLLEGES:
        return "college"
    if values & COMPLEXES:
        return "commercial_complex"
    if values & PUBLIC:
        return "public_facility"
    if values & {"bus_station", "train_station", "railway_station", "metro_station"}:
        return "transit"
    if values & LANDMARKS:
        return "landmark"
    return None


def osm_search_category(tags):
    kind = supplemental_category(
        {
            tags.get(key)
            for key in ("amenity", "historic", "leisure", "shop", "tourism", "healthcare")
        }
    )
    if kind:
        return kind
    if tags.get("shop") in {"vacant", "empty", "closed"}:
        return None
    mapped = poi_category(tags)
    if mapped == "food_drink_market":
        return "food_drink"
    if mapped == "shop" and tags.get("shop") == "convenience":
        return "convenience"
    if mapped in {"shop", "hospital", "clinic", "pharmacy", "police", "transit"}:
        return mapped
    if tags.get("amenity") == "bank" or tags.get("office") not in {None, "no", "vacant"}:
        return "other_commercial"
    return None


def osm_places(elements, boundary):
    for element in elements:
        tags = element.get("tags", {})
        name, aliases, address = osm_details(tags)
        kind = osm_search_category(tags)
        if not name or not kind or (shape := element_geometry(element)).is_empty:
            continue
        point = shape.representative_point()
        if not boundary.covers(point):
            continue
        source_id = f"{element['type']}/{element['id']}"
        row = candidate(
            "osm",
            source_id,
            name,
            kind,
            aliases,
            address,
            Point(*PROJECT(point.x, point.y)),
            [{"dataset": "osm", "record_id": source_id, "license": "ODbL-1.0"}],
        )
        row["hours"] = tags.get("opening_hours")
        yield row


def overture_frame(folder, boundary):
    release = read_json(folder / "manifest.json")["configuration"]["overture_release"]
    path = folder / "overture" / f"places-{release}.parquet"
    if not path.is_file():
        return None
    frame = gpd.read_parquet(
        path,
        columns=[
            "id",
            "basic_category",
            "taxonomy",
            "names",
            "addresses",
            "sources",
            "geometry",
            "operating_status",
        ],
    )
    return frame.loc[frame.geometry.covered_by(boundary)].to_crs(UTM)


def overture_places(frame):
    if frame is None:
        return
    for row in frame.itertuples():
        tax = row.taxonomy if isinstance(row.taxonomy, dict) else {}
        kind = supplemental_category({row.basic_category, tax.get("primary")})
        name, aliases, address = overture_details(row)
        if not kind or not name or row.sources is None or row.operating_status == "closed":
            continue
        lineage = list(row.sources)
        licenses = {record.get("license") for record in lineage}
        if licenses and licenses <= PUBLIC_LICENSES:
            yield candidate(
                "overture", str(row.id), name, kind, aliases, address, row.geometry, lineage
            )


def alltheplaces_records(core, boundary):
    """Read only the pinned, locally scoped CC0 retailer extracts."""
    for path in sorted((core / "supplemental").glob("alltheplaces*.json")):
        snapshot = read_json(path)
        if (
            snapshot.get("license") != "CC0-1.0"
            or snapshot.get("release") != RELEASE
            or snapshot.get("archive") != ARCHIVE
        ):
            raise ValueError(f"Unexpected AllThePlaces source receipt: {path.name}")
        for item in snapshot["features"]:
            properties = item["properties"]
            member = properties["member"]
            if member not in snapshot["members"]:
                raise ValueError("AllThePlaces feature has no source member receipt")
            position = Point(*item["geometry"]["coordinates"])
            if not boundary.covers(position):
                continue
            name = text(properties.get("name")) or text(properties.get("brand"))
            shop = text(properties.get("shop"))
            amenity = properties.get("amenity")
            if shop == "chemist":
                kind = "pharmacy"
            elif shop == "ice_cream" or amenity in {"fast_food", "restaurant", "cafe", "ice_cream"}:
                kind = "food_drink"
            elif amenity == "pharmacy" or shop == "pharmacy":
                kind = "pharmacy"
            elif amenity == "bank":
                kind = "other_commercial"
            elif shop in {"bakery", "confectionery", "pastry"}:
                kind = "food_drink"
            elif shop == "supermarket":
                kind = "supermarket"
            else:
                kind = "shop" if shop else None
            if not name or not kind:
                continue
            street = " ".join(
                value
                for key in ("addr:housenumber", "addr:street")
                if (value := text(properties.get(key)))
            )
            address = text(properties.get("addr:full")) or joined(
                (street, properties.get("addr:city"), properties.get("addr:postcode"))
            )
            source_id = f"{member.removesuffix('.geojson')}/{properties['ref']}"
            row = candidate(
                "alltheplaces",
                source_id,
                name,
                kind,
                [],
                address,
                Point(*PROJECT(position.x, position.y)),
                [
                    {
                        "dataset": "AllThePlaces",
                        "provider": "AllThePlaces",
                        "record_id": source_id,
                        "license": "CC0-1.0",
                        "release": RELEASE,
                    }
                ],
            )
            row["hours"] = text(properties.get("opening_hours"))
            yield row


def identity_family(value):
    if value in {"shop", "supermarket", "building", "commercial_complex"}:
        return "property"
    return match_family(value)


def latin_identity(value):
    key = normalized_name(value)
    latin = unicodedata.normalize("NFKD", key)
    return "".join(char for char in latin if not unicodedata.combining(char))


def retailer_address_match(row, props):
    if row["source"] != "alltheplaces" or not row["address"] or not props.address:
        return False
    supplier = latin_identity(row["display"])
    title = latin_identity(props.name)
    if not supplier or not (title == supplier or title.startswith(supplier + " ")):
        return False
    common_city_terms = {"surat", "gujarat", "road", "rd", "vesu", "india", "piplod", "vip"}
    first = set(latin_identity(row["address"]).split()) - common_city_terms
    second = set(latin_identity(props.address).split()) - common_city_terms
    return len({v for v in first & second if v.isalpha() and len(v) >= 3}) >= 2


def add_search_places(existing, elements, root, network, boundary):
    """Reconcile source IDs first and nearby same-name, same-use listings second."""
    overture = overture_frame(root, boundary)
    candidates = [
        *osm_places(elements, boundary),
        *overture_places(overture),
        *alltheplaces_records(root, boundary),
    ]
    details = {
        f"osm:{row['type']}/{row['id']}": osm_details(row.get("tags", {}))
        for row in elements
        if row.get("tags")
    }
    if overture is not None:
        details.update(
            {f"overture:{row.id}": overture_details(row) for row in overture.itertuples()}
        )
    for place in existing:
        props = place.properties
        variants = set(props.aliases)
        addresses = set()
        for ref in props.source_records:
            name, aliases, address = details.get(ref, (None, [], None))
            if name:
                variants.add(name)
            variants.update(aliases)
            if address:
                addresses.add(address)
        props.aliases = sorted(variants - {props.name})
        if props.address is None and len(addresses) == 1:
            props.address = next(iter(addresses))

    anchors = [Point(*PROJECT(*place.geometry.coordinates)) for place in existing]
    tree = STRtree(anchors)
    by_ref = {ref: i for i, place in enumerate(existing) for ref in place.properties.source_records}
    groups, _ = deduplicate(candidates)
    for group in groups:
        first = group[0]
        names = {
            normalized_name(name) for row in group for name in [row["display"], *row["aliases"]]
        }
        refs = [f"{row['source']}:{row['source_id']}" for row in group]
        matches = {by_ref[ref] for ref in refs if ref in by_ref}
        if not matches:
            nearby = tree.query(first["geometry"], predicate="dwithin", distance=35)
            matches = {
                i
                for i in nearby
                if (
                    names
                    & {
                        normalized_name(name)
                        for name in [existing[i].properties.name, *existing[i].properties.aliases]
                    }
                    or (
                        anchors[i].distance(first["geometry"]) <= 25
                        and retailer_address_match(first, existing[i].properties)
                    )
                )
                and (
                    identity_family(first["category"])
                    == identity_family(existing[i].properties.category)
                    or existing[i].properties.category in {"building", "public_facility"}
                )
            }
        if len(matches) > 1:
            continue
        enriched = place_feature(group, network, visible=True)
        if not enriched:
            continue
        props = enriched.properties
        schedules = {row["hours"] for row in group if row.get("hours")}
        if len(schedules) == 1:
            props.hours_state = "mapped_schedule"
        elif len(schedules) > 1:
            props.hours_state = "conflicting"
        if matches:
            index = next(iter(matches))
            original = existing[index].properties
            # Keep the original identity and point, particularly for reviewed entrances.
            original.aliases = sorted(
                set(original.aliases + props.aliases + [props.name]) - {original.name}
            )
            for key in ("sources", "source_records", "providers", "licenses"):
                setattr(original, key, sorted(set(getattr(original, key) + getattr(props, key))))
            if not original.address and props.address:
                original.address = props.address
            if original.hours_state == "unknown":
                original.hours_state = props.hours_state
            if original.category in {"building", "public_facility"} or (
                original.category == "shop"
                and props.category in {"commercial_complex", "supermarket"}
            ):
                original.category = props.category
            original.map_visible = True
        else:
            existing.append(enriched)


def merge_shared_provider_places(places, lineage):
    """Collapse nearby exact names only when a source record identifies the same listing."""
    groups = {}
    result = []
    for place in places:
        props = place.properties
        name = normalized_name(props.name)
        point = Point(*PROJECT(*place.geometry.coordinates))
        keys = (
            upstream_keys(
                {"lineage": [item for ref in props.source_records for item in lineage.get(ref, [])]}
            )
            if name
            else set()
        )
        possible = {i for key in keys for i in groups.get((name, props.category, key), ())}
        matches = [
            i
            for i in sorted(possible)
            if all(point.distance(previous) <= 90 for previous in result[i][1])
        ]
        if len(matches) != 1:
            i = len(result)
            result.append((place, [point]))
        else:
            i = matches[0]
            original, points = result[i]
            points.append(point)
            merged = original.properties
            for key in ("aliases", "sources", "source_records", "providers", "licenses"):
                setattr(merged, key, sorted(set(getattr(merged, key) + getattr(props, key))))
            if props.address and (not merged.address or len(props.address) > len(merged.address)):
                merged.address = props.address
        for key in keys:
            groups.setdefault((name, props.category, key), set()).add(i)
    return [place for place, _ in result]
