"""Offline comparison over archived public places and seeded mapped junction pairs."""

import argparse
import cProfile
import json
import pstats
from collections import Counter
from dataclasses import replace
from datetime import datetime
from hashlib import sha256
from itertools import combinations
from pathlib import Path
from statistics import median, quantiles
from time import perf_counter

import networkx as nx
from shapely.geometry import Point

from safetynavigation.assertions import LOCAL, EvidenceIndex, Policy
from safetynavigation.candidate_search import search
from safetynavigation.comparison import ComparisonEngine, Request, _evaluate
from safetynavigation.enrichment_sources import read_json
from safetynavigation.remote_sensing import study_areas
from safetynavigation.route_context import PlaceIndex
from safetynavigation.routing_replay import areas

DEPARTURE = datetime(2026, 11, 29, 20, tzinfo=LOCAL)
POLICY = Policy()
DETOURS = (0.10, 0.20, 0.30)
SETTINGS = (("distance", 100), ("hybrid", 24))
SWEEP = (("distance", 24), ("penalty", 24), ("hybrid", 12), ("hybrid", 40))


def junction_pairs(network, polygon):
    """Sample two pairs per separation, density and main-road stratum."""
    graph = network.graph
    connected = max(
        nx.strongly_connected_components(graph), key=lambda nodes: (len(nodes), -min(nodes))
    )
    vertices = []
    used = set()
    for node in sorted(connected):
        data = graph.nodes[node]
        point = Point(data["x"], data["y"])
        if node != data["osm_id"] or point.coords[0] in used or not polygon.covers(point):
            continue
        neighbors = set(graph.successors(node)) | set(graph.predecessors(node))
        if len(neighbors) < 3:
            continue
        used.add(point.coords[0])
        mains = {"trunk", "primary", "secondary", "tertiary"}
        is_main = any(data.get("highway") in mains for *_, data in graph.edges(node, data=True))
        vertices.append((node, point, len(neighbors), is_main))
    strata = {}
    for (a, ap, ad, am), (b, bp, bd, bm) in combinations(vertices, 2):
        direct = ap.distance(bp)
        if not 180 <= direct < 1250:
            continue
        band = 0 if direct < 420 else 1 if direct < 750 else 2
        group = (band, ad >= 4 or bd >= 4, am or bm)
        rank = sha256(f"phase5b-v1:{a}:{b}".encode()).digest()
        strata.setdefault(group, []).append((rank, a, b, ap, bp, direct))
    selected = []
    for group, rows in sorted(strata.items()):
        for _, a, b, ap, bp, distance in sorted(rows)[:1]:
            selected.append((a, b, ap, bp, distance, group))
    remainder = sorted((*row, group) for group, rows in strata.items() for row in sorted(rows)[1:])
    selected.extend(row[1:] for row in remainder[: 12 - len(selected)])
    return [
        (
            f"J{i:02}",
            network.unproject(ap.x, ap.y),
            network.unproject(bp.x, bp.y),
            {"osm_nodes": [a, b], "separation_m": round(distance, 1), "stratum": group},
        )
        for i, (a, b, ap, bp, distance, group) in enumerate(selected, 1)
    ]


def metrics(result, found, preferences):
    picks = {}
    for pref, data in preferences.items():
        route = next((r for r in data.routes if r.route_id == data.preference_route), None)
        picks[pref] = (route.main_road_share, route.turns) if route else None
    return {
        "state": result.state,
        "reasons": result.reasons,
        "winner": result.illumination_winner,
        "stop": result.search_stop,
        "examined": result.candidates_examined,
        "similar": found.similar,
        "duplicates": found.duplicates,
        "pool_size": len(found.routes),
        "inventory": result.poi_inventory,
        "routes": [
            {
                "id": r.route_id,
                "m": r.distance_m,
                "detour": r.detour_pct,
                "physical": r.physical_overlap,
                "near": r.near_parallel_overlap,
                "main": r.main_road_share,
                "turns": r.turns,
                "illumination": r.illumination.score,
                "bounds": r.illumination.bounds,
            }
            for r in result.routes
        ],
        "preferences": picks,
    }


def summary(rows):
    bands = {}
    for r in rows:
        bands.setdefault((r["strategy"], r["budget"], r["detour"]), []).append(r)
    aggregate = []
    for (strategy, budget, detour), subset in bands.items():
        times = [r["seconds"] for r in subset]
        alternatives = [x for r in subset for x in r["routes"][1:]]
        routes = [r for r in subset if r["routes"]]

        def improvements(preference, key, index, sign):
            return [
                sign * (r["preferences"][preference][index] - r["routes"][0][key])
                for r in routes
                if r["preferences"][preference] and r["routes"][0][key] is not None
            ]

        main = improvements("main_road", "main", 0, 1)
        turns = improvements("fewest_turns", "turns", 1, -1)
        aggregate.append(
            {
                "strategy": strategy,
                "budget": budget,
                "detour": detour,
                "n": len(subset),
                "s_median": median(times),
                "s_p95": quantiles(times, n=100, method="inclusive")[94]
                if len(times) > 1
                else times[0],
                "s_max": max(times),
                "examined_median": median(r["examined"] for r in subset),
                "display_alternatives": len(alternatives),
                "pairs_with_alternative": sum(len(r["routes"]) > 1 for r in subset),
                "budget_exhausted": sum(r["stop"] == "candidate_limit" for r in subset),
                "similar_median": median(r["similar"] for r in subset),
                "duplicate_median": median(r["duplicates"] for r in subset),
                "detour_min_med_max": [
                    min(x["detour"] for x in alternatives),
                    median(x["detour"] for x in alternatives),
                    max(x["detour"] for x in alternatives),
                ]
                if alternatives
                else None,
                "physical_median": median(x["physical"] for x in alternatives)
                if alternatives
                else None,
                "near_median": median(x["near"] for x in alternatives) if alternatives else None,
                "main_improved": sum(x > 1e-8 for x in main),
                "max_main_gain": max(main, default=0),
                "turns_improved": sum(x > 0 for x in turns),
                "max_turns_saved": max(turns, default=0),
                "states": Counter(r["state"] for r in subset),
            }
        )
    return aggregate


