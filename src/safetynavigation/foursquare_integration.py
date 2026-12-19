"""Validate and reconcile the local, licensed Foursquare OS Places export."""

import argparse
import json
import logging
from collections import Counter, defaultdict
from datetime import date, datetime
from hashlib import sha256
from math import isfinite
from pathlib import Path

import pandas as pd
from shapely.geometry import Point

from safetynavigation.api.geography import PlaceMapFeature
from safetynavigation.enrichment_sources import read_json, sha256_file, write_json
from safetynavigation.expansion import extent
from safetynavigation.osm_features import PROJECT
from safetynavigation.place_matching import joined, normalized_name, text, upstream_keys

SOURCE = "foursquare"
LICENSE = "Apache-2.0"
EXPORT = "vesu_foursquare_places.parquet"
RESULT = "integration.json"
REQUIRED = {
    "fsq_place_id",
    "name",
    "latitude",
    "longitude",
    "address",
    "locality",
    "region",
    "postcode",
    "country",
    "date_created",
    "date_refreshed",
    "date_closed",
    "fsq_category_ids",
    "fsq_category_labels",
}
HOUSING = {"residential", "named_property"}
ASSISTANCE = {"clinic", "hospital", "pharmacy", "police"}
INACTIVE = {"closed", "duplicate", "delete", "privatevenue", "inappropriate", "doesnt_exist"}
GENERIC = {
    "apartment",
    "apartments",
    "building",
    "cafe",
    "clinic",
    "college",
    "food",
    "home",
    "hospital",
    "house",
    "market",
    "my home",
    "office",
    "park",
    "pharmacy",
    "restaurant",
    "school",
    "shop",
    "shopping mall",
    "society",
    "store",
    "supermarket",
    "surat",
    "vesu",
}
HOUSING_TERMS = {
    "apartment",
    "apartments",
    "apt",
    "bungalows",
    "bunglows",
    "colony",
    "condo",
    "enclave",
    "flats",
    "heights",
    "homes",
    "housing",
    "nagar",
    "residency",
    "residence",
    "residences",
    "soc",
    "society",
    "tower",
    "towers",
    "township",
    "vihar",
    "villas",
}


def strings(items):
    return [str(value).strip() for value in items if text(value)] if items is not None else []


def classification(labels):
    kinds = set()
    for label in labels:
        chain = [normalized_name(x) for x in label.split(">")]
        root, leaf = chain[0], chain[-1]
        if "residential building" in chain or "housing development" in chain:
            kinds.add("residential")
        elif leaf == "police station":
            kinds.add("police")
        elif "hospital" in chain:
            kinds.add("hospital")
        elif leaf in {"pharmacy", "drugstore"}:
            kinds.add("pharmacy")
        elif root == "health and medicine" and (
            leaf == "medical center" or leaf.endswith("clinic") or "physician" in chain
        ):
            kinds.add("clinic")
        elif "primary and secondary school" in chain:
            kinds.add("school")
        elif leaf in {"college and university", "university", "college"}:
            kinds.add("college")
        elif leaf == "fuel station":
            kinds.add("fuel")
        elif root == "retail":
            if leaf == "shopping mall":
                kinds.add("commercial_complex")
            elif leaf == "supermarket":
                kinds.add("supermarket")
            elif leaf == "convenience store":
                kinds.add("convenience")
            elif len(chain) > 1:
                kinds.add("shop")
        elif root == "dining and drinking" and len(chain) > 1:
            kinds.add("food_drink")
        elif leaf in {"bank", "hotel"}:
            kinds.add("other_commercial")
    return next(iter(kinds)) if len(kinds) == 1 else "conflicting" if kinds else None


SEARCH_ONLY_TYPES = {
    "office",
    "tech startup",
    "coworking space",
    "technology business",
    "software company",
    "it service",
    "travel agency",
    "automotive repair shop",
    "car wash and detail",
    "hair salon",
    "movie theater",
    "gym",
}


