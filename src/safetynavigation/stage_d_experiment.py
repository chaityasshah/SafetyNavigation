"""Offline Stage D experiments using public walking-graph junctions only."""

import argparse
import json
from collections import Counter, defaultdict
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from time import perf_counter

import networkx as nx
import numpy as np
import pandas as pd
import shapely
from shapely.geometry import Point

from safetynavigation.api.access import build_access, fallback_issue, mapped_records
from safetynavigation.api.config import Settings
from safetynavigation.api.pilots import load_runtime
from safetynavigation.assertions import LOCAL
from safetynavigation.candidate_search import (
    overlap,
    physical_sequence,
    projected_heuristic,
    search,
)
from safetynavigation.comparison import Request
from safetynavigation.context_design_audit import MAIN, OPEN_FACING, correlation, quantiles
from safetynavigation.enrichment_sources import read_json, sha256_file, write_json
from safetynavigation.expanded_environment import validate_grid
from safetynavigation.expansion import extent
from safetynavigation.osm_features import element_geometry
from safetynavigation.remote_features import NativeCells, transform_shape
from safetynavigation.route_context import road_context

AREA = "vesu-expanded"
WINDOWS = (50, 100, 150)
DETOURS = (10, 20, 30)
BANDS = ((350, 1250), (1250, 3000), (3000, 7500))
HELP = {"hospital", "clinic", "pharmacy", "police"}
# Component order is frontage, main road, assistance, VIIRS.
WEIGHTS = {
    "two": (0.5, 0.5, 0, 0),
    "four": (0.35, 0.30, 0.20, 0.15),
    "equal": (0.25, 0.25, 0.25, 0.25),
    "road_grouped": (0.25, 0.50, 0.15, 0.10),
    "frontage_grouped": (0.50, 0.30, 0.10, 0.10),
    "minus_frontage": (0, 0.30, 0.20, 0.15),
    "minus_road": (0.35, 0, 0.20, 0.15),
    "minus_assistance": (0.35, 0.30, 0, 0.15),
    "minus_viirs": (0.35, 0.30, 0.20, 0),
}


def describe(values):
    values = pd.Series(list(values), dtype=float)
    finite = values.dropna()
    return {
        **quantiles(values),
        "mean": float(finite.mean()) if len(finite) else None,
    }


def digest(value):
    return int.from_bytes(sha256(str(value).encode()).digest()[:8], "big")


def samples(line):
    breaks = np.append(np.arange(0, line.length, 10.0), line.length)
    widths = np.diff(breaks)
    offsets = breaks[:-1] + widths / 2
    return widths, offsets, shapely.line_interpolate_point(line, offsets)


def nearest(tree, geometry):
    if not len(tree):
        return np.full(len(geometry), np.inf)
    indices, distances = tree.query_nearest(geometry, all_matches=False, return_distance=True)
    result = np.full(len(geometry), np.inf)
    result[indices[0]] = distances
    return result


def mapped_frontage(tree, points):
    return (
        np.bincount(tree.query(points, predicate="dwithin", distance=35)[0], minlength=len(points))
        > 0
    )


def road_accessibility(net, area, inventory, records):
    """Find facility access options and an explicitly weaker snap sensitivity cohort."""
    decisions = defaultdict(Counter)
    confirmed, approximate = [], []
    for p in inventory:
        category = p.properties.category
        if category not in HELP | {"public_facility", "transit"}:
            continue
        access = build_access(p, area, records)
        stats = decisions[category]
        stats["mapped_places"] += 1
        stats[p.properties.hours_state] += 1
        preferred = access.preferred
        if preferred and preferred.source in {"mapped_entrance", "mapped_access_path"}:
            stats[preferred.source] += 1
            if category in HELP:
                confirmed.append(net.snap(preferred.position))
        elif access.options:
            stats["ambiguous_or_other_options"] += 1
        elif access.approximate_snap_m is not None and access.approximate_snap_m <= 25:
            problem = fallback_issue(net, p.geometry.coordinates, records)
            stats[problem or "unverified_short_snap"] += 1
            if not problem and category in HELP:
                approximate.append(net.snap(p.geometry.coordinates))
        else:
            stats["unresolved_or_over_25m"] += 1
    return decisions, confirmed, approximate


