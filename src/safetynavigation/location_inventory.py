"""Build a local mapped-location index independent of the routing evidence."""

import argparse
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

import geopandas as gpd
from shapely import STRtree, line_merge, transform, union_all
from shapely.geometry import LineString, Point, mapping
from shapely.ops import nearest_points

from safetynavigation.api.config import Settings
from safetynavigation.api.geography import (
    PUBLIC_LICENSES,
    PlaceMap,
    PlaceMapFeature,
    PlaceMapProperties,
    place_inventory,
)
from safetynavigation.enrichment_sources import SourceUnavailable, read_json, write_json
from safetynavigation.location_sources import (
    AREAS,
    area_config,
    cache,
    osm_locations,
    overture_locations,
    places_bbox,
)
from safetynavigation.osm_features import PROJECT, UTM, element_geometry
from safetynavigation.osm_snapshot import SnapshotError, load_snapshot
from safetynavigation.pilot_boundaries import study_areas
from safetynavigation.place_matching import (
    deduplicate,
    joined,
    make_entities,
    normalized_name,
    osm_details,
    overture_records,
    text,
)

RESIDENTIAL = {
    "apartments",
    "residential",
    "house",
    "detached",
    "terrace",
    "semidetached_house",
    "dormitory",
}
OVERTURE_RESIDENTIAL = {
    "apartment",
    "apartments",
    "apartment_building",
    "apartment_complex",
    "apartment_and_condo_building",
    "condominium",
    "condominium_complex",
    "housing_complex",
    "housing_development",
    "residential_building",
    "residential_complex",
    "residential_community",
}


NAMED_PROPERTY_CATEGORIES = {
    "historic_site",
    "lodging",
    "private_lodging",
    "real_estate_service",
    "social_or_community_service",
}
PROPERTY_SUFFIX = re.compile(
    r"\b(society|residency|residence|heights|enclave|apartments?|flats?|towers?|bungalows?|colony|chs|vihar)$",
    re.IGNORECASE,
)


def overture_details(row):
    names = row.names if isinstance(row.names, dict) else {}
    name = text(names.get("primary"))
    aliases = {item for value in (names.get("common") or {}).values() if (item := text(value))}
    rules = names.get("rules")
    for rule in rules if rules is not None else ():
        if isinstance(rule, dict) and rule.get("variant") not in {"abbreviation", "historical"}:
            if variant := text(rule.get("value")):
                aliases.add(variant)
    addresses = getattr(row, "addresses", None)
    if addresses is None:
        return name, sorted(aliases - {name}), None
    candidates = {
        joined(item.get(k) for k in ("freeform", "locality", "region", "postcode"))
        for item in addresses
        if isinstance(item, dict)
    }
    candidates.discard(None)
    return name, sorted(aliases - {name}), next(iter(candidates)) if len(candidates) == 1 else None


def near_anchor(geometry, network, tree, limit=60):
    anchor = geometry.representative_point()
    line = network[tree.nearest(anchor)]
    if anchor.distance(line) <= limit or geometry.geom_type == "Point":
        return anchor
    return nearest_points(geometry, network[tree.nearest(geometry)])[0]


def osm_candidates(elements, boundary, network=None, tree=None):
    for row in elements:
        tags = row.get("tags", {})
        name, aliases, address = osm_details(tags)
        building = tags.get("building")
        residential = (
            building in RESIDENTIAL
            or tags.get("landuse") == "residential"
            or tags.get("residential")
        )
        if residential and name:
            category = "residential"
        elif name and building not in {None, "no"}:
            category = "building"
        elif name and tags.get("place") in {
            "neighbourhood",
            "suburb",
            "quarter",
            "city_block",
            "locality",
        }:
            category = "neighbourhood"
        elif name and tags.get("addr:housename"):
            category = "building"
        elif address and tags.get("addr:housenumber"):
            category = "address"
        else:
            continue
        geometry = transform(element_geometry(row), PROJECT, interleaved=False)
        if geometry.is_empty or not geometry.intersects(boundary):
            continue
        if tree is None:
            anchor = geometry.representative_point()
            if not boundary.covers(anchor):
                continue
        else:
            anchor = near_anchor(geometry.intersection(boundary), network, tree)
        id_ = f"{row['type']}/{row['id']}"
        yield candidate(
            "osm",
            id_,
            name or address,
            category,
            aliases,
            address,
            anchor,
            [
                {"dataset": "osm", "record_id": id_, "license": "ODbL-1.0"},
            ],
        )