def search_only_category(labels, street_address):
    """Named, addressed services can be searchable without supplying contextual inputs."""
    if street_address and any(
        normalized_name(label.rsplit(">", 1)[-1]) in SEARCH_ONLY_TYPES for label in labels
    ):
        return "other_commercial"
    return None


def residential_identity(key, row):
    if len(key.split()) < 2:
        return False
    return bool(
        set(key.split()) & HOUSING_TERMS
        or "row houses" in key
        or (
            row["raw_address"]
            and any(label.endswith(" > Apartment or Condo") for label in row.get("labels", ()))
        )
    )


def nearby_decision(near, row, places, distance):
    """Separate coordinate disagreement from ambiguity without altering existing pins."""
    if len(near) != 1:
        return None, "ambiguous_multiple_index_matches"
    i = near[0]
    props = places[i].properties
    if not compatible(row["category"], props.category):
        return None, "category_conflict_with_local_candidate"
    address_match = agrees(row["raw_address"], props.address)
    if (distance(i) <= 30 and address_match) or (
        distance(i) <= 8 and len(normalized_name(row["name"]).split()) >= 2
    ):
        return i, "compatible_local_match"
    if address_match:
        return None, "local_name_address_coordinate_conflict"
    return None, "ambiguous_weak_local_identity"


def maybe_date(value):
    return date.fromisoformat(value) if text(value) else None


def read_export(folder, config):
    path = folder / EXPORT
    receipt = read_json(folder / "receipt.json")
    frame = pd.read_parquet(path)
    if (
        receipt.get("source") != "Foursquare Open Source Places"
        or receipt.get("licence") != LICENSE
        or receipt.get("record_count") != len(frame)
        or not REQUIRED <= set(frame)
        or not set(frame) <= REQUIRED | {"unresolved_flags"}
        or set(receipt["exported_fields"]) != set(frame)
    ):
        raise ValueError("Unexpected Foursquare export or receipt")
    reporting, extraction, bbox = extent(config)
    xmin, ymin, xmax, ymax = bbox
    receipt_bounds = receipt["bounds"]
    given = tuple(
        receipt_bounds[k]
        for k in (
            "min_longitude",
            "min_latitude",
            "max_longitude",
            "max_latitude",
        )
    )
    if any(abs(a - b) > 0.0001 for a, b in zip(bbox, given, strict=True)):
        raise ValueError("Foursquare receipt does not cover the expected extraction bounding box")
    retrieved = datetime.fromisoformat(receipt["retrieved_utc"]).date()
    rows = []
    seen, exact = set(), set()
    counts = Counter()
    center_x, _ = PROJECT(*config["center_lon_lat"])
    for item in frame.itertuples():
        key = text(item.fsq_place_id)
        if key is None or key in seen:
            counts["duplicate_or_missing_id"] += 1
            continue
        seen.add(key)
        lon, lat = float(item.longitude), float(item.latitude)
        if (
            not all(map(isfinite, (lon, lat)))
            or not (xmin <= lon <= xmax and ymin <= lat <= ymax)
            or item.country != "IN"
        ):
            counts["invalid_coordinates_or_country"] += 1
            continue
        point = Point(*PROJECT(lon, lat))
        inside, outer = reporting.covers(point), extraction.covers(point)
        name = text(item.name)
        labels = strings(item.fsq_category_labels)
        source_category = classification(labels)
        category = source_category or search_only_category(labels, text(item.address))
        position_key = (normalized_name(name), lon, lat)
        counts["repeated_normalized_name_and_coordinate"] += position_key in exact
        exact.add(position_key)
        rows.append(
            {
                "id": key,
                "name": name,
                "raw_address": text(item.address),
                "region_conflict": bool(text(item.region))
                and not (
                    normalized_name(item.region).replace("ā", "a") in {"gj", "in gj"}
                    or "gujarat" in normalized_name(item.region).replace("ā", "a").split()
                ),
                "address": joined((item.address, item.locality, item.region, item.postcode))
                if text(item.address)
                else None,
                "coords": [lon, lat],
                "point": point,
                "inside": inside,
                "extraction": outer,
                "side": "west" if point.x < center_x else "east",
                "labels": labels,
                "category": category,
                "source_category": source_category,
                "created": maybe_date(item.date_created),
                "refreshed": maybe_date(item.date_refreshed),
                "closed": maybe_date(item.date_closed),
                "flags": strings(getattr(item, "unresolved_flags", None)),
            }
        )
    metadata = {
        "sha256": sha256_file(path),
        "bytes": path.stat().st_size,
        "retrieved": retrieved.isoformat(),
        "record_count": len(frame),
        "table": receipt.get("table"),
        "snapshot": receipt.get("snapshot_id") or receipt.get("release"),
        "licence": LICENSE,
        "counts": dict(counts),
        "columns": list(frame),
    }
    return rows, metadata