def distance_to_facilities(net, entrances):
    """Reverse the directed graph; interior entrances seed only legal approaches."""
    starts = {}
    offsets = defaultdict(list)
    arcs = defaultdict(list)
    for use in net.arcs.values():
        arcs[use.segment_id].append(use)
    for snap in entrances:
        if isinstance(snap.node, int):
            starts[snap.node] = 0
            continue
        offsets[snap.segment_id].append(snap.offset_m)
        for use in arcs[snap.segment_id]:
            distance = abs(use.start_m - snap.offset_m)
            starts[use.u] = min(starts.get(use.u, np.inf), distance)

    seed = object()
    reversed_graph = nx.DiGraph()
    reversed_graph.add_nodes_from(net.graph)
    reversed_graph.add_node(seed)
    for u, v, row in net.graph.edges(data=True):
        old = reversed_graph.get_edge_data(v, u, {}).get("length", np.inf)
        if row["length"] < old:
            reversed_graph.add_edge(v, u, length=row["length"])
    for node, length in starts.items():
        reversed_graph.add_edge(seed, node, length=length)
    lengths = nx.single_source_dijkstra_path_length(
        reversed_graph, seed, cutoff=1200, weight="length"
    )
    directions = {s: {(arc.u, arc.v) for arc in uses} for s, uses in arcs.items()}
    return lengths, offsets, directions


def assistance_distances(access, use, distances):
    nodes, offsets, directions = access
    walking_direction = np.sign(use.end_m - use.start_m)
    # Uses in this benchmark run between junctions. Check every legal departure direction.
    best = use.length_m - distances + nodes.get(use.v, np.inf)
    bidirectional = (use.v, use.u) in directions[use.segment_id]
    if bidirectional:
        best = np.minimum(best, distances + nodes.get(use.u, np.inf))
    position = use.start_m + walking_direction * distances
    for offset in offsets.get(use.segment_id, ()):
        forward = walking_direction * (offset - position)
        approach = np.abs(forward) if bidirectional else np.where(forward >= 0, forward, np.inf)
        best = np.minimum(best, approach)
    return best


def decay(distance, scale=400):
    return np.where(distance <= 800, np.exp(-distance / scale), 0)


def main_nearness(tree, points):
    return np.clip(1 - nearest(tree, points) / 100, 0, 1)


def choose_pairs(net, reporting, center, landuse, per_stratum):
    """Deterministic, measured-distance strata; positions are public OSM graph nodes."""
    component = max(nx.strongly_connected_components(net.graph), key=len)
    nodes = {
        n: Point(data["x"], data["y"])
        for n, data in net.graph.nodes(data=True)
        if n in component and reporting.covers(Point(data["x"], data["y"]))
    }
    ids = np.array(sorted(nodes))
    xy = np.array([[nodes[n].x, nodes[n].y] for n in ids])
    sides = xy[:, 0] < center.x
    boundary = np.hypot(xy[:, 0] - center.x, xy[:, 1] - center.y) >= 4400
    rng = np.random.default_rng(18612)
    groups = defaultdict(list)
    taken = set()
    for i in rng.permutation(len(ids)):
        origin = int(ids[i])
        lengths = nx.single_source_dijkstra_path_length(
            net.graph, origin, cutoff=BANDS[-1][1], weight="length"
        )
        aerial = np.linalg.norm(xy - xy[i], axis=1)
        for j in rng.choice(np.flatnonzero((aerial >= 240) & (aerial <= 7500)), 100, replace=False):
            dest = int(ids[j])
            if origin in taken or dest in taken or dest not in lengths:
                continue
            band = next((b for b, (lo, hi) in enumerate(BANDS) if lo <= lengths[dest] < hi), None)
            if band is None:
                continue
            zone = "cross" if sides[i] != sides[j] else "west" if sides[i] else "east"
            rows = groups[zone, band]
            if len(rows) >= per_stratum:
                continue
            # Reserve two places per stratum for boundary journeys.
            at_boundary = bool(boundary[i] or boundary[j])
            if (
                not at_boundary
                and len(rows) >= per_stratum - 2
                and sum(row["boundary"] for row in rows) < 2
            ):
                continue
            pos = [net.unproject(*nodes[n].coords[0]) for n in (origin, dest)]
            try:
                snapped = [net.snap(p) for p in pos]
            except ValueError:
                continue
            if [s.node for s in snapped] != [origin, dest]:
                continue
            kind = set(landuse(nodes[origin])) | set(landuse(nodes[dest]))
            use = "mixed" if len(kind) > 1 else next(iter(kind)) if kind else "unclassified"
            rows.append(
                {
                    "origin": origin,
                    "destination": dest,
                    "zone": zone,
                    "band": ("short", "medium", "long")[band],
                    "boundary": at_boundary,
                    "landuse": use,
                    "split": "holdout" if len(rows) >= per_stratum // 2 else "development",
                    "graph_distance_m": lengths[dest],
                    "positions": pos,
                }
            )
            taken.update((origin, dest))
            break
        if sum(map(len, groups.values())) == len(BANDS) * 3 * per_stratum:
            return [row for key in sorted(groups) for row in groups[key]]
    raise ValueError("Insufficient valid benchmark pairs for all strata")


