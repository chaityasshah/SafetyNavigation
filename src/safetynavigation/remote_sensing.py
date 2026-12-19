"""Reproduce the multi-area remote-sensing feasibility report offline."""

import argparse
import json
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
from pyproj import CRS
from shapely import union_all
from shapely.geometry import box

from safetynavigation.enrichment import imagery_coverage, mapillary_export
from safetynavigation.enrichment_sources import read_json, sha256_file, write_json
from safetynavigation.osm_features import UTM, walking_graph
from safetynavigation.osm_snapshot import SnapshotError, load_snapshot
from safetynavigation.pilot_boundaries import study_areas as study_areas
from safetynavigation.remote_features import (
    WGS84,
    Footprints,
    NativeCells,
    area_fraction,
    check_file,
    load_raster,
    transform_shape,
    zonal_stats,
)
from safetynavigation.remote_map import write_map
from safetynavigation.vesu_audit import connectivity, pilot_segments

EVIDENCE_KIND = "derived_environmental_context"


def data_info(path, source):
    return {
        "file": path.name,
        "bytes": path.stat().st_size,
        "sha256": sha256_file(path),
        "source": source,
        "acquisition": "owner-exported via Google Earth Engine",
    }


def local_network(config, input_dir, metric_crs, pilot, scope, *, fetch_osm):
    if "segments" in config:
        segments = gpd.read_parquet(config["segments"]).to_crs(metric_crs)
        return segments, {"state": "cached_audit", "file": config["segments"]}
    if "osm_query" not in config:
        return None, {"state": "not_configured"}
    if CRS.from_user_input(metric_crs) != CRS.from_user_input(UTM):
        raise ValueError("The existing OSM acquisition helper uses UTM zone 43N")
    request = Path(config["osm_query"]).read_text(encoding="utf-8").strip()
    if not box(*config["download_bbox_lon_lat"]).covers(transform_shape(scope, metric_crs, WGS84)):
        raise ValueError("OSM download box does not cover the candidate extraction area")
    try:
        elements, meta = load_snapshot(
            request, input_dir / config["osm_snapshot"], offline=not fetch_osm
        )
    except SnapshotError as error:
        return None, {"state": "unavailable", "reason": str(error)}
    graph, physical, topology = walking_graph(elements, scope)
    rows = list(pilot_segments(physical, pilot))
    if not rows:
        return None, {"state": "measured_empty", "input": meta, "raw_elements": len(elements)}
    segments = gpd.GeoDataFrame(rows, crs=metric_crs)
    diagnostics = connectivity(graph, pilot, {row["segment_id"]: row for row in rows})
    return segments, {
        "state": "measured",
        "input": meta,
        "raw_elements": len(elements),
        "physical_reporting_m": float(segments["report_m"].sum()),
        "physical_reporting_segments": len(rows),
        **topology,
        **diagnostics,
    }


def flatten_context(line, cells, dynamic, buildings, crs, buffers):
    stats = cells.measure(line)
    details = stats.pop("cells")
    result = {
        "evidence_kind": EVIDENCE_KIND,
        **{f"viirs_{name}": value for name, value in stats.items()},
        "viirs_native_cells": json.dumps(details, sort_keys=True),
        "building_nearest_m": buildings.nearest_distance(line),
    }
    for radius in buffers:
        zone = line.buffer(radius)
        building_values = buildings.measure(zone)
        dynamic_values = zonal_stats(dynamic, zone, crs)
        for source, values in (("building", building_values), ("dw", dynamic_values)):
            for name, value in values.items():
                result[f"{source}_{name}_{radius}m"] = (
                    json.dumps(value, sort_keys=True) if isinstance(value, dict) else value
                )
    return result


def summarize_segments(records, buffers):
    frame = pd.DataFrame(records)
    fields = ["viirs_avg_rad_length_weighted", "viirs_cf_cvg_length_weighted", "building_nearest_m"]
    for radius in buffers:
        fields.extend(
            f"dw_{name}_mean_{radius}m"
            for name in ("built", "trees", "grass", "bare", "observation_count")
        )
        fields.append(f"building_area_fraction_{radius}m")
    supports = ["viirs_avg_rad_valid_pct", "viirs_cf_cvg_valid_pct"]
    for radius in buffers:
        supports.extend(
            [
                f"dw_landcover_valid_pct_{radius}m",
                f"dw_observation_count_valid_pct_{radius}m",
                f"building_export_area_pct_{radius}m",
            ]
        )
    result = {"segments": len(frame), "summary": {}, "support": {}}
    weights = frame["geometry"].map(lambda value: value.length)
    for field in fields:
        data = frame[field].dropna()
        result["summary"][field] = {
            "segments_with_data": len(data),
            "min": float(data.min()) if len(data) else None,
            "median": float(data.median()) if len(data) else None,
            "max": float(data.max()) if len(data) else None,
        }
    for field in supports:
        data = frame[field].fillna(0)
        result["support"][field] = {
            "segments_any": int((data > 0).sum()),
            "segments_full": int((data >= 99.999).sum()),
            "length_weighted_segment_support_pct": min(
                100.0, float(np.average(data, weights=weights))
            ),
        }
    correlations = frame[fields].corr().round(3)
    support_counts = frame[fields].notna().astype(int)
    result["pearson_r"] = correlations.astype(object).where(correlations.notna(), None).to_dict()
    result["pearson_pair_counts"] = (support_counts.T @ support_counts).to_dict()
    lengths = {}
    for details in frame["viirs_native_cells"].map(json.loads):
        for c in details:
            if c["avg_rad"] is not None:
                key = c["cell_id"]
                lengths[key] = lengths.get(key, 0) + c["length_m"]
    result["valid_viirs_cell_lengths_m"] = lengths
    return result