def compatible(first, second):
    return (
        first == second
        or (first in HOUSING and second in HOUSING)
        or {first, second} <= {"shop", "convenience", "supermarket"}
    )


def address_tokens(address):
    generic = {"surat", "gujarat", "india", "road", "rd", "nr", "near", "vesu", "city"}
    return {w for w in normalized_name(address).split() if len(w) >= 3 and w.isalpha()} - generic


def agrees(first, second):
    a, b = address_tokens(first), address_tokens(second)
    return len(a & b) >= 2 and len(a & b) / min(len(a), len(b)) >= 0.6


def branch_name(value):
    # A city qualifier can change the displayed name without identifying another branch.
    return normalized_name(value).removesuffix(" surat")


def place_digest(places):
    data = [
        p.model_dump(mode="json", exclude={"properties": {"map_visible", "location_hint"}})
        for p in places
    ]
    return sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def match_plan(rows, places, upstream, raw_ids, retrieval_date):
    by_name, by_upstream, anchors = defaultdict(set), defaultdict(set), []
    for i, place in enumerate(places):
        p = place.properties
        anchors.append(Point(*PROJECT(*place.geometry.coordinates)))
        for name in (p.name, *p.aliases):
            if name:
                by_name[branch_name(name)].add(i)
        for ref in p.source_records:
            for fsq_id in upstream.get(ref, ()):
                by_upstream[fsq_id].add(i)
    actions, decisions = [], []
    new_by_name = defaultdict(list)
    exact_addressed_pins = set()
    order = sorted(
        rows,
        key=lambda r: (
            r["refreshed"] or date(1, 1, 1),
            r["raw_address"] is not None,
            r["id"],
        ),
        reverse=True,
    )
    for row in order:
        key = normalized_name(row["name"])
        category = row["category"]
        distance = lambda i: row["point"].distance(anchors[i])  # noqa: E731
        same_id = sorted(by_upstream[row["id"]])
        near = sorted(
            (
                i
                for i in by_name[branch_name(row["name"])]
                if distance(i) <= (500 if category in HOUSING else 120)
            ),
            key=lambda i: (distance(i), i),
        )
        target = None
        invalid_name = not key or len(key) < 3 or key in GENERIC or key.isnumeric()
        inactive = row["closed"] or set(row["flags"]) & INACTIVE
        address_key = normalized_name(row["raw_address"])
        exact_key = (key, tuple(row["coords"]), address_key, tuple(sorted(row.get("labels", ()))))
        repeated_assertion = address_key and exact_key in exact_addressed_pins
        if (
            row["inside"]
            and address_key
            and not inactive
            and not invalid_name
            and not row.get("region_conflict")
        ):
            exact_addressed_pins.add(exact_key)
        action = {
            "id": row["id"],
            "name": row["name"],
            "coords": row["coords"],
            "category": category,
            "address": row["address"],
            "retrieved": retrieval_date.isoformat(),
            "refreshed": row["refreshed"].isoformat() if row["refreshed"] else None,
        }
        if not row["inside"]:
            continue
        if inactive:
            reason = "closed_or_flagged"
        elif row.get("region_conflict"):
            reason = "conflicting_region"
        elif invalid_name:
            reason = "missing_or_generic_name"
        elif repeated_assertion:
            reason = "duplicate_identical_addressed_pin"
        elif len(same_id) == 1 and distance(same_id[0]) <= 75:
            target, reason = same_id[0], "shared_foursquare_id"
        elif len(same_id) == 1:
            reason = "shared_id_coordinate_conflict"
        elif same_id:
            reason = "ambiguous_shared_id"
        elif category is None or category == "conflicting":
            reason = "unclassified_or_conflicting"
        elif row["refreshed"] is None or (retrieval_date - row["refreshed"]).days > 1096:
            reason = "stale_unconfirmed"
        elif near:
            target, reason = nearby_decision(near, row, places, distance)
        elif row["id"] in raw_ids:
            reason = "raw_overture_lineage_without_index_match"
        elif category == "residential" and not residential_identity(key, row):
            reason = "residential_complex_identity_uncertain"
        elif any(
            row["point"].distance(previous["point"]) <= (120 if category in HOUSING else 65)
            for previous in new_by_name[branch_name(row["name"])]
        ):
            reason = "possible_foursquare_duplicate_or_branch"
        else:
            new_by_name[branch_name(row["name"])].append(row)
            reason = "new_search_entry"
            actions.append({"kind": "new", **action})
        sources = []
        if target is not None:
            existing = places[target].properties
            sources = existing.sources
            # Shared identity does not overwrite address or geometry. Only supply current gaps.
            fresh = row["refreshed"] and (retrieval_date - row["refreshed"]).days <= 1096
            address = row["address"] if fresh and not existing.address else None
            actions.append(
                {
                    **action,
                    "kind": "merge",
                    "target": existing.entity_id,
                    "address": address,
                    "name": row["name"]
                    if reason == "shared_foursquare_id"
                    and (
                        key == normalized_name(existing.name)
                        or len(set(key.split()) & set(normalized_name(existing.name).split())) >= 2
                    )
                    else existing.name,
                }
            )
        decisions.append(
            {
                **action,
                "side": row["side"],
                "decision": reason,
                "source_category": row.get("source_category", category),
                "labels": row.get("labels", []),
                "sources": sources,
                "existing_distance_m": round(
                    distance(target if target is not None else (same_id or near)[0]), 2
                )
                if target is not None or same_id or near
                else None,
            }
        )
    return actions, decisions