def supplemental_pairs(net, reporting, center, landuse, existing):
    """Target commercial and mixed-use cases underrepresented by the balanced sample."""
    used = {p[key] for p in existing for key in ("origin", "destination")}
    component = max(nx.strongly_connected_components(net.graph), key=len)
    candidates = {}
    for node in sorted(component - used):
        point = Point(net.graph.nodes[node]["x"], net.graph.nodes[node]["y"])
        if not reporting.covers(point):
            continue
        labels = landuse(point)
        if labels:
            candidates[node] = (point, labels)
    rng = np.random.default_rng(4762)
    groups = defaultdict(list)
    ids = sorted(candidates)
    commercial = [node for node in ids if "commercial" in candidates[node][1]]
    for origin in rng.permutation(commercial):
        origin = int(origin)
        if origin in used:
            continue
        lengths = nx.single_source_dijkstra_path_length(
            net.graph, origin, cutoff=BANDS[-1][1], weight="length"
        )
        dests = sorted(set(lengths) & candidates.keys() - used - {origin})
        for dest in rng.permutation(dests):
            dest = int(dest)
            band = next((i for i, (lo, hi) in enumerate(BANDS) if lo <= lengths[dest] < hi), None)
            if band is None:
                continue
            start, start_labels = candidates[origin]
            end, end_labels = candidates[dest]
            labels = start_labels | end_labels
            kind = "mixed" if len(labels) > 1 else "commercial"
            rows = groups[kind, band]
            if len(rows) == 2:
                continue
            positions = [net.unproject(*p.coords[0]) for p in (start, end)]
            try:
                if [net.snap(p).node for p in positions] != [origin, dest]:
                    continue
            except ValueError:
                continue
            west_a, west_b = start.x < center.x, end.x < center.x
            rows.append(
                {
                    "origin": origin,
                    "destination": dest,
                    "zone": "cross" if west_a != west_b else "west" if west_a else "east",
                    "band": ("short", "medium", "long")[band],
                    "boundary": max(start.distance(center), end.distance(center)) >= 4400,
                    "landuse": kind,
                    "split": "targeted",
                    "graph_distance_m": lengths[dest],
                    "positions": positions,
                }
            )
            used.update((origin, dest))
            break
        if sum(map(len, groups.values())) == 12:
            break
    return [row for key in sorted(groups) for row in groups[key]]


def mapped_landuse(records, crs, reporting):
    polygons, labels = [], []
    for row in records.values():
        use = row.get("tags", {}).get("landuse")
        if use in {"residential", "commercial", "retail"}:
            geom = element_geometry(row)
            if geom.geom_type in {"Polygon", "MultiPolygon"} and not geom.is_empty:
                geom = transform_shape(geom, "EPSG:4326", crs)
                if geom.intersects(reporting):
                    polygons.append(geom)
                    labels.append("residential" if use == "residential" else "commercial")
    tree = shapely.STRtree(polygons)

    def labels_near(point):
        return {labels[i] for i in tree.query(point, predicate="dwithin", distance=250)}

    return labels_near


def window_min(widths, values, window):
    ends = np.r_[0, np.cumsum(widths)]
    total = ends[-1]
    w = min(window, total)
    starts = np.unique(np.clip(np.r_[ends, ends - w], 0, total - w))
    masses = np.r_[0, np.cumsum(widths * values)]
    return float(np.min(np.interp(starts + w, ends, masses) - np.interp(starts, ends, masses)) / w)


def longest(widths, mask):
    start = result = 0.0
    for width, active in zip(widths, mask, strict=True):
        start = start + width if active else 0.0
        result = max(result, start)
    return result