def compare_pairs(routes, buffers):
    groups = {}
    for route in routes:
        groups.setdefault(route["pair"], []).append(route)
    comparisons = {}
    for pair, group in groups.items():
        if len(group) != 2:
            continue
        baseline, alternative = group
        cells = [
            set(
                row["cell_id"]
                for row in json.loads(route["viirs_native_cells"])
                if row["avg_rad"] is not None
            )
            for route in group
        ]
        fields = ["viirs_avg_rad_length_weighted", "viirs_cf_cvg_length_weighted"]
        for radius in buffers:
            fields.extend(
                f"dw_{kind}_mean_{radius}m" for kind in ("built", "trees", "grass", "bare")
            )
            fields.extend(
                (f"building_area_fraction_{radius}m", f"building_footprints_per_hectare_{radius}m")
            )
        comparisons[pair] = {
            "a": baseline["corridor"],
            "b": alternative["corridor"],
            "shared_native_cells": sorted(cells[0] & cells[1]),
            "union_native_cells": sorted(cells[0] | cells[1]),
            "b_minus_a": {
                key: alternative[key] - baseline[key]
                if alternative[key] is not None and baseline[key] is not None
                else None
                for key in fields
            },
        }
    return comparisons


def analyse_area(area_id, config, settings, input_dir, output_dir, *, fetch_osm):
    crs = CRS.from_user_input(settings["metric_crs"])
    if not crs.is_projected or any(axis.unit_name != "metre" for axis in crs.axis_info):
        raise ValueError("Choose a projected metric CRS for area and distance calculations")
    pilot, scope = study_areas(config, crs)
    sources = settings["sources"]
    paths = {key: input_dir / config[key] for key in ("viirs", "dynamic_world", "buildings")}
    for path in paths.values():
        check_file(path)
    viirs = load_raster(paths["viirs"], "viirs", sources["viirs"].get("grid"))
    dynamic = load_raster(
        paths["dynamic_world"], "dynamic_world", sources["dynamic_world"].get("grid")
    )
    footprints = Footprints(paths["buildings"], crs, scope)
    cells = NativeCells(viirs, crs)
    manifest = {}
    for key, grid in (("viirs", viirs), ("dynamic_world", dynamic)):
        raster_box = transform_shape(box(*grid.bounds), grid.crs, crs)
        manifest[key] = {
            **data_info(paths[key], sources[key]),
            **grid.metadata,
            "bounds_wgs84": list(transform_shape(box(*grid.bounds), grid.crs, WGS84).bounds),
            "reporting_bbox_overlap_pct": 100 * area_fraction(raster_box, pilot),
            "export_bbox_overlap_pct": 100 * area_fraction(raster_box, scope),
        }
    valid_cells = union_all(
        [
            cell
            for cell, row in zip(cells.cells, cells.records, strict=True)
            if row["avg_rad"] is not None
        ]
    )
    manifest["viirs"]["reporting_valid_cell_area_pct"] = 100 * area_fraction(valid_cells, pilot)
    manifest["viirs"]["export_valid_cell_area_pct"] = 100 * area_fraction(valid_cells, scope)
    manifest["buildings"] = {
        **data_info(paths["buildings"], sources["buildings"]),
        **footprints.metadata,
        "reporting_footprints": footprints.measure(pilot),
        "declared_export_footprints": footprints.measure(scope),
    }
    segments, network = local_network(config, input_dir, crs, pilot, scope, fetch_osm=fetch_osm)
    imagery = {"state": "owner_samples_only", "exact_spatial_overlap": None}
    if "mapillary_export" in config:
        box_wsen = config.get("download_bbox_lon_lat")
        if box_wsen is None:
            bounds = transform_shape(scope, crs, WGS84).bounds
            box_wsen = [float(value) for value in bounds]
        try:
            if segments is None:
                raise ValueError("Walking segments are needed for imagery overlap")
            export = mapillary_export(Path(config["mapillary_export"]), box_wsen)
            sections = segments.rename(columns={"segment_id": "section_id"})
            metrics, _ = imagery_coverage(export["frames"], sections, pilot, scope, crs)
            imagery = {
                "state": "measured_from_authorized_export",
                "retrieved_utc": export["retrieved_utc"],
                "overlap_proxy": metrics,
            }
        except (OSError, ValueError, KeyError, TypeError) as error:
            imagery = {"state": "unavailable", "reason": str(error)}
    buffers = settings["buffers_m"]
    receipts = {name: data["sha256"] for name, data in manifest.items()}
    records = []
    if segments is not None:
        for row in segments.itertuples():
            records.append(
                {
                    "area": area_id,
                    "segment_id": row.segment_id,
                    "way_id": row.way_id,
                    "length_m": row.geometry.length,
                    "geometry": row.geometry,
                    "sources_sha256": json.dumps(receipts, sort_keys=True),
                    **flatten_context(row.geometry, cells, dynamic, footprints, crs, buffers),
                }
            )
        gpd.GeoDataFrame(records, crs=crs).to_parquet(
            output_dir / "segment_context.parquet", index=False
        )
    routes = []
    if "routes" in config:
        for row in gpd.read_file(config["routes"]).to_crs(crs).itertuples():
            routes.append(
                {
                    "pair": row.pair,
                    "corridor": row.corridor,
                    "length_m": row.geometry.length,
                    **flatten_context(row.geometry, cells, dynamic, footprints, crs, buffers),
                }
            )
        write_json(output_dir / "route_context.json", routes)
    if "pois" in config:
        pois = gpd.read_parquet(config["pois"]).to_crs(crs)
        pois = pois.loc[pois["in_reporting_area"] & pois["sources"].str.contains("overture")]
    else:
        pois = None
    geometry = gpd.GeoDataFrame(
        {"area": ["reporting", "export_scope"]}, geometry=[pilot, scope], crs=crs
    )
    geometry.to_crs(WGS84).to_file(output_dir / "study_area.geojson", driver="GeoJSON")
    write_map(
        output_dir / "context-map.html",
        config["name"],
        crs,
        pilot,
        scope,
        cells,
        dynamic,
        footprints.frame,
        segments,
        pois,
    )
    report = {
        "area": area_id,
        "name": config["name"],
        "center_lon_lat": config["center_lon_lat"],
        "metric_crs": crs.to_string(),
        "reporting_bounds_wgs84": list(transform_shape(pilot, crs, WGS84).bounds),
        "export_bounds_wgs84": list(transform_shape(scope, crs, WGS84).bounds),
        "datasets": manifest,
        "network": network,
        "buffers_m": buffers,
        "dw_reporting_context": zonal_stats(dynamic, pilot, crs),
        "dw_export_context": zonal_stats(dynamic, scope, crs),
        "segments": summarize_segments(records, buffers) if records else None,
        "routes": routes,
        "paired_route_differences": compare_pairs(routes, buffers),
        "mapillary": imagery,
        "evidence_kind": EVIDENCE_KIND,
    }
    write_json(output_dir / "report.json", report)
    return report


