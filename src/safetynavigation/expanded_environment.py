"""Validate supplied Earth Engine exports and derive contextual data on expanded edges."""

import argparse
import csv
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter

import geopandas as gpd
import numpy as np
import rasterio
from pyproj import CRS
from shapely.geometry import box

from safetynavigation.enrichment_sources import read_json, sha256_file, write_json
from safetynavigation.expansion import extent
from safetynavigation.remote_features import (
    Footprints,
    NativeCells,
    load_raster,
    transform_shape,
    zonal_stats,
)
from safetynavigation.web_overlays import colorize, image_png, source_layers

VIIRS = (
    "https://developers.google.com/earth-engine/datasets/catalog/NOAA_VIIRS_DNB_MONTHLY_V1_VCMCFG"
)
DYNAMIC = "https://developers.google.com/earth-engine/datasets/catalog/GOOGLE_DYNAMICWORLD_V1"
BUILDINGS = "GOOGLE/Research/open-buildings/v3/polygons"
BUFFER_M = 25


def provenance(path, config):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    if len(rows) != 1:
        raise ValueError("Expected one Earth Engine provenance row")
    row = rows[0]
    radius = config["supported_radius_m"]
    buffer = config["buffer_m"]
    checks = {
        "centre_lon": config["center_lon_lat"][0],
        "centre_lat": config["center_lon_lat"][1],
        "supported_radius_m": radius,
        "extraction_buffer_m": buffer,
        "extraction_radius_m": radius + buffer,
        "schema_version": 1,
    }
    if any(float(row[key]) != expected for key, expected in checks.items()):
        raise ValueError("Earth Engine receipt does not match the approved configuration")
    if (
        row["building_dataset"] != BUILDINGS
        or not row["evidence_review"].strip()
        or not row["dynamic_world_algorithm_versions"].strip()
        or not row["dynamic_world_qa_versions"].strip()
        or CRS.from_user_input(row["dynamic_world_crs"]) != CRS(config["metric_crs"])
        or CRS.from_user_input(row["viirs_crs"]) != CRS("EPSG:4326")
    ):
        raise ValueError(
            "Unexpected source identity, missing provenance or unsupported source grids"
        )
    month = datetime.fromisoformat(row["viirs_month"]).replace(tzinfo=UTC)
    window_start = datetime.fromisoformat(row["dynamic_world_start"]).replace(tzinfo=UTC)
    window_end = datetime.fromisoformat(row["dynamic_world_end_exclusive"]).replace(tzinfo=UTC)
    first, last = [
        datetime.fromtimestamp(float(row[key]) / 1000, UTC)
        for key in ("dynamic_world_first_scene_ms", "dynamic_world_last_scene_ms")
    ]
    if (
        month.day != 1
        or row["viirs_image_id"] != month.strftime("%Y%m%d")
        or int(row["dynamic_world_scene_count"]) <= 0
        or not window_start <= first <= last < window_end
    ):
        raise ValueError("Receipt date range or image identity is invalid")
    return (
        {key: value for key, value in row.items() if key not in {".geo", "system:index"}},
        first,
        last,
    )


def validate_grid(file, kind, receipt, extraction, crs):
    transform_values = tuple(float(value) for value in receipt[f"{kind}_transform"].split(","))
    expected_res = (1 / 240, 1 / 240) if kind == "viirs" else (10, 10)
    grid = load_raster(file, kind, {"crs": receipt[f"{kind}_crs"], "resolution": expected_res})
    a, b, c, d, e, f = transform_values
    if (
        not np.allclose((a, b, d, e), (grid.affine.a, 0, 0, grid.affine.e), rtol=0, atol=1e-9)
        or not np.allclose(
            ((grid.affine.c - c) / a, (grid.affine.f - f) / e),
            np.round(((grid.affine.c - c) / a, (grid.affine.f - f) / e)),
            rtol=0,
            atol=1e-4,
        )
        or grid.metadata["declared_nodata"] != [-9999] * len(grid.bands)
    ):
        raise ValueError(f"{kind}: grid alignment or NoData differs from the export contract")
    footprint = transform_shape(box(*grid.bounds), grid.crs, crs)
    if not footprint.buffer(0.25).covers(extraction):
        raise ValueError(f"{kind}: export footprint does not cover the 6 km extraction")
    count = grid.bands["cf_cvg" if kind == "viirs" else "observation_count"]
    if kind == "dynamic_world" and np.nanmax(count) > int(receipt["dynamic_world_scene_count"]):
        raise ValueError("Dynamic World pixel count exceeds the number of source scenes")
    return grid


def distribution(values):
    array = np.asarray(values, dtype=float)
    valid = array[np.isfinite(array)]
    return {
        "missing": int(array.size - valid.size),
        "valid": int(valid.size),
        **{
            key: float(np.percentile(valid, p)) if valid.size else None
            for key, p in (("min", 0), ("p05", 5), ("median", 50), ("p95", 95), ("max", 100))
        },
    }