def build_feature_tables(runtime, root, reporting, env, center, cached):
    net = runtime.service.areas[AREA].engine.network
    inventory = runtime.expanded_map.places
    rows = [p for p in inventory if p.properties.category in OPEN_FACING]
    ids = [p.properties.entity_id for p in rows]
    points = np.array([Point(*net.project(*p.geometry.coordinates)) for p in rows])
    east = shapely.get_x(points) >= center.x
    retain = np.array([digest(i) % 100 >= 35 for i in ids])
    trees = {
        "observed": shapely.STRtree(points),
        "drop_east35": shapely.STRtree(points[~east | retain]),
        "drop_west35": shapely.STRtree(points[east | retain]),
        "drop_both35": shapely.STRtree(points[retain]),
    }
    road = {
        use.segment_id: net.graph.edges[use.u, use.v, use.key].get("highway")
        for use in net.arcs.values()
    }
    main = shapely.STRtree([net.lines[s] for s in road if road[s] in MAIN])
    records = mapped_records(root, AREA)
    decisions, mapped, approximate = road_accessibility(
        net, runtime.service.areas[AREA], inventory, records
    )
    strict = distance_to_facilities(net, mapped)
    loose = distance_to_facilities(net, mapped + approximate)
    # Replay the latest derived coverage table only after validating its graph identity.
    receipt = read_json(cached / "coverage-500m.json")["context"]
    if receipt["graph_sha256"] != env["network_sha256"]:
        raise ValueError("Frontage table belongs to another graph")
    coverage = pd.read_parquet(cached / "context-location-review.parquet").set_index("segment_id")
    # Frozen canonical edge midpoint proxies only generate candidates. Route scoring resamples.
    front = coverage.fraction_with_mapped_establishment_35m.to_dict()
    for segment, line in net.lines.items():
        if segment not in front:
            front[segment] = float(
                mapped_frontage(trees["observed"], [line.interpolate(0.5, normalized=True)])[0]
            )
    data = pd.read_parquet(root / "data/vesu-expanded/processed/environment-segments.parquet")
    data = data.set_index("segment_id").join(coverage)
    data = data.loc[coverage.index].copy()
    data["mapped_main"] = [int(road[s] in MAIN) for s in data.index]
    data["known_road"] = [isinstance(road[s], str) and bool(road[s]) for s in data.index]
    selection = [
        "mapped_main",
        "known_road",
        "mapped_establishments_35m",
        "fraction_with_mapped_establishment_35m",
        "longest_sampled_gap_m",
        "mapped_assistance_straight_line_m",
        "viirs_avg_rad_length_weighted",
        "viirs_cf_cvg_length_weighted",
        "dw_built_mean_25m",
    ]
    data = data[selection]
    midpoints = [net.lines[s].interpolate(0.5, normalized=True) for s in data.index]
    data["main_nearness"] = main_nearness(main, midpoints)
    east_edges = shapely.get_x(midpoints) >= center.x
    stats = {
        "segment_distributions": {c: quantiles(data[c].astype(float)) for c in data},
        "segment_spearman": correlation(data.astype(float)),
        "geography": {
            name: {
                "segments": int(sum(mask)),
                "segments_with_mapped_frontage": int(sum(data.mapped_establishments_35m[mask] > 0)),
                "mapped_frontage_venues": int(sum(east if name == "east" else ~east)),
                "retained_venues_after_deterministic_35pct_thinning": int(
                    sum((east if name == "east" else ~east) & retain)
                ),
            }
            for name, mask in (("east", east_edges), ("west", ~east_edges))
        },
        "assistance_facility_decisions": dict(decisions),
        "assistance_linked_junctions_1200m": {
            "mapped": len(strict[0]) - 1,
            "with_unverified_snaps": len(loose[0]) - 1,
        },
        "frontage_hours": dict(
            Counter(
                "conflicting"
                if p.properties.hours_state == "conflicting"
                else "mapped_schedule"
                if p.properties.hours_state == "mapped_schedule"
                else "unknown"
                for p in rows
            )
        ),
        "frontage_pipeline": receipt,
    }
    return road, front, main, trees, strict, loose, records, stats