def upstream_index(core, config):
    layer = core / "overture" / f"places-{config['overture_release']}.parquet"
    frame = pd.read_parquet(layer, columns=["id", "sources"])
    refs = defaultdict(set)
    for row in frame.itertuples():
        lineage = [] if row.sources is None else row.sources
        refs[f"overture:{row.id}"].update(
            key for provider, key in upstream_keys({"lineage": lineage}) if provider == SOURCE
        )
    return refs, {key for source in refs.values() for key in source}


def inventory_summary(rows):
    return {
        "records": len(rows),
        "closed": sum(r["closed"] is not None for r in rows),
        "missing_names": sum(not r["name"] for r in rows),
        "missing_street_address": sum(not r["raw_address"] for r in rows),
        "missing_labels": sum(not r["labels"] for r in rows),
        "categories": dict(Counter(r["category"] or "unclassified" for r in rows)),
        "frequent_labels": Counter(label for r in rows for label in r["labels"]).most_common(30),
        "refresh_years": dict(
            sorted(Counter(r["refreshed"].year for r in rows if r["refreshed"]).items())
        ),
        "range": {
            key: [point.isoformat() for point in (min(values), max(values))] if values else []
            for key in ("created", "refreshed", "closed")
            if (values := [r[key] for r in rows if r[key] is not None])
        },
        "lon_lat_bounds": [
            [min(r["coords"][i] for r in rows), max(r["coords"][i] for r in rows)] for i in (0, 1)
        ]
        if rows
        else None,
    }