def build(root):
    start = perf_counter()
    cfg = read_json(root / "manifest.json")
    config = cfg["configuration"]
    crs = config["metric_crs"]
    reporting, extraction, _ = extent(config)
    supported_radius = config["supported_radius_m"]
    extraction_radius = config["report_radius_m"] + config["buffer_m"]
    prefix = f"vesu_jash_r{supported_radius}_x{extraction_radius}_"
    raw = root / "earth-engine"
    files = {
        key: raw / (prefix + key + ext)
        for key, ext in (
            ("viirs", ".tif"),
            ("dynamic_world", ".tif"),
            ("buildings", ".geojson"),
            ("receipt", ".csv"),
        )
    }
    receipt, first, last = provenance(files["receipt"], config)
    viirs = validate_grid(files["viirs"], "viirs", receipt, extraction, crs)
    dynamic = validate_grid(files["dynamic_world"], "dynamic_world", receipt, extraction, crs)
    # Earth Engine exports an axis-aligned bounding rectangle for the projected circle.
    selection = box(*extraction.bounds)
    buildings = Footprints(files["buildings"], crs, selection)
    if buildings.frame.crs != CRS(crs) or not len(buildings.frame):
        raise ValueError("No usable exported building footprints")
    if not buildings.frame.geometry.intersects(selection.buffer(12)).all():
        raise ValueError("Exported footprint lies outside the recorded acquisition rectangle")
    cells = NativeCells(viirs, crs)
    processed = root / "processed"
    segments = gpd.read_parquet(processed / "edges.parquet").drop_duplicates("segment_id")
    records = []
    # All measurements stay in their original source grid or footprint geometry.
    for segment, line in zip(segments.segment_id, segments.geometry, strict=True):
        zone = line.buffer(BUFFER_M)
        rad = cells.measure(line)
        cover = zonal_stats(dynamic, zone, crs)
        density = buildings.measure(zone)
        records.append(
            {
                "segment_id": segment,
                "length_m": line.length,
                **{"viirs_" + key: value for key, value in rad.items() if key != "cells"},
                "viirs_source_cell_count": len(rad["cells"]),
                "dw_pixel_centres_25m": cover["pixel_centres"],
                **{
                    f"dw_{name}_{metric}_25m": cover[f"{name}_{metric}"]
                    for name in ("built", "trees", "grass", "bare", "observation_count")
                    for metric in ("valid_pct", "mean")
                },
                **{
                    f"dw_class_share_{key}_25m": value
                    for key, value in cover["landcover_share"].items()
                },
                **{f"building_{key}_25m": value for key, value in density.items()},
            }
        )
    features = gpd.GeoDataFrame(records, geometry=list(segments.geometry), crs=crs)
    destination = processed / "environment-segments.parquet"
    features.to_parquet(destination, index=False)
    # Reuse the established, compact display product, loaded only when the layer is enabled.
    web = root / "web"
    web.mkdir(exist_ok=True)
    layers = {}
    display_sources = {
        "viirs": {"catalog": VIIRS, "date": receipt["viirs_month"]},
        "dynamic_world": {
            "catalog": DYNAMIC,
            "start": receipt["dynamic_world_start"],
            "end_exclusive": receipt["dynamic_world_end_exclusive"],
        },
    }
    for kind, source in display_sources.items():
        with rasterio.open(files[kind]) as dataset:
            for id_, values, mask, colors, breaks, metadata in source_layers(dataset, kind, source):
                rgba = colorize(values, mask, colors, breaks)
                if not rgba[3].any():
                    continue
                png, coordinates = image_png(dataset, rgba, max_pixels=640)
                (web / f"{id_}.png").write_bytes(png)
                layers[id_] = {**metadata, "coordinates": coordinates}
    write_json(web / "layers.json", layers)
    buildings.frame[["geometry"]].to_parquet(
        processed / "environment-buildings.parquet", index=False
    )
    output = {
        "classification": "environmental context only",
        "network_sha256": sha256_file(processed / "edges.parquet"),
        "inputs": {
            key: {"file": p.name, "bytes": p.stat().st_size, "sha256": sha256_file(p)}
            for key, p in files.items()
        },
        "receipt": receipt,
        "first_scene_utc": first.isoformat(),
        "last_scene_utc": last.isoformat(),
        "viirs": viirs.metadata,
        "dynamic_world": dynamic.metadata,
        "buildings": buildings.metadata,
        "building_footprints_intersecting_reporting": int(
            buildings.frame.intersects(reporting).sum()
        ),
        "building_footprints_intersecting_extraction": int(
            buildings.frame.intersects(extraction).sum()
        ),
        "segments": len(features),
        "buffer_m": BUFFER_M,
        "segment_distributions": {
            key: distribution(features[key])
            for key in features.columns
            if key not in {"segment_id", "geometry"}
        },
        "outputs": {
            p.name: p.stat().st_size
            for p in [destination, processed / "environment-buildings.parquet", *web.glob("*.png")]
        },
        "seconds": round(perf_counter() - start, 2),
    }
    write_json(root / "environment-manifest.json", output)
    print(f"Validated four Earth Engine files and processed {len(features):,} physical segments.")
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, nargs="?", default=Path("data/vesu-expanded"))
    build(parser.parse_args().root)
