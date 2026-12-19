"""Conservative spatial place matching with independent source lineage."""

import json
import re
import unicodedata
from collections import Counter
from hashlib import sha256
from math import isfinite

import geopandas as gpd
from shapely import STRtree

SCOPE = {
    "clinic",
    "hospital",
    "pharmacy",
    "food_drink",
    "shop",
    "supermarket",
    "convenience",
    "fuel",
    "public_facility",
    "police",
}


def text(value):
    return (value.strip() or None) if isinstance(value, str) else None


def joined(parts):
    return ", ".join(dict.fromkeys(p for v in parts if (p := text(v)) is not None)) or None


def osm_details(tags):
    name = (
        text(tags.get("name"))
        or text(tags.get("name:en"))
        or text(tags.get("name:gu"))
        or text(tags.get("addr:housename"))
    )
    aliases = sorted(
        {
            item.strip()
            for key, raw in tags.items()
            if key
            in {"alt_name", "official_name", "short_name", "loc_name", "old_name", "addr:housename"}
            or key in {"name:en", "name:gu", "name:hi"}
            for item in raw.split(";")
            if item.strip() and item.strip() != name
        }
    )
    street = " ".join(
        filter(None, (text(tags.get("addr:housenumber")), text(tags.get("addr:street"))))
    )
    address = joined(
        (
            street,
            tags.get("addr:place"),
            tags.get("addr:suburb"),
            tags.get("addr:city"),
            tags.get("addr:postcode"),
        )
    )
    return name, aliases, address


def normalized_name(name):
    folded = unicodedata.normalize("NFKC", name or "").casefold()
    return " ".join(re.findall(r"[^\W_]+", folded, flags=re.UNICODE))


def overture_category(basic, taxonomy):
    categories = {basic, taxonomy.get("primary"), *(taxonomy.get("hierarchy") or ())}
    categories.discard(None)
    if any("pharmacy" in item or item == "drugstore" for item in categories):
        return "pharmacy"
    if "hospital" in categories or any(item.endswith("_hospital") for item in categories):
        return "hospital"
    if any(
        "clinic" in item or item in {"medical_center", "urgent_care_center"} for item in categories
    ):
        return "clinic"
    if categories & {"gas_station", "petrol_station", "fuel_station"}:
        return "fuel"
    if categories & {"police_station", "police_department"}:
        return "police"
    if categories & {
        "fire_station",
        "community_center",
        "government_office",
        "post_office",
        "library",
        "public_toilet",
        "public_restroom",
        "municipal_building",
        "community_and_government",
    }:
        return "public_facility"
    if categories & {"convenience_store"}:
        return "convenience"
    if categories & {"supermarket", "grocery_store"}:
        return "supermarket"
    if any(
        item
        in {
            "food_and_drink",
            "casual_eatery",
            "food_service",
            "food_court",
            "bar",
            "cafe",
            "coffee_shop",
            "non_alcoholic_beverage_venue",
        }
        or item.endswith(("_restaurant", "_cafe", "_eatery"))
        or item == "restaurant"
        for item in categories
    ):
        return "food_drink"
    if any(
        item == "shopping"
        or item in {"shopping_mall", "market", "marketplace"}
        or item.endswith("_store")
        for item in categories
    ):
        return "shop"
    return None


def osm_records(frame, extracted_at):
    result = []
    for row in frame.itertuples():
        tags = json.loads(row.tags)
        category = row.category
        if category == "food_drink_market":
            category = "food_drink"
        elif category == "shop":
            category = {"supermarket": "supermarket", "convenience": "convenience"}.get(
                tags.get("shop"), category
            )
        if category not in SCOPE:
            continue
        key = f"{row.osm_type}/{row.osm_id}"
        result.append(
            {
                "source": "osm",
                "source_id": key,
                "name": text(row.name),
                "category": category,
                "source_category": row.category,
                "confidence": None,
                "operating_status": None,
                "opening_hours": text(row.opening_hours),
                "hours_conflict": bool(row.hours_conflict),
                "source_updated_at": tags.get("check_date"),
                "retrieved_utc": extracted_at,
                "evidence_kind": "mapped_assertion",
                "lineage": [
                    {"dataset": "osm", "record_id": key, "license": "ODbL-1.0"}
                    for key in row.osm_sources
                ],
                "geometry": row.geometry,
            }
        )
    return result