def run(mode):
    rows, catalog, loads, profiles = [], {}, {}, {}
    settings = read_json(Path("config/remote_sensing.json"))
    area_iter = iter(areas(timings=loads))
    for area, net, entities, archived, credit in area_iter:
        if mode == "profile" and area != "Vidyavihar":
            continue
        version = net.graph.graph["snapshot_sha256"]
        index = EvidenceIndex(version)
        start = perf_counter()
        places = PlaceIndex(
            entities,
            net,
            note=(
                "Cached OSM sample only. Zero matches do not establish absence."
                if area == "Vidyavihar"
                else "Cached OSM and Overture inventory. Real-world completeness is unknown."
            ),
        )
        loads[area]["poi_index_s"] = perf_counter() - start
        engine = ComparisonEngine(net, index, places=places, attribution=credit)
        if mode == "profile":
            p4 = next(pair for pair in archived if pair[0] == "P4")
            req = Request(p4[1], p4[2], DEPARTURE)
            profiler = cProfile.Profile()
            profiler.runcall(engine.compare, req)
            stats = pstats.Stats(profiler)
            keys = {
                "compare",
                "search",
                "_expanded_graph",
                "dijkstra_path",
                "shortest_simple_paths",
                "_bidirectional_dijkstra",
                "_route",
                "geometry_for",
                "nearby_overlap",
                "physical_overlap",
                "route_profile",
                "summarize",
                "road_context",
                "near",
                "physical_sequence",
                "diverse_routes",
            }
            for (file, _, name), (_, calls, own, cumulative, _) in stats.stats.items():
                if name in keys:
                    profiles.setdefault(name, []).append([Path(file).name, calls, own, cumulative])
            profiles["total_profile_s"] = stats.total_tt
            continue
        key = "vesu" if area == "Vesu" else "mumbai"
        polygon, _ = study_areas(settings["areas"][key], settings["metric_crs"])
        pairs = [(name, a, b, {"archived_m": distances}) for name, a, b, distances in archived]
        if mode in {"full", "repeat"}:
            pairs.extend(junction_pairs(net, polygon))
        catalog[area] = {
            "network_version": version,
            "pairs": [
                {"id": name, "origin": a, "destination": b, **details}
                for name, a, b, details in pairs
            ],
        }
        start = perf_counter()
        net.expanded_topology
        loads[area]["topology_prepare_s"] = perf_counter() - start
        for name, origin, destination, details in pairs:
            base = Request(origin, destination, DEPARTURE)
            expected = None
            all_settings = [(d, s, b) for d in DETOURS for s, b in SETTINGS]
            if mode == "sweep":
                all_settings = [(0.30, s, b) for s, b in SWEEP]
            if mode == "repeat":
                all_settings = [(d, "hybrid", 24) for d in DETOURS]
            if mode == "full":
                all_settings += [(0.30, "distance", 24)]
            for detour, strategy, budget in all_settings:
                req = replace(
                    base, detour_limit=detour, search_strategy=strategy, candidate_limit=budget
                )
                start = perf_counter()
                found = search(net, req, index)
                result = _evaluate(net, index, places, credit, req, POLICY, found=found)
                seconds = perf_counter() - start
                baseline = result.routes[0].distance_m if result.routes else None
                if baseline is None:
                    raise ValueError(f"Junction pair disconnected or ambiguous: {area}/{name}")
                archived_m = details.get("archived_m")
                if archived_m and abs(baseline - archived_m[0]) > 0.1:
                    raise ValueError(f"Archived baseline mismatch: {area}/{name}")
                if expected is not None and abs(expected - baseline) > 1e-6:
                    raise ValueError(f"Baseline mismatch: {area}/{name}")
                expected = baseline
                if result.illumination_winner:
                    raise ValueError("Unexpected real-world illumination winner")
                preferences = {
                    pref: _evaluate(
                        net,
                        index,
                        places,
                        credit,
                        replace(req, preference=pref),
                        POLICY,
                        found=found,
                    )
                    for pref in ("main_road", "fewest_turns")
                }
                record = metrics(result, found, preferences)
                if strategy == "hybrid" and detour == 0.30 and budget == 24:
                    late = engine.compare(replace(req, departure=DEPARTURE.replace(hour=23)))
                    record["late_night_state"] = late.state
                    if late.illumination_winner or late.state != result.state:
                        raise ValueError(f"Unexpected late-night result: {area}/{name}")
                rows.append(
                    {
                        "area": area,
                        "pair": name,
                        "strategy": strategy,
                        "budget": budget,
                        "detour": detour,
                        "seconds": seconds,
                        **record,
                    }
                )
    return {
        "loads": loads,
        "catalog": catalog,
        "profile": profiles,
        "summary": summary(rows),
        "rows": rows,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("full", "profile", "sweep", "repeat"), default="full")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    result = run(args.mode)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