def apply_actions(places, plan, boundary):
    if plan["baseline_sha256"] != place_digest(places) or plan["licence"] != LICENSE:
        raise ValueError("Foursquare integration needs rebuilding against the current search index")
    by_id = {p.properties.entity_id: p.properties for p in places}
    for row in plan["actions"]:
        ref = f"{SOURCE}:{row['id']}"
        if row["kind"] == "merge":
            props = by_id[row["target"]]
            props.sources = sorted(set(props.sources) | {SOURCE})
            props.providers = sorted(set(props.providers) | {SOURCE})
            props.licenses = sorted(set(props.licenses) | {LICENSE})
            props.source_records = sorted(set(props.source_records) | {ref})
            if not props.address and row["address"]:
                props.address = row["address"]
            if row["name"] and row["name"] != props.name:
                props.aliases = sorted(set(props.aliases) | {row["name"]})
        elif boundary.covers(Point(row["coords"])):
            category = row["category"]
            places.append(
                PlaceMapFeature(
                    geometry={"type": "Point", "coordinates": row["coords"]},
                    properties={
                        "entity_id": ref,
                        "name": row["name"],
                        "category": category,
                        "sources": [SOURCE],
                        "providers": [SOURCE],
                        "licenses": [LICENSE],
                        "source_records": [ref],
                        "address": row["address"],
                        "hours_state": "unknown",
                        "potential_assistance": category in ASSISTANCE,
                        "map_visible": True,
                    },
                )
            )
    return places


def load_integration(core, places, boundary):
    path = core / "supplemental/foursquare" / RESULT
    if not path.is_file():
        return places
    plan = read_json(path)
    if plan.get("baseline_sha256") != place_digest(places):
        logging.getLogger(__name__).warning(
            "Foursquare supplement needs rebuilding against the current search index"
        )
        return places
    return apply_actions(places, plan, boundary)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=Path("."), type=Path)
    parser.add_argument("--baseline", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--publish", action="store_true")
    args = parser.parse_args()
    core = args.root / "data/vesu-expanded"
    folder = core / "supplemental/foursquare"
    config = read_json(core / "manifest.json")["configuration"]
    rows, metadata = read_export(folder, config)
    baseline = [PlaceMapFeature.model_validate(row) for row in read_json(args.baseline)]
    indexed, raw_ids = upstream_index(core, config)
    retrieval = date.fromisoformat(metadata["retrieved"])
    actions, decisions = match_plan(rows, baseline, indexed, raw_ids, retrieval)
    plan = {
        "licence": LICENSE,
        "baseline_sha256": place_digest(baseline),
        "export_sha256": metadata["sha256"],
        "actions": actions,
    }
    accounting = Counter(r["decision"] for r in decisions)
    accounting["outside_supported_boundary"] = sum(not r["inside"] for r in rows)
    for reason in ("duplicate_or_missing_id", "invalid_coordinates_or_country"):
        accounting[reason] = metadata["counts"].get(reason, 0)
    if sum(accounting.values()) != metadata["record_count"]:
        raise ValueError("Foursquare record disposition totals do not reconcile")
    report = {
        "export": metadata,
        "exclusive_accounting": dict(accounting),
        "bbox": inventory_summary(rows),
        "reporting": inventory_summary([r for r in rows if r["inside"]]),
        "extraction": inventory_summary([r for r in rows if r["extraction"]]),
        "reporting_upstream_id_overlap": sum(r["inside"] and r["id"] in raw_ids for r in rows),
        "decisions": decisions,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    write_json(args.out, report)
    if args.publish:
        write_json(folder / RESULT, plan)
    print(Counter(d["decision"] for d in decisions))


if __name__ == "__main__":
    main()
