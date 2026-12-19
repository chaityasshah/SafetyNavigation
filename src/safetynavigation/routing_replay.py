"""Offline benchmark of previously published landmark pairs. No user-route logging."""

import argparse
import json
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from time import perf_counter

import geopandas as gpd

from safetynavigation.assertions import LOCAL, EvidenceIndex, Policy
from safetynavigation.candidate_search import search
from safetynavigation.comparison import ComparisonEngine, Request, _evaluate
from safetynavigation.enrichment_sources import read_json
from safetynavigation.imagery_audit import pair_routes
from safetynavigation.osm_features import inventory_pois, walking_graph
from safetynavigation.osm_snapshot import load_snapshot
from safetynavigation.remote_sensing import study_areas
from safetynavigation.route_context import PlaceIndex
from safetynavigation.routing import WalkingNetwork


def areas(*, timings=None):
    start = perf_counter()
    root = Path("data/vesu")
    version = read_json(root / "manifest.json")["response_sha256"]
    archived = read_json(root / "survey/examples.geojson")
    if archived["snapshot_sha256"] != version:
        raise ValueError("Vesu route snapshot mismatch")
    graph_started = perf_counter()
    net = WalkingNetwork.load(root / "processed")
    graph_seconds = perf_counter() - graph_started
    net.graph.graph["snapshot_sha256"] = version
    pois = gpd.read_parquet(root / "processed/pois.parquet")
    entities = gpd.read_parquet(root / "enrichment/entities.parquet")
    pairs = []
    for pair in read_json(Path("config/vesu_survey.json"))["pairs"]:
        pts = []
        for k in ("origin_osm_id", "destination_osm_id"):
            point = pois.loc[(pois.osm_id == pair[k]) & pois.in_reporting_area].geometry.iloc[0]
            p = point.representative_point()
            pts.append(net.unproject(p.x, p.y))
        distances = [
            f["properties"]["length_m"]
            for f in archived["features"]
            if f["properties"]["pair"] == pair["id"]
        ]
        pairs.append((pair["id"], *pts, distances))
    if timings is not None:
        timings["Vesu"] = {"load_s": perf_counter() - start, "graph_s": graph_seconds}
    yield (
        "Vesu",
        net,
        entities,
        pairs,
        (
            "© OpenStreetMap contributors · ODbL",
            "Overture Maps Places 2026-11-18.0; see source lineage",
        ),
    )
    start = perf_counter()
    root = Path("data/remote_sensing")
    config = read_json(Path("config/remote_sensing.json"))
    area = config["areas"]["mumbai"]
    pilot, scope = study_areas(area, config["metric_crs"])
    graph_started = perf_counter()
    elements, metadata = load_snapshot(
        Path(area["osm_query"]).read_text().strip(), root / area["osm_snapshot"], offline=True
    )
    graph, _, _ = walking_graph(elements, scope)
    graph.graph["snapshot_sha256"] = metadata["response_sha256"]
    net = WalkingNetwork(graph)
    graph_seconds = perf_counter() - graph_started
    previous = read_json(root / "processed/mumbai/report.json")["network"]
    if previous["input"]["response_sha256"] != metadata["response_sha256"]:
        raise ValueError("Vidyavihar snapshot mismatch")
    archived = pair_routes(graph, pilot, previous["example_pairs"])
    pairs = []
    for i, pair in enumerate(previous["example_pairs"], 1):
        pts = []
        for key in ("from_osm_node", "to_osm_node"):
            node = graph.nodes[pair[key]]
            pts.append(net.unproject(node["x"], node["y"]))
        name = f"P{i}"
        pairs.append((name, *pts, [r["geometry"].length for r in archived if r["pair_id"] == name]))
    entities, _ = inventory_pois(elements, scope)
    entities["entity_id"] = entities.osm_sources.map(lambda ids: ids[0])
    entities["sources"] = entities.osm_sources.map(lambda _: ("osm",))
    if timings is not None:
        timings["Vidyavihar"] = {"load_s": perf_counter() - start, "graph_s": graph_seconds}
    yield "Vidyavihar", net, entities, pairs, ("© OpenStreetMap contributors · ODbL",)


def run():
    output = []
    for area, net, entities, pairs, credit in areas():
        index = EvidenceIndex(net.graph.graph["snapshot_sha256"])
        places = PlaceIndex(entities, net)
        engine = ComparisonEngine(net, index, places=places, attribution=credit)
        for name, origin, dest, archive in pairs:
            req = Request(origin, dest, datetime(2026, 11, 29, 20, tzinfo=LOCAL))
            start = perf_counter()
            result = engine.compare(req)
            seconds = perf_counter() - start
            if not result.routes or abs(result.routes[0].distance_m - archive[0]) > 0.1:
                raise ValueError(f"Archived baseline mismatch: {area} {name}")
            row = {
                "area": area,
                "pair": name,
                "archived_m": [round(x, 1) for x in archive],
                "state": result.state,
                "reasons": result.reasons,
                "examined": result.candidates_examined,
                "pool": result.distinct_from_baseline_pool,
                "stop": result.search_stop,
                "seconds": round(seconds, 3),
                "routes": [],
                "detours": {},
                "preferences": {},
            }
            for r in result.routes:
                row["routes"].append(
                    {
                        "m": round(r.distance_m, 1),
                        "main_share": r.main_road_share,
                        "turns": r.turns,
                        "places": len(r.mapped_places),
                        "coverage": r.illumination.coverage,
                        "Q": r.illumination.sufficiency,
                        "score": r.illumination.score,
                        "bounds": r.illumination.bounds,
                        "unsupported_m": round(r.illumination.longest_insufficient[1], 1),
                    }
                )
            for detour in (0.1, 0.2, 0.3):
                setting = replace(req, detour_limit=detour)
                found = search(net, setting, index)
                row["detours"][str(detour)] = [len(found.routes), found.examined, found.stop]
            for pref in ("main_road", "fewest_turns"):
                other = _evaluate(
                    net, index, places, credit, replace(req, preference=pref), Policy(), found=found
                )
                pick = next((r for r in other.routes if r.route_id == other.preference_route), None)
                row["preferences"][pref] = (
                    [round(pick.distance_m, 1), pick.main_road_share, pick.turns] if pick else None
                )
            late = engine.compare(replace(req, departure=req.departure.replace(hour=23)))
            row["late_night_state"] = late.state
            output.append(row)
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = json.dumps(run(), indent=2, allow_nan=False)
    if args.output:
        args.output.parent.mkdir(exist_ok=True, parents=True)
        args.output.write_text(result + "\n", encoding="utf-8")
    else:
        print(result)


if __name__ == "__main__":
    main()
