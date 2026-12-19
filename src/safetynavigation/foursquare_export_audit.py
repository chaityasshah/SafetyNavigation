"""Audit a bounded, authorized Foursquare OS Places export before integration."""

import argparse
import csv
import json
from collections import Counter
from math import isfinite
from pathlib import Path

import geopandas as gpd
from shapely import STRtree
from shapely.geometry import Point

from safetynavigation.api.config import Settings
from safetynavigation.api.pilots import load_runtime
from safetynavigation.enrichment_sources import read_json
from safetynavigation.expansion import extent
from safetynavigation.osm_features import PROJECT
from safetynavigation.place_matching import normalized_name

EXPORT_LIMIT = 20_000
REQUIRED = {"fsq_place_id", "name", "longitude", "latitude", "category_labels", "date_closed"}


def export_rows(path, reporting):
    seen = set()
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if not REQUIRED.issubset(reader.fieldnames or ()):
            raise ValueError("Input does not have the bounded Foursquare export columns")
        for i, row in enumerate(reader):
            if i >= EXPORT_LIMIT:
                raise ValueError("Input exceeds the pilot row budget. Apply the SQL bounds first")
            ref = row["fsq_place_id"].strip()
            name = row["name"].strip()
            if not ref or not name or ref in seen:
                raise ValueError("Missing ID/name or repeated Foursquare ID")
            seen.add(ref)
            longitude, latitude = float(row["longitude"]), float(row["latitude"])
            if not all(map(isfinite, (longitude, latitude))) or not (
                -180 <= longitude <= 180 and -90 <= latitude <= 90
            ):
                raise ValueError("Invalid Foursquare coordinate")
            point = Point(*PROJECT(longitude, latitude))
            if reporting.covers(point):
                yield row, point, longitude, latitude


def matching_report(rows, index, upstream):
    coords = [Point(*PROJECT(*p.geometry.coordinates)) for p in index]
    spatial = STRtree(coords)
    names = [
        {normalized_name(name) for name in (p.properties.name, *p.properties.aliases) if name}
        for p in index
    ]
    for row, point, longitude, latitude in rows:
        ref = row["fsq_place_id"].strip()
        near = spatial.query(point, predicate="dwithin", distance=35)
        name = normalized_name(row["name"])
        candidates = [index[i].properties.entity_id for i in near if name and name in names[i]]
        status = (
            "provider_marked_closed"
            if row["date_closed"].strip()
            else "shared_overture_fsq_id"
            if ref in upstream
            else "nearby_same_name_review"
            if candidates
            else "unmatched_review"
        )
        yield {
            "fsq_place_id": ref,
            "name": row["name"],
            "longitude": longitude,
            "latitude": latitude,
            "address": row.get("address", ""),
            "locality": row.get("locality", ""),
            "category_labels": row["category_labels"],
            "status": status,
            "nearby_entity_ids": sorted(candidates),
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("export", type=Path)
    parser.add_argument("--notice", type=Path, required=True)
    parser.add_argument("--release", required=True)
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if not args.notice.is_file() or not args.notice.stat().st_size:
        parser.error("Provide the notice published with the authorized release")
    core = args.root / "data/vesu-expanded"
    config = read_json(core / "manifest.json")["configuration"]
    reporting, _, _ = extent(config)
    overture = gpd.read_parquet(
        core / "overture" / f"places-{config['overture_release']}.parquet",
        columns=["geometry", "sources"],
    )
    upstream = {
        str(item["record_id"])
        for lineage in overture.sources
        if lineage is not None
        for item in lineage
        if str(item.get("dataset") or item.get("provider")).casefold() in {"foursquare", "fsq"}
        and item.get("record_id")
    }
    runtime = load_runtime(Settings(root=args.root, include_expanded=True))
    if runtime.expanded_map is None:
        raise ValueError("Expanded inventory unavailable")
    rows = list(
        matching_report(export_rows(args.export, reporting), runtime.expanded_map.places, upstream)
    )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        json.dumps(
            {
                "release": args.release,
                "license": "Apache-2.0",
                "notice": args.notice.name,
                "counts": dict(Counter(row["status"] for row in rows)),
                "records": rows,
            },
            indent=2,
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )
    print(len(rows), Counter(row["status"] for row in rows))


if __name__ == "__main__":
    main()