def alternatives(net, request, found, road, frontage):
    """Three additional A* probes, operating only in the offline research harness."""
    start, end = found.origin_snap, found.destination_snap
    graph = net.expanded_topology
    heuristic = projected_heuristic(net, start, end)
    baseline = found.routes[0]
    seen = {physical_sequence(route.uses) for route in found.routes}
    for road_weight, scale in ((0.5, 0.5), (0.5, 1.25), (0.2, 1.25)):

        def weight(_u, v, edge):
            distance = edge["length"]
            if not distance:
                return 0
            segment = graph.nodes[v]["use"].segment_id
            road_value = (road[segment] in MAIN) if road[segment] else 0.5
            front_value = 0.5 + 0.5 * frontage[segment]
            value = road_weight * road_value + (1 - road_weight) * front_value
            return distance * (1 + scale * (1 - value))

        path = nx.astar_path(graph, start.node, end.node, heuristic=heuristic, weight=weight)
        uses = net.traversals_for(graph, path)
        key = physical_sequence(uses)
        if key in seen or sum(u.length_m for u in uses) > baseline.length_m * 1.30 + 1e-7:
            continue
        seen.add(key)
        route = net._route(graph, path, start)
        if overlap(baseline, route, request.nearby_m) <= request.max_overlap:
            yield route


def route_profiles(net, path, request, viirs, road, main, trees, strict, loose, reporting):
    atoms = []
    for use in path.uses:
        widths, offsets, points = samples(net.geometry_for(use))
        road_tag = road[use.segment_id]
        atoms.append(
            (
                widths,
                points,
                np.full(len(widths), np.nan if not road_tag else road_tag in MAIN, dtype=float),
                assistance_distances(strict, use, offsets),
                assistance_distances(loose, use, offsets),
            )
        )
    widths, points, road_values, help_d, loose_d = map(np.concatenate, zip(*atoms, strict=True))
    known_road = np.isfinite(road_values)
    strict_help, loose_help = decay(help_d), decay(loose_d)
    near = main_nearness(main, points)
    native = viirs.measure(path.geometry)["cells"]
    valid_cells = [r for r in native if r["avg_rad"] is not None and (r["cf_cvg"] or 0) >= 3]
    length = path.length_m
    fraction = lambda values: float(np.dot(widths, values) / length)  # noqa: E731
    radiance_support = min(1.0, sum(row["length_m"] for row in valid_cells) / length)
    radiance_lower = (
        sum(
            row["length_m"] * float(np.clip((row["avg_rad"] - 8) / 36, 0, 1)) for row in valid_cells
        )
        / length
    )
    raw_rad = (
        sum(row["length_m"] * row["avg_rad"] for row in valid_cells)
        / sum(row["length_m"] for row in valid_cells)
        if valid_cells
        else None
    )
    profiles = {}
    for state, tree in trees.items():
        frontage = mapped_frontage(tree, points)
        front_fraction = fraction(frontage)
        score_low = (np.nan_to_num(road_values) + frontage) / 2
        score_high = (np.nan_to_num(road_values, nan=1.0) + 1) / 2
        support = (known_road.astype(float) + frontage) / 2
        profiles[state] = {
            "low": [
                front_fraction,
                fraction(np.nan_to_num(road_values)),
                fraction(strict_help),
                radiance_lower,
            ],
            "high": [
                1.0,
                fraction(np.nan_to_num(road_values, nan=1.0)),
                1.0,
                min(1.0, radiance_lower + 1 - radiance_support),
            ],
            "support": [
                front_fraction,
                fraction(known_road),
                fraction(help_d <= 800),
                radiance_support,
            ],
            "windows": {
                window: [
                    window_min(widths, score_low, window),
                    window_min(widths, score_high, window),
                ]
                for window in WINDOWS
            },
            "longest_supported_weak_m": longest(widths, (support >= 0.8) & (score_high < 0.60)),
            "longest_unsupported_m": longest(widths, support < 0.8),
            "mapped_gap_m": longest(widths, ~frontage),
        }
    road_share, turns = road_context(net, path, request.main_classes, request.turn_degrees)
    density = len(trees["observed"].query(path.geometry, predicate="dwithin", distance=35))
    return {
        "length_m": length,
        "outside_reporting_share": fraction(~shapely.covers(reporting, points)),
        "main_road_share": road_share,
        "turns": turns,
        "radiance": raw_rad,
        "radiance_native_cells": len(valid_cells),
        "main_nearness": fraction(near),
        "density_per_km": density * 1000 / length,
        "assistance_street_support_approximate": fraction(loose_d <= 800),
        "assistance_approximate_score": fraction(loose_help),
        "approximate_decay": {scale: fraction(decay(loose_d, scale)) for scale in (200, 600)},
        "strict_distance_m": float(np.min(help_d)) if np.isfinite(help_d).any() else None,
        "approximate_distance_m": float(np.min(loose_d)) if np.isfinite(loose_d).any() else None,
        "profiles": profiles,
    }


