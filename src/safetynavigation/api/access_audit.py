"""Count automatic access decisions over the existing local search inventory."""

import json
from collections import Counter

from safetynavigation.api.access import build_access, mapped_records, read_reviews
from safetynavigation.api.config import Settings
from safetynavigation.api.pilots import load_runtime
from safetynavigation.api.routes import area_places


def audit_area(runtime, area_id):
    area = runtime.service.areas[area_id]
    inventory = area_places(area_id, runtime)
    records = mapped_records(runtime.root, area_id)
    reviews = read_reviews(runtime.root, area_id)
    decisions = Counter()
    properties = Counter()
    source_only_footprints = 0
    for place in inventory.features:
        automatic = build_access(place, area, records)
        reviewed = build_access(place, area, records, reviews) if reviews else automatic
        source_only_footprints += automatic.footprint is not None
        if automatic.preferred:
            decision = automatic.preferred.source
        elif automatic.options:
            decision = "ambiguous_access"
        elif automatic.approximate_snap_m is not None:
            decision = "approximate_only"
        else:
            decision = "no_unique_snap"
        decisions[decision] += 1
        is_property = place.properties.category not in {"street", "neighbourhood"}
        if is_property:
            properties[decision] += 1
        if reviewed.preferred and reviewed.preferred.source in {
            "reported_road",
            "locally_reviewed",
        }:
            decisions["optional_local_review"] += 1
    return {
        "searchable_records": len(inventory.features),
        "matched_osm_footprints": source_only_footprints,
        "osm_records": len(records),
        "mapped_linear_barriers": len(records.barriers.geometries),
        "decisions": dict(sorted(decisions.items())),
        "places_excluding_streets_and_neighbourhoods": sum(properties.values()),
        "place_decisions_without_manual_review": dict(sorted(properties.items())),
    }


if __name__ == "__main__":
    runtime = load_runtime(Settings())
    print(json.dumps({area: audit_area(runtime, area) for area in runtime.service.areas}, indent=2))
