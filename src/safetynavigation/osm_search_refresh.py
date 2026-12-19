"""Publish checked named-feature differences from a clean read of the same OSM PBF."""

import argparse
from pathlib import Path

from safetynavigation.enrichment_sources import read_json, sha256_file, write_json
from safetynavigation.place_matching import osm_details

RECEIPT = "osm-search-refresh.json"


def reference(row):
    return f"osm:{row['type']}/{row['id']}"


def snapshot_identity(snapshot):
    return {key: snapshot[key] for key in ("source", "bbox", "pbf_sha256")}


def refresh_delta(original, fresh):
    if snapshot_identity(original) != snapshot_identity(fresh):
        raise ValueError("The OSM snapshots use different source data or extraction bounds")
    previous = {reference(row): row for row in original["elements"]}
    candidates = []
    for row in fresh["elements"]:
        tags = row.get("tags", {})
        name, _, address = osm_details(tags)
        if (name or address) and previous.get(reference(row)) != row:
            candidates.append(row)
    return candidates


def search_osm_records(root, base):
    core = root / "data/vesu-expanded"
    path = core / "supplemental" / RECEIPT
    if not path.is_file():
        return base
    refresh = read_json(path)
    manifest = read_json(core / "manifest.json")["configuration"]
    if refresh["pbf_sha256"] != manifest["osm_sha256"]:
        raise ValueError("The named OSM refresh uses a different regional PBF")
    return {**base, **{reference(row): row for row in refresh["elements"]}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("original", type=Path)
    parser.add_argument("fresh", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    original, fresh = read_json(args.original), read_json(args.fresh)
    entries = refresh_delta(original, fresh)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    write_json(
        args.out,
        {
            **snapshot_identity(fresh),
            "clean_extract_sha256": sha256_file(args.fresh),
            "baseline_extract_sha256": sha256_file(args.original),
            "extracted_utc": fresh["extracted_utc"],
            "elements": entries,
        },
    )
    print(f"{len(entries)} new or changed named/address OSM source records")


if __name__ == "__main__":
    main()