def overture_records(frame, retrieved_utc):
    result = []
    for row in frame.itertuples():
        taxonomy = row.taxonomy if isinstance(row.taxonomy, dict) else {}
        hierarchy = taxonomy.get("hierarchy")
        taxonomy = {**taxonomy, "hierarchy": [] if hierarchy is None else list(hierarchy)}
        category = overture_category(text(row.basic_category), taxonomy)
        if not category:
            continue
        names = row.names if isinstance(row.names, dict) else {}
        lineage = [] if row.sources is None else list(row.sources)
        updates = sorted(
            str(item["update_time"])
            for item in lineage
            if item.get("record_id") and item.get("update_time")
        )
        confidence = row.confidence
        result.append(
            {
                "source": "overture",
                "source_id": str(row.id),
                "name": text(names.get("primary")),
                "category": category,
                "source_category": text(row.basic_category),
                "confidence": float(confidence)
                if confidence is not None and isfinite(confidence)
                else None,
                "operating_status": text(row.operating_status),
                "opening_hours": None,
                "hours_conflict": False,
                "source_updated_at": updates[-1] if updates else None,
                "retrieved_utc": retrieved_utc,
                "evidence_kind": "mapped_assertion",
                "lineage": lineage,
                "geometry": row.geometry,
            }
        )
    return result


def provider_key(label):
    key = (label or "").casefold().replace(" ", "").replace("_", "")
    return {"facebook": "meta", "fsq": "foursquare", "openstreetmap": "osm"}.get(key, key)


def upstream_keys(record):
    return {
        (provider_key(item.get("provider") or item.get("dataset")), str(item["record_id"]))
        for item in record["lineage"]
        if item.get("record_id")
    }


def match_family(category):
    if category in {"shop", "supermarket", "convenience"}:
        return "retail"
    if category in {"clinic", "hospital"}:
        return "healthcare"
    return category


def deduplicate(records, *, distance_m=45, same_source_m=12):
    """Return complete-link clusters, leaving ambiguous matches separate.

    Same-provider lineage is a shared source, even when two products relay it.
    Within one product, infer a duplicate only when named points are very close
    or when a common underlying record ID explicitly links them.
    """
    if not records:
        return [], 0
    records = sorted(records, key=lambda row: (row["source"] != "osm", row["source_id"]))
    geometry = [record["geometry"] for record in records]
    index = STRtree(geometry)
    group_of = {}
    clusters = []
    ambiguous = 0
    names = [normalized_name(record["name"]) for record in records]
    keys = [upstream_keys(record) for record in records]

    def agrees(i, j):
        if geometry[i].distance(geometry[j]) > distance_m:
            return False
        if keys[i] & keys[j]:
            return True
        left, right = records[i], records[j]
        if (
            not names[i]
            or names[i] != names[j]
            or match_family(left["category"]) != match_family(right["category"])
        ):
            return False
        return (
            left["source"] != right["source"] or geometry[i].distance(geometry[j]) <= same_source_m
        )

    for i, shape in enumerate(geometry):
        nearby = index.query(shape, predicate="dwithin", distance=distance_m)
        possible = sorted({group_of[j] for j in nearby if j in group_of and agrees(i, j)})
        reasonable = [group for group in possible if all(agrees(i, j) for j in clusters[group])]
        if len(reasonable) == 1:
            group = reasonable[0]
            clusters[group].append(i)
        else:
            ambiguous += int(bool(possible))
            group = len(clusters)
            clusters.append([i])
        group_of[i] = group
    return [[records[i] for i in group] for group in clusters], ambiguous