def score(row, weights, *, state="observed", cap=1.0, approximate=False):
    profile = row["profiles"][state]
    low = np.array(profile["low"])
    high = np.array(profile["high"])
    # Hypothetical map completeness probes apply only to unsupported frontage.
    high[0] = low[0] + (1.0 - low[0]) * cap
    if approximate:
        low[2] = (
            row["assistance_approximate_score"]
            if approximate == 400
            else row["approximate_decay"][approximate]
        )
    weights = np.array(weights) / sum(weights)
    return {
        "low": float(low @ weights),
        "high": float(high @ weights),
        "mid": float((high + low) @ weights / 2.0),
        "support": float(np.array(profile["support"]) @ weights),
    }


def ratings(rows, model, **options):
    if model == "original_context_only":
        # The original 5% turns term is intentionally omitted. Keep navigation independent.
        result = []
        for row in rows:
            base = score(row, (0.1, 0.25, 0.2, 0.15), **options)
            narrowed = 0.2 * min(1.0, row["density_per_km"] / 20.0) + 0.05 * row["main_nearness"]
            result.append(
                {
                    k: ((0.7 * v + narrowed) / 0.95 if k != "support" else 0.7 * v / 0.95)
                    for k, v in base.items()
                }
            )
        return result
    return [score(row, WEIGHTS[model], **options) for row in rows]


def select(rows, scores, *, state="observed", window=100):
    base = scores[0]
    feasible = [
        i
        for i in range(1, len(rows))
        if scores[i]["low"] >= base["high"] + 0.03
        and min(base["support"], scores[i]["support"]) >= 0.55
        and rows[i]["profiles"][state]["windows"][window][0]
        >= rows[0]["profiles"][state]["windows"][window][0] - 0.05
    ]
    order = sorted(range(len(rows)), key=lambda i: (-scores[i]["mid"], rows[i]["length_m"], i))
    nominal = order[0] if scores[order[0]]["mid"] > base["mid"] + 0.03 else 0
    return nominal, next((i for i in order if i in feasible), 0)


def evaluate(rows, detour, current_only=False):
    available = [
        i
        for i, row in enumerate(rows)
        if row["length_m"] <= rows[0]["length_m"] * (1 + detour / 100) + 1e-7
        and (not current_only or row["pool"] == "existing")
    ]
    subset = [rows[i] for i in available]
    result = {}
    for label, field, sign in (("main_road", "main_road_share", -1), ("turns", "turns", 1)):
        feasible = [
            i for i in available if rows[i]["pool"] == "existing" and rows[i][field] is not None
        ]
        result[label] = {
            "nominal": min(feasible, key=lambda i: (sign * rows[i][field], rows[i]["length_m"], i))
            if feasible
            else 0
        }
    settings = {
        **{model: (model, {}) for model in WEIGHTS},
        "original_six": ("original_context_only", {}),
        "four_partial_25": ("four", {"cap": 0.25}),
        "two_partial_25": ("two", {"cap": 0.25}),
        "four_point_approx": ("four", {"approximate": 400}),
        "four_point_approx_200": ("four", {"approximate": 200}),
        "four_point_approx_600": ("four", {"approximate": 600}),
        **{
            state: ("four", {"state": state})
            for state in rows[0]["profiles"]
            if state != "observed"
        },
    }
    for label, (modell, opts) in settings.items():
        scores = ratings(subset, modell, **opts)
        state = opts.get("state", "observed")
        nominal, supported = select(subset, scores, state=state)
        result[label] = {
            "nominal": available[nominal],
            "supported": available[supported],
            "baseline": scores[0],
            "chosen": scores[nominal],
            "bounds_improvement": scores[nominal]["low"] - scores[0]["high"],
            "rank": [
                available[i]
                for i in sorted(
                    range(len(subset)), key=lambda i: (-scores[i]["mid"], subset[i]["length_m"], i)
                )
            ],
        }
    return result


