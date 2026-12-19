"""Compare expanded place inventory vintages and replay an independent reference set."""

import argparse
import json
import re
from collections import Counter
from math import pi
from pathlib import Path
from statistics import median

from shapely import STRtree
from shapely.geometry import Point, shape

from safetynavigation.api.access import build_access, fallback_issue, mapped_records
from safetynavigation.api.config import Settings
from safetynavigation.api.geography import PlaceMapFeature, search_inventory
from safetynavigation.api.pilots import load_runtime
from safetynavigation.api.viewport import EXPANDED, ExpandedViewport
from safetynavigation.osm_features import PROJECT
from safetynavigation.place_matching import normalized_name

GROUPS = {
    "residential": {"residential", "named_property"},
    "education": {"school", "college"},
    "retail": {"shop", "supermarket", "convenience", "commercial_complex"},
    "food": {"food_drink"},
    "healthcare": {"hospital", "clinic", "pharmacy"},
    "public": {"landmark", "public_facility", "police", "transit"},
}


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def titles(places):
    return [place for place in places if place.properties.name]


def counts(places):
    rows = titles(places)
    categories = Counter(place.properties.category for place in rows)
    return {
        "named": len(rows),
        "categories": dict(sorted(categories.items())),
        "groups": {key: sum(categories[name] for name in values) for key, values in GROUPS.items()},
        "opening_hours_mapped": sum(p.properties.hours_state == "mapped_schedule" for p in rows),
        "opening_hours_conflicting": sum(p.properties.hours_state == "conflicting" for p in rows),
        "mapped_visible": sum(p.properties.map_visible for p in rows),
    }


def duplicate_candidates(places):
    records = titles(places)
    points = [Point(*PROJECT(*p.geometry.coordinates)) for p in records]
    keys = [normalized_name(p.properties.name) for p in records]
    tree = STRtree(points)
    return sum(
        int(j) > i and bool(keys[i]) and keys[i] == keys[j]
        for i, point in enumerate(points)
        for j in tree.query(point, predicate="dwithin", distance=30)
    )


def bands(places, center):
    groups = [[] for _ in range(5)]
    x, y = PROJECT(*center)
    for place in titles(places):
        distance = Point(*PROJECT(*place.geometry.coordinates)).distance(Point(x, y))
        if distance <= 5000.1:
            groups[min(4, int(distance // 1000))].append(place)
    return [
        {
            "ring_km": [i, i + 1],
            **counts(rows),
            "density_named_per_km2": len(rows) / (pi * (2 * i + 1)),
        }
        for i, rows in enumerate(groups)
    ]


def identifiers(value):
    name = normalized_name(value)
    name = re.sub(
        r"\b(?:coop|co operative|co op|service society|limited|ltd|private|pvt)\b", "", name
    )
    return " ".join(name.split())


def evaluate(index, references, area, records):
    observations = []
    for ref in references:
        available = index.search(ref["query"]).features
        expected = {identifiers(name) for name in (ref["query"], *ref.get("names", []))}
        address_terms = [identifiers(term) for term in ref.get("address_terms", [])]
        point = ref.get("position")
        reference_xy = Point(*PROJECT(*point)) if point else None
        rank = None
        distance = None
        endpoint = None
        for candidate_rank, place in enumerate(available, 1):
            props = place.properties
            matched_names = {identifiers(name) for name in [props.name, *props.aliases] if name}
            if not expected.intersection(matched_names):
                continue
            if address_terms and not all(
                term in identifiers(props.address or "") for term in address_terms
            ):
                continue
            if reference_xy is not None:
                distance = reference_xy.distance(Point(*PROJECT(*place.geometry.coordinates)))
                if distance > ref.get("tolerance_m", 100):
                    continue
            rank = candidate_rank
            endpoint = build_access(place, area, records)
            break
        issue = (
            fallback_issue(area.engine.network, place.geometry.coordinates, records)
            if endpoint
            else None
        )
        observations.append(
            {
                **ref,
                "first_five": [p.properties.name for p in available[:5]],
                "rank": rank,
                "distance_m": round(distance, 1) if distance is not None else None,
                "access": endpoint.preferred.source
                if endpoint and endpoint.preferred
                else (
                    "blocked"
                    if endpoint and issue
                    else "approximate"
                    if endpoint and endpoint.approximate_snap_m is not None
                    else "unresolved"
                    if endpoint
                    else None
                ),
                "snap_m": endpoint.approximate_snap_m if endpoint else None,
            }
        )
    correct = [r for r in observations if r["rank"]]
    distances = [r["distance_m"] for r in correct if r["distance_m"] is not None]
    return {
        "n": len(observations),
        "found": len(correct),
        "top1": sum(r["rank"] == 1 for r in correct),
        "top5": sum(r["rank"] <= 5 for r in correct),
        "wrong_return_top5": sum(
            bool(r["first_five"]) and not 0 < (r["rank"] or 0) <= 5 for r in observations
        ),
        "no_result": sum(not r["first_five"] for r in observations),
        "position_n": len(distances),
        "median_position_m": median(distances) if distances else None,
        "access": dict(Counter(r["access"] for r in correct)),
        "observations": observations,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument(
        "--snapshot", type=Path, help="Write the current index for later comparison"
    )
    parser.add_argument("--before", type=Path, help="Archived JSON list from the preceding runtime")
    parser.add_argument("--references", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    runtime = load_runtime(Settings(root=args.root, include_expanded=True))
    index = runtime.expanded_map
    if index is None:
        parser.error("Expanded runtime did not load")
    if args.snapshot:
        args.snapshot.write_text(
            json.dumps([p.model_dump(mode="json") for p in index.places], ensure_ascii=False),
            encoding="utf-8",
        )
    areas = read(args.root / "data/vesu/processed/boundaries.geojson")["features"]
    common = next(
        shape(feature["geometry"])
        for feature in areas
        if feature["properties"]["area"] == "reporting"
    )
    center = tuple(runtime.areas[EXPANDED].center)
    original = search_inventory(args.root, "vesu")
    previous = (
        [PlaceMapFeature.model_validate(row) for row in read(args.before)] if args.before else []
    )
    inventories = [
        ("original", original.features),
        ("expanded_before", previous),
        ("expanded_after", index.places),
    ]
    result = {
        name: {
            "same_700m_boundary": counts(
                p for p in places if common.covers(Point(p.geometry.coordinates))
            ),
            "full_footprint": counts(places),
            "possible_duplicate_pairs_within_30m": duplicate_candidates(places),
            **({"bands": bands(places, center)} if name.startswith("expanded") else {}),
        }
        for name, places in inventories
    }
    if args.references:
        references = read(args.references)
        area = runtime.service.areas[EXPANDED]
        records = mapped_records(args.root, EXPANDED)
        baseline = ExpandedViewport.__new__(ExpandedViewport)
        from safetynavigation.api.viewport import search_rows

        baseline.search_rows = search_rows(previous)
        result["benchmark"] = {
            "before": evaluate(baseline, references, area, records),
            "after": evaluate(index, references, area, records),
        }
    args.out.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