def candidate(source, id_, name, category, aliases, address, geometry, lineage):
    canonical = normalized_name(name)
    if category == "residential":
        words = canonical.split()
        suffixes = {
            "society",
            "residency",
            "residence",
            "heights",
            "enclave",
            "apartments",
            "towers",
        }
        if len(words) >= 2 and words[-1] in suffixes:
            canonical = " ".join(words[:-1])
    return {
        "source": source,
        "source_id": id_,
        "name": canonical,
        "display": name,
        "category": category,
        "aliases": aliases,
        "address": address,
        "geometry": geometry,
        "lineage": lineage,
    }


def overture_residential(frame, boundary):
    for row in frame.itertuples():
        tax = row.taxonomy if isinstance(row.taxonomy, dict) else {}
        name, aliases, address = overture_details(row)
        hierarchy = tax.get("hierarchy")
        categories = {
            row.basic_category,
            tax.get("primary"),
            *(hierarchy if hierarchy is not None else ()),
        }
        if not name:
            continue
        if categories & OVERTURE_RESIDENTIAL:
            category = "residential"
        elif categories & NAMED_PROPERTY_CATEGORIES and PROPERTY_SUFFIX.search(name):
            category = "named_property"
        else:
            continue
        if boundary.covers(row.geometry) and row.sources is not None:
            yield candidate(
                "overture",
                str(row.id),
                name,
                category,
                aliases,
                address,
                row.geometry,
                list(row.sources),
            )


def street_candidates(network, boundary):
    grouped = defaultdict(list)
    display_names = {}
    for _, _, edge in network.graph.edges(data=True):
        if not (name := text(edge.get("name"))) or not (key := normalized_name(name)):
            continue
        grouped[key].append(edge["geometry"])
        if key not in display_names or (name[:1].isupper() and display_names[key].islower()):
            display_names[key] = name
    for key, lines in sorted(grouped.items()):
        name = display_names[key]
        merged = line_merge(union_all(lines)).intersection(boundary)
        parts = (
            [merged]
            if isinstance(merged, LineString)
            else [line for line in getattr(merged, "geoms", ()) if isinstance(line, LineString)]
        )
        if not parts or not (line := max(parts, key=lambda item: item.length)).length:
            continue
        yield candidate(
            "osm",
            "street/" + key,
            name,
            "street",
            [],
            None,
            line.interpolate(0.5, normalized=True),
            [{"dataset": "osm", "license": "ODbL-1.0"}],
        )


def place_feature(group, network, *, entity_id=None, visible=False):
    first = group[0]
    members = [member for row in group for member in row["lineage"]]
    licenses = {member.get("license") for member in members}
    if not licenses or not licenses <= PUBLIC_LICENSES:
        return None
    addresses = {row["address"] for row in group if row["address"]}
    names = {alias for row in group for alias in [row["display"], *row["aliases"]]}
    return PlaceMapFeature(
        geometry=mapping(transform(first["geometry"], network.unproject, interleaved=False)),
        properties=PlaceMapProperties(
            entity_id=entity_id or f"{first['source']}:{first['source_id']}",
            name=first["display"],
            category=first["category"],
            aliases=sorted(names - {first["display"]}),
            address=next(iter(addresses)) if len(addresses) == 1 else None,
            sources=sorted({row["source"] for row in group}),
            source_records=sorted({f"{row['source']}:{row['source_id']}" for row in group}),
            providers=sorted({member["provider"] for member in members if member.get("provider")}),
            licenses=sorted(licenses),
            hours_state="unknown",
            map_visible=visible,
            potential_assistance=first["category"] in {"clinic", "hospital", "pharmacy", "police"},
        ),
    )


def existing_osm(root, area, config):
    if area == "vesu":
        snapshot = root / "data/vesu/raw/snapshot.json"
        return load_snapshot(read_json(snapshot)["query"], snapshot, offline=True)[0]
    return load_snapshot(
        (root / config["osm_query"]).read_text(encoding="utf-8").strip(),
        root / "data/remote_sensing" / config["osm_snapshot"],
        offline=True,
    )[0]


def apply_overture_venue_details(root, frame, original):
    details = {str(row.id): overture_details(row) for row in frame.itertuples()}
    path = root / "data/vesu/enrichment/entities.parquet"
    if not path.is_file():
        return original
    for row in gpd.read_parquet(path, columns=["entity_id", "record_ids", "geometry"]).itertuples():
        feature = original.get(row.entity_id)
        if feature is None:
            continue
        matches = [
            details[id_[9:]]
            for id_ in json.loads(row.record_ids)
            if id_.startswith("overture:") and id_[9:] in details
        ]
        addresses = {address for _, _, address in matches if address}
        feature.properties.aliases = sorted(
            {
                alias
                for name, aliases, _ in matches
                for alias in [name, *aliases]
                if alias and alias != feature.properties.name
            }
        )
        if len(addresses) == 1:
            feature.properties.address = addresses.pop()
    return original


