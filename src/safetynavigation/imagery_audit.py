"""Offline Mapillary feasibility audit using approved geometry and a local authorized export."""

import argparse
import json
from datetime import date
from itertools import pairwise
from pathlib import Path

import osmnx as ox
from pyproj import Transformer
from shapely.geometry import LineString
from shapely.ops import linemerge

from safetynavigation.enrichment_sources import read_json, sha256_file, write_json
from safetynavigation.imagery_coverage import (
    Proximity,
    freshness_groups,
    summarize_frames,
    validate_export,
)
from safetynavigation.imagery_map import write_map
from safetynavigation.osm_features import UTM, WGS84, walking_graph
from safetynavigation.osm_snapshot import load_snapshot
from safetynavigation.remote_sensing import study_areas
from safetynavigation.vesu_audit import example_alternative

DISTANCES = (10, 20, 30)
ROUTE_RADIUS = 20


def scoped_lines(physical, polygon):
    output = []
    for key, record in physical.items():
        line = record["geometry"].intersection(polygon)
        if line.length > 0:
            output.append((key, line))
    return output


def pair_routes(graph, pilot, archived):
    simple = ox.convert.to_digraph(graph, weight="length")
    routes = []
    for index, pair in enumerate(archived, start=1):
        replay = example_alternative(
            simple, pair["from_osm_node"], pair["to_osm_node"], pilot, include_paths=True
        )
        paths = replay.pop("paths")
        if replay != pair:
            raise ValueError("Cached route criteria no longer reproduce the archived sample")
        for label, nodes in paths.items():
            edges = [simple[u][v]["geometry"] for u, v in pairwise(nodes)]
            route = linemerge(edges)
            if route.geom_type != "LineString":
                raise ValueError("Sample route is not continuous")
            # Preserve the edge order for route gap measurement.
            points = [edges[0].coords[0]]
            for edge in edges:
                points.extend(edge.coords[1:])
            routes.append(
                {
                    "pair_id": f"P{index}",
                    "kind": label,
                    "geometry": LineString(points),
                    "edges": edges,
                    "from_osm_node": pair["from_osm_node"],
                    "to_osm_node": pair["to_osm_node"],
                }
            )
    return routes


def audit(export_path, config_path, area_name, data_dir, output, reference):
    settings = read_json(config_path)
    area = settings["areas"][area_name]
    crs = settings["metric_crs"]
    if crs != UTM:
        raise ValueError("Align the OSM graph builder CRS with the configured metric CRS")
    pilot, extraction = study_areas(area, crs)
    query = Path(area["osm_query"]).read_text(encoding="utf-8").strip()
    elements, osp = load_snapshot(query, data_dir / area["osm_snapshot"], offline=True)
    graph, physical, _ = walking_graph(elements, extraction)
    previous = read_json(data_dir / "processed" / area_name / "report.json")
    if previous["network"]["input"]["response_sha256"] != osp["response_sha256"]:
        raise ValueError("OSM snapshot no longer matches the Phase 3C route sample")
    routes = pair_routes(graph, pilot, previous["network"]["example_pairs"])
    to_metric = Transformer.from_crs(WGS84, crs, always_xy=True)
    frames, metadata = validate_export(
        export_path, area["download_bbox_lon_lat"], to_metric.transform
    )
    report = {
        "evidence_kind": "capture_metadata_proximity_proxy",
        "area": area_name,
        "reference_date_utc": reference.isoformat(),
        "metric_crs": crs,
        "config_sha256": sha256_file(config_path),
        "metadata": metadata,
        "osm_snapshot": osp,
        "osm_phase_3c_report_sha256": sha256_file(
            data_dir / "processed" / area_name / "report.json"
        ),
        "network_scopes": {},
        "routes": [],
        "route_pair_differences": {},
    }
    report_lines = []
    extraction_lines = []
    extraction_frames = []
    detail_by_scope = {}
    for name, polygon in (("extraction", extraction), ("reporting", pilot)):
        lines = scoped_lines(physical, polygon)
        scoped = [frame for frame in frames if polygon.covers(frame.point)]
        grouped, cutoffs = freshness_groups(scoped, reference)
        report["capture_cutoffs_utc_inclusive"] = {
            key: value.isoformat() for key, value in cutoffs.items()
        }
        counts = summarize_frames(scoped, polygon.centroid)
        scope_metrics, detail_by_scope[name] = {}, {}
        for freshness, sample in grouped.items():
            distances = {}
            for distance in DISTANCES:
                proxy = Proximity(sample, distance)
                spatial, details = proxy.network(lines)
                distances[str(distance)] = spatial
                detail_by_scope[name][f"{freshness}_{distance}m"] = details
                if name == "reporting" and distance == ROUTE_RADIUS:
                    for route in routes:
                        route.setdefault("freshness", {})[freshness] = proxy.route(route["edges"])
            scope_metrics[freshness] = {
                "frames_in_scope": len(sample),
                "by_distance_m": distances,
                "solar_class_estimate": summarize_frames(sample)["solar_class_estimate"],
            }
        report["network_scopes"][name] = {"frames": counts, "freshness": scope_metrics}
        if name == "reporting":
            report_lines = lines
        else:
            extraction_lines, extraction_frames = lines, scoped
    report["routes"] = [
        {key: value for key, value in route.items() if key not in {"edges", "geometry"}}
        for route in routes
    ]
    for route in report["routes"]:
        group = report["route_pair_differences"].setdefault(route["pair_id"], {})
        group[route["kind"]] = route["freshness"]
    for name, members in report["route_pair_differences"].items():
        report["route_pair_differences"][name] = (
            {
                freshness: (
                    members["alternative"][freshness]["covered_pct"]
                    - members["shortest"][freshness]["covered_pct"]
                )
                for freshness in members["shortest"]
            }
            if "alternative" in members
            else None
        )
    output.mkdir(parents=True, exist_ok=True)
    write_json(output / "report.json", report)
    write_json(output / "segment_proximity.json", detail_by_scope)
    write_map(
        output / "coverage-map.html",
        area["name"],
        pilot,
        extraction,
        report_lines,
        extraction_frames,
        detail_by_scope["reporting"]["all_20m"],
        detail_by_scope["reporting"]["preceding_12_months_20m"],
        routes,
        reference,
        extraction_lines=extraction_lines,
    )
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--export", type=Path, required=True)
    parser.add_argument("--config", type=Path, default=Path("config/remote_sensing.json"))
    parser.add_argument("--area", default="mumbai")
    parser.add_argument("--data-dir", type=Path, default=Path("data/remote_sensing"))
    parser.add_argument("--output", type=Path)
    parser.add_argument("--reference-date", type=date.fromisoformat, default=date(2026, 11, 29))
    args = parser.parse_args()
    try:
        output = args.output or args.data_dir / "imagery" / args.area
        result = audit(
            args.export, args.config, args.area, args.data_dir, output, args.reference_date
        )
    except (OSError, ValueError, KeyError) as error:
        parser.error(str(error))
    print(
        json.dumps(
            {
                "metadata": result["metadata"],
                "reporting": result["network_scopes"]["reporting"]["frames"],
                "output": str(output),
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