def make_entities(groups, reporting, network, *, max_link_m=50):
    segment_frame = network.drop_duplicates("segment_id")
    spatial = STRtree(list(segment_frame.geometry))
    result = []
    for group in groups:
        first = group[0]
        anchor = first["geometry"].representative_point()
        providers = {provider for row in group for provider, _ in upstream_keys(row)}
        if not providers:
            # A product with no upstream IDs does not establish independent provenance.
            providers = {"unknown"}
        statuses = sorted({row["operating_status"] for row in group if row["operating_status"]})
        hours = sorted({row["opening_hours"] for row in group if row["opening_hours"]})
        categories = sorted({row["category"] for row in group})
        conflicts = []
        if len(statuses) > 1:
            conflicts.append("operating_status")
        if len(hours) > 1 or any(row["hours_conflict"] for row in group):
            conflicts.append("opening_hours")
        if len(categories) > 1:
            conflicts.append("category")
        candidates, distances = spatial.query_nearest(
            anchor, max_distance=max_link_m, return_distance=True
        )
        match = len(candidates) == 1
        ids = [f"{row['source']}:{row['source_id']}" for row in group]
        result.append(
            {
                "entity_id": sha256("|".join(ids).encode()).hexdigest()[:20],
                "name": first["name"] or next((row["name"] for row in group if row["name"]), None),
                "category": first["category"],
                "sources": sorted({row["source"] for row in group}),
                "record_ids": ids,
                "upstream_providers": sorted(providers),
                "operating_assertions": statuses,
                "opening_hours": hours[0]
                if len(hours) == 1 and "opening_hours" not in conflicts
                else None,
                "hours_state": "conflicting"
                if "opening_hours" in conflicts
                else ("mapped_schedule" if hours else "unknown"),
                "conflicts": conflicts,
                "in_reporting_area": bool(reporting.covers(anchor)),
                "nearest_segment_id": segment_frame.iloc[candidates[0]]["segment_id"]
                if match
                else None,
                "segment_distance_m": round(float(distances[0]), 2) if match else None,
                "access_state": "unknown",
                "geometry": anchor,
            }
        )
    return result


def as_frame(rows, crs):
    if not rows:
        return gpd.GeoDataFrame({"geometry": []}, geometry="geometry", crs=crs)
    return gpd.GeoDataFrame(
        [
            {
                key: json.dumps(value, ensure_ascii=False, default=str)
                if isinstance(value, (list, dict))
                else value
                for key, value in row.items()
            }
            for row in rows
        ],
        geometry="geometry",
        crs=crs,
    )


def summarize_venues(records, entities, reporting):
    in_area = [row for row in records if reporting.covers(row["geometry"].representative_point())]
    venues = [row for row in entities if row["in_reporting_area"]]
    baseline = [row for row in in_area if row["source"] == "osm"]
    center = reporting.centroid
    quadrants = Counter()
    for row in venues:
        point = row["geometry"]
        quadrants[
            ("N" if point.y >= center.y else "S") + ("E" if point.x >= center.x else "W")
        ] += 1
    return {
        "osm_baseline": len(baseline),
        "raw_records_reporting": dict(Counter(row["source"] for row in in_area)),
        "entities": len(venues),
        "entities_by_source_combination": dict(Counter("+".join(row["sources"]) for row in venues)),
        "records_merged_in_reporting_entities": sum(len(row["record_ids"]) - 1 for row in venues),
        "categories_osm": dict(Counter(row["category"] for row in baseline)),
        "categories_enriched": dict(Counter(row["category"] for row in venues)),
        "entity_quadrants": dict(quadrants),
        "opening_hours_osm": sum(
            bool(row["opening_hours"]) and not row["hours_conflict"] for row in baseline
        ),
        "opening_hours_enriched": sum(row["hours_state"] == "mapped_schedule" for row in venues),
        "currently_open_verified": 0,
        "entities_with_conflicts": sum(bool(row["conflicts"]) for row in venues),
        "entities_near_segment": sum(row["nearest_segment_id"] is not None for row in venues),
        "entities_with_verified_entrance": 0,
        "operating_status_records": dict(
            Counter(
                row["operating_status"] or "unknown"
                for row in in_area
                if row["source"] == "overture"
            )
        ),
        "upstream_record_providers": dict(
            Counter(
                provider
                for row in in_area
                if row["source"] == "overture"
                for provider in {p for p, _ in upstream_keys(row)}
            )
        ),
    }