def run(root, per_stratum, coverage_dir):
    begin = perf_counter()
    runtime = load_runtime(Settings(root=root, include_expanded=True))
    area = runtime.service.areas[AREA]
    if area.engine.evidence.by_segment:
        raise ValueError(
            "Offline unsplit contextual probes require the empty expanded evidence index"
        )
    net = area.engine.network
    core = root / "data/vesu-expanded"
    cfg = read_json(core / "manifest.json")["configuration"]
    env = read_json(core / "environment-manifest.json")
    current_graph = sha256_file(core / "processed/edges.parquet")
    if env["network_sha256"] != current_graph:
        raise ValueError("Environmental data and graph snapshot do not match")
    reporting, extraction, _ = extent(cfg)
    center = Point(*net.project(*cfg["center_lon_lat"]))
    viirs = NativeCells(
        validate_grid(
            core / "earth-engine" / env["inputs"]["viirs"]["file"],
            "viirs",
            env["receipt"],
            extraction,
            cfg["metric_crs"],
        ),
        cfg["metric_crs"],
    )
    road, front, main, trees, strict, loose, records, stats = build_feature_tables(
        runtime, root, reporting, env, center, coverage_dir
    )
    landuse = mapped_landuse(records, cfg["metric_crs"], reporting)
    pairs = choose_pairs(net, reporting, center, landuse, per_stratum)
    pairs.extend(supplemental_pairs(net, reporting, center, landuse, pairs))
    preparation_s = perf_counter() - begin
    for j, item in enumerate(pairs, 1):
        start = perf_counter()
        request = Request(
            *item["positions"],
            datetime(2026, 11, 30, 23, tzinfo=LOCAL),
            search_strategy="penalty",
            candidate_limit=24,
        )
        found = search(net, request, area.engine.evidence)
        if not found.routes or abs(found.routes[0].length_m - item["graph_distance_m"]) > 1e-5:
            raise ValueError("Exact benchmark baseline does not match junction distance")
        existing_time = perf_counter() - start
        start = perf_counter()
        extras = list(alternatives(net, request, found, road, front))
        extra_time = perf_counter() - start
        start = perf_counter()
        rows = []
        for i, route in enumerate((*found.routes, *extras)):
            row = route_profiles(
                net, route, request, viirs, road, main, trees, strict, loose, reporting
            )
            rows.append(
                {
                    **row,
                    "pool": "existing" if i < len(found.routes) else "context_probe",
                    "overlap": overlap(found.routes[0], route, request.nearby_m),
                }
            )
        profile_time = perf_counter() - start
        results = {d: evaluate(rows, d) for d in DETOURS}
        item.update(
            {
                "routes": rows,
                "results": results,
                "existing_only_four": {
                    d: evaluate(rows, d, current_only=True)["four"]["nominal"] for d in DETOURS
                },
                "existing_ms": existing_time * 1000,
                "probe_ms": extra_time * 1000,
                "profile_ms": profile_time * 1000,
                "attempts": found.examined,
                "new_routes": len(extras),
            }
        )
        if j % 9 == 0:
            print(f"Evaluated {j}/{len(pairs)} public graph pairs", flush=True)
    return {
        "input_sha256": {
            "graph": current_graph,
            "review_features": sha256_file(coverage_dir / "context-location-review.parquet"),
            "environment_features": sha256_file(core / "processed/environment-segments.parquet"),
            "viirs": sha256_file(core / "earth-engine" / env["inputs"]["viirs"]["file"]),
            "benchmark_pairs": sha256(
                json.dumps([(p["origin"], p["destination"]) for p in pairs]).encode()
            ).hexdigest(),
        },
        "weights": WEIGHTS,
        "preparation_s": preparation_s,
        "data": stats,
        "pairs": pairs,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=Path("."), type=Path)
    parser.add_argument("--out", default=Path("outputs/stage-d-final/experiment.json"), type=Path)
    parser.add_argument("--per-stratum", default=6, choices=(4, 6, 8), type=int)
    parser.add_argument("--coverage-dir", default=Path("outputs/final-acquisition"), type=Path)
    args = parser.parse_args()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    write_json(args.out, run(args.root, args.per_stratum, args.root / args.coverage_dir))


if __name__ == "__main__":
    main()
