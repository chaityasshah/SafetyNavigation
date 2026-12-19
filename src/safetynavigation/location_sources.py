"""Acquire separate, bounded search inputs without modifying the routing snapshots."""

import argparse
from pathlib import Path

from pyproj import Transformer
from shapely import transform

from safetynavigation.enrichment_sources import SourceUnavailable, overture_extract, read_json
from safetynavigation.osm_features import UTM, WGS84
from safetynavigation.osm_snapshot import SnapshotError, load_snapshot
from safetynavigation.pilot_boundaries import study_areas

AREAS = {"vesu": "vesu", "vidyavihar": "mumbai"}
RELEASE = "2026-11-18.0"


def area_config(root, area):
    config = read_json(root / "config/remote_sensing.json")["areas"][AREAS[area]]
    if "boundaries" in config:
        config["boundaries"] = root / config["boundaries"]
    return config


def cache(root, area):
    return root / "data/location-search" / area


def places_bbox(root, area, scope):
    if area == "vesu":
        path = root / "data/vesu/enrichment/raw" / f"places-{RELEASE}.json"
        if path.is_file():
            return tuple(read_json(path)["bbox"])
    project = Transformer.from_crs(UTM, WGS84, always_xy=True).transform
    return tuple(round(n, 7) for n in transform(scope, project, interleaved=False).bounds)


def osm_search_query(bbox):
    west, south, east, north = bbox
    return f"""[out:json][timeout:40][bbox:{south},{west},{north},{east}];
(
  nwr["building"]["name"][!"highway"];
  nwr["building"]["name:en"][!"highway"];
  nwr["landuse"="residential"]["name"];
  nwr["residential"]["name"];
  nwr["place"~"^(neighbourhood|suburb|quarter|city_block|locality)$"]["name"];
  nwr["addr:housename"][!"highway"];
  nwr["addr:housenumber"]["addr:street"][!"highway"];
);
out meta geom;
out count;"""


def osm_locations(root, area, bbox, *, offline):
    return load_snapshot(
        osm_search_query(bbox), cache(root, area) / "osm-addresses.json", offline=offline
    )


def overture_locations(root, area, bbox, *, offline):
    folder = root / "data/vesu/enrichment/raw" if area == "vesu" else cache(root, area)
    return overture_extract(folder, bbox, RELEASE, offline=offline)


def acquire(root, areas, *, offline):
    for area in areas:
        _, scope = study_areas(area_config(root, area), UTM)
        bbox = places_bbox(root, area, scope)
        for name, load in (("OpenStreetMap", osm_locations), ("Overture", overture_locations)):
            try:
                rows, receipt = load(root, area, bbox, offline=offline)
                print(area, name, len(rows), receipt["retrieved_utc"])
            except (OSError, SnapshotError, SourceUnavailable) as exc:
                print(f"{area} {name} unavailable: {exc}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--area", choices=tuple(AREAS), action="append")
    parser.add_argument("--offline", action="store_true")
    args = parser.parse_args()
    acquire(args.root, args.area or AREAS, offline=args.offline)