def run(config_path, input_dir, output_dir, *, fetch_osm=False):
    settings = read_json(config_path)
    reports = []
    for area, config in settings["areas"].items():
        folder = output_dir / area
        folder.mkdir(parents=True, exist_ok=True)
        reports.append(analyse_area(area, config, settings, input_dir, folder, fetch_osm=fetch_osm))
    summary = {
        "areas": {
            report["area"]: {
                "network_state": report["network"]["state"],
                "segment_context_rows": (report["segments"] or {}).get("segments", 0),
                "route_context_rows": len(report["routes"]),
            }
            for report in reports
        },
        "owner_samples": settings.get("owner_samples"),
        "rasterio_version": rasterio.__version__,
        "gdal_version": rasterio.__gdal_version__,
    }
    write_json(
        output_dir / "manifest.json",
        {
            **summary,
            "config_sha256": sha256_file(config_path),
            "datasets_by_area": {report["area"]: report["datasets"] for report in reports},
        },
    )
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=Path("config/remote_sensing.json"))
    parser.add_argument("--inputs", type=Path, default=Path("data/remote_sensing"))
    parser.add_argument("--output", type=Path, default=Path("data/remote_sensing/processed"))
    parser.add_argument(
        "--fetch-osm",
        action="store_true",
        help="Allow acquisition of an uncached provisional walking extract",
    )
    args = parser.parse_args()
    try:
        summary = run(args.config, args.inputs, args.output, fetch_osm=args.fetch_osm)
    except (ValueError, OSError, KeyError) as error:
        parser.error(str(error))
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