def merge_named_matches(features, additional, network):
    """Coalesce nearby exact-name venue/building representations with unique matches."""
    coordinates = [Point(*network.project(*item.geometry.coordinates)) for item in features]
    tree = STRtree(coordinates)
    identities = [
        {normalized_name(name) for name in (item.properties.name, *item.properties.aliases) if name}
        for item in features
    ]
    for item in additional:
        props = item.properties
        point = Point(*network.project(*item.geometry.coordinates))
        names = {normalized_name(name) for name in (props.name, *props.aliases) if name}
        candidates = [
            index
            for index in tree.query(point, predicate="dwithin", distance=40)
            if names & identities[index]
            and (
                props.category == "building"
                or props.category in {"named_property", "residential"}
                and features[index].properties.category in {"named_property", "residential"}
            )
        ]
        if len(candidates) != 1:
            features.append(item)
            continue
        existing = features[candidates[0]].properties
        existing.aliases = sorted(
            set(existing.aliases + props.aliases + [props.name]) - {existing.name}
        )
        existing.sources = sorted(set(existing.sources + props.sources))
        existing.source_records = sorted(set(existing.source_records + props.source_records))
        existing.providers = sorted(set(existing.providers + props.providers))
        existing.licenses = sorted(set(existing.licenses + props.licenses))
        if not existing.address:
            existing.address = props.address
    return features


def build(root, area, runtime):
    config = area_config(root, area)
    pilot, scope = study_areas(config, UTM)
    bbox = places_bbox(root, area, scope)
    context = runtime.contexts[area]
    network = runtime.service.areas[area].engine.network
    lines = list(network.lines.values())
    tree = STRtree(lines)
    existing = place_inventory(root, area, context.boundary, context.mapped_places)
    original = {feature.properties.entity_id: feature for feature in existing.features}
    osm = existing_osm(root, area, config)
    try:
        additional, _ = osm_locations(root, area, bbox, offline=True)
        osm = list({(row["type"], row["id"]): row for row in [*osm, *additional]}.values())
    except OSError, SnapshotError:
        print(area, "using frozen OSM extract")
    candidates = list(osm_candidates(osm, pilot, lines, tree))
    candidates.extend(street_candidates(network, pilot))
    try:
        frame, receipt = overture_locations(root, area, bbox, offline=True)
        frame = frame.to_crs(UTM)
        candidates.extend(overture_residential(frame, pilot))
        if area == "vesu":
            original = apply_overture_venue_details(root, frame, original)
        else:
            details = {str(row.id): overture_details(row) for row in frame.itertuples()}
            records = [
                row
                for row in overture_records(frame, receipt["retrieved_utc"])
                if pilot.covers(row["geometry"])
            ]
            groups, _ = deduplicate(records)
            network_frame = gpd.GeoDataFrame(
                {"segment_id": list(network.lines), "geometry": lines}, crs=UTM
            )
            entities = make_entities(groups, pilot, network_frame)
            for group, entity in zip(groups, entities, strict=True):
                for row in group:
                    row["display"], row["aliases"], row["address"] = details[row["source_id"]]
                if feature := place_feature(
                    group, network, entity_id=entity["entity_id"], visible=True
                ):
                    original[feature.properties.entity_id] = feature
    except OSError, SourceUnavailable:
        print(area, "no checked Overture extract")
    groups, ambiguous = deduplicate(candidates, same_source_m=20)
    additional = []
    for group in groups:
        if feature := place_feature(group, network):
            id_ = feature.properties.entity_id
            if id_ not in original:
                additional.append(feature)
            else:
                props = original[id_].properties
                props.aliases = feature.properties.aliases
                props.address = feature.properties.address
    note = (
        "Partial mapped place and address inventory. Coordinates are mapped locations. "
        "Opening hours, staffing and entrances are unverified."
    )
    housing = [item for item in additional if item.properties.category == "residential"]
    other = [item for item in additional if item.properties.category != "residential"]
    features = merge_named_matches(list(original.values()) + housing, other, network)
    collected = PlaceMap(features=features, inventory="partial", note=note)
    target = cache(root, area)
    target.mkdir(parents=True, exist_ok=True)
    write_json(target / "inventory.json", collected.model_dump(mode="json"))
    counts = Counter(item.properties.category for item in features)
    print(area, len(features), dict(sorted(counts.items())), "ambiguous matches", ambiguous)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--area", choices=tuple(AREAS), action="append")
    options = parser.parse_args()
    from safetynavigation.api.pilots import load_runtime

    runtime = load_runtime(Settings(root=options.root))
    for id_ in options.area or AREAS:
        build(options.root, id_, runtime)
