"""Audit expanded snapshot endpoint evidence without changing live routing."""

import argparse
import json
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

import geopandas as gpd
import numpy as np
from shapely.geometry import mapping

from safetynavigation.api.access import AccessRecords, build_access, fallback_issue
from safetynavigation.api.geography import PlaceMapFeature
from safetynavigation.enrichment_sources import read_json, write_json
from safetynavigation.expansion import extent
from safetynavigation.osm_features import WGS84
from safetynavigation.routing import WalkingNetwork


def place_feature(row, anchor):
    return PlaceMapFeature.model_validate(
        {
            "geometry": mapping(anchor),
            "properties": {
                "entity_id": row.entity_id,
                "name": row.name if isinstance(row.name, str) else None,
                "category": row.category,
                "sources": json.loads(row.sources),
                "source_records": json.loads(row.record_ids),
                "providers": json.loads(row.upstream_providers),
                "licenses": [],
                "hours_state": "unknown",
                "potential_assistance": False,
            },
        }
    )


def audit(root):
    manifest = read_json(root / "manifest.json")
    config = manifest["configuration"]
    reporting, _, _ = extent(config)
    processed = root / "processed"
    network = WalkingNetwork.load(processed)
    boundary = gpd.GeoSeries([reporting], crs=config["metric_crs"]).to_crs(WGS84).item()
    area = SimpleNamespace(boundary=boundary, engine=SimpleNamespace(network=network))
    rows = read_json(root / "osm-elements.json")["elements"]
    records = AccessRecords({f"osm:{row['type']}/{row['id']}": row for row in rows})
    entities = gpd.read_parquet(processed / "entities.parquet")
    entities = entities.loc[entities["in_reporting_area"]].to_crs(WGS84)
    inventory = [place_feature(row, row.geometry) for row in entities.itertuples()]
    used = {ref for place in inventory for ref in place.properties.source_records}
    properties_path = processed / "osm-named-properties-and-addresses.parquet"
    extra_properties = 0
    if properties_path.exists():
        properties = gpd.read_parquet(properties_path).to_crs(WGS84)
        for row in properties.itertuples():
            if not isinstance(row.name, str) or not row.name or f"osm:{row.osm_key}" in used:
                continue
            anchor = row.geometry.representative_point()
            if not boundary.covers(anchor):
                continue
            candidate = SimpleNamespace(
                entity_id=f"osm:{row.osm_key}",
                name=row.name,
                category="named_property",
                sources='["osm"]',
                record_ids=json.dumps([f"osm:{row.osm_key}"]),
                upstream_providers='["osm"]',
            )
            inventory.append(place_feature(candidate, anchor))
            extra_properties += 1
    decisions = Counter()
    offsets = []
    for place in inventory:
        origin = place.geometry.coordinates
        result = build_access(place, area, records)
        if result.approximate_snap_m is not None:
            offsets.append(result.approximate_snap_m)
        if result.preferred:
            decisions[result.preferred.source] += 1
            continue
        if result.options:
            decisions["unresolved_multiple_options"] += 1
            continue
        decision = fallback_issue(network, origin, records)
        label = {
            "no_unique_snap": "unresolved_snap",
            "mapped_barrier": "unresolved_mapped_linear_barrier",
            "building_intersection": "unresolved_building_intersection",
        }.get(decision, "approximate_only")
        decisions[label] += 1
    total = len(inventory)
    return {
        "area_id": config["area_id"],
        "deduplicated_places_audited": total,
        "additional_named_properties": extra_properties,
        "counts": dict(sorted(decisions.items())),
        "percentages": {
            key: round(100 * count / total, 2) for key, count in sorted(decisions.items())
        },
        "snap_distance_m": {
            name: round(float(np.percentile(offsets, percentile)), 2)
            for name, percentile in (("p50", 50), ("p95", 95), ("max", 100))
        }
        if offsets
        else None,
        "snap_samples": len(offsets),
        "ambiguous_poi_merges_extraction": manifest["ambiguous_poi_merges"],
        "mapped_linear_barriers_in_envelope": len(records.barriers.geometries),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    args = parser.parse_args()
    results = audit(args.root)
    write_json(args.root / "access-audit.json", results)
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
