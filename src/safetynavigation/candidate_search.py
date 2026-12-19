"""Bounded alternatives on a fixed eligible graph for the requested walking interval."""

from dataclasses import dataclass, replace
from datetime import timedelta
from itertools import islice
from math import hypot

import networkx as nx
import shapely

from safetynavigation.assertions import LOCAL, scenario
from safetynavigation.indexed_search import IndexedSearch, IndexedTopology
from safetynavigation.mapped_context import PROBES
from safetynavigation.routing import (
    EPSILON,
    Route,
    RouteError,
    Snap,
    nearby_overlap,
    physical_overlap,
)


@dataclass(frozen=True)
class Search:
    routes: tuple[Route, ...]
    examined: int
    stop: str
    access_reasons: tuple[str, ...]
    similar: int = 0
    duplicates: int = 0
    snap_detail: str | None = None
    origin_snap: Snap | None = None
    destination_snap: Snap | None = None


def overlap(a, b, tolerance):
    return max(physical_overlap(a, b), nearby_overlap(a, b, tolerance))


def mode_overlap(mode, begin, end):
    if mode == "any":
        return True, True
    local = begin.astimezone(LOCAL)
    boundaries = [begin, end]
    day = local.replace(hour=0, minute=0, second=0, microsecond=0)
    while day <= end:
        for h in (2, 18, 22):
            t = day + timedelta(hours=h)
            if begin < t < end:
                boundaries.append(t)
        day += timedelta(days=1)
    # End is exclusive except for an instantaneous request.
    matches = [scenario(t) == mode for t in boundaries if t < end] or [scenario(begin) == mode]
    return any(matches), all(matches)


def access_effect(rows, use, begin, end):
    states = set()
    lo, hi = sorted((use.start_m, use.end_m))
    for row in rows:
        if row.direction not in (0, 1 if use.end_m > use.start_m else -1):
            continue
        if min(hi, row.end_m) <= max(lo, row.start_m) or row.retrieved_at > begin:
            continue
        if row.observed_at and row.observed_at > begin:
            continue
        if (row.valid_until and row.valid_until <= begin) or (
            row.valid_from and row.valid_from > end
        ):
            continue
        left = max(begin, row.valid_from or begin)
        right = min(end, row.valid_until or end)
        applies, entire_mode = mode_overlap(row.mode, left, right)
        if not applies:
            continue
        if (
            not row.verified
            or row.kind not in {"direct_field", "mapped_assertion"}
            or row.side not in {"both", "centerline"}
            or not row.valid_until
        ):
            states.add("unresolved_access")
        elif row.value == "blocked":
            states.add(
                "confirmed_closure"
                if left == begin and right == end and entire_mode
                else "conservative_time_exclusion"
            )
        elif row.value == "passable":
            states.add("observed_passable")
        else:
            states.add("unresolved_access")
    if "observed_passable" in states and states & {
        "confirmed_closure",
        "conservative_time_exclusion",
    }:
        states.discard("confirmed_closure")
        states.add("conservative_conflict_exclusion")
    states.discard("observed_passable")
    return states


def physical_sequence(uses):
    """Canonical directed intervals, merging artificial splits of one traversal."""
    parts = []
    for use in uses:
        part = (use.segment_id, use.start_m, use.end_m)
        if parts and parts[-1][0] == part[0] and parts[-1][2] == part[1]:
            segment, start, middle = parts[-1]
            if (middle - start) * (part[2] - middle) > 0:
                parts[-1] = (segment, start, part[2])
                continue
        parts.append(part)
    return tuple(parts)


def projected_heuristic(network, start, end):
    """Euclidean lower bound on distance and every non-negative penalized edge cost."""
    estimates = {}
    end_x, end_y = end.point.coords[0]

    def estimate(node, _target):
        # Each traversal token is reached after paying its length and sits at the next junction.
        destination = node[-1] if isinstance(node, tuple) else node
        if destination not in estimates:
            if destination == start.node:
                x, y = start.point.coords[0]
            elif destination == end.node:
                x, y = end.point.coords[0]
            else:
                point = network.graph.nodes[destination]
                x, y = point["x"], point["y"]
            estimates[destination] = hypot(x - end_x, y - end_y)
        return estimates[destination]

    return estimate


def diverse_routes(
    network, graph, start, end, first, baseline, request, reasons, *, heuristic=None, context=None
):
    routes = [baseline]
    seen = {physical_sequence(baseline.uses)}
    examined, similar, duplicates = 1, 0, 0
    max_distance = baseline.length_m * (1 + request.detour_limit) + EPSILON
    baseline_buffer = baseline.geometry.buffer(request.nearby_m)

    def consider(path, uses):
        nonlocal similar, duplicates
        key = physical_sequence(uses)
        if key in seen:
            duplicates += 1
            return
        seen.add(key)
        if sum(use.length_m for use in uses) > max_distance:
            return
        route = network._route(graph, path, start)
        shared_limit = min(baseline.length_m, route.length_m) * request.max_overlap
        if physical_overlap(baseline, route) > request.max_overlap or (
            route.geometry.intersection(baseline_buffer).length > shared_limit
            and baseline.geometry.intersection(route.geometry.buffer(request.nearby_m)).length
            > shared_limit
        ):
            similar += 1
            return
        routes.append(route)

    # Give distance discovery an initial share of the same budget.
    if request.search_strategy == "hybrid":
        paths = nx.shortest_simple_paths(graph, start.node, end.node, weight="length")
        distance_budget = min(request.candidate_limit, max(2, request.candidate_limit // 3))
        for path in islice(paths, distance_budget):
            if examined >= distance_budget:
                break
            if path == first:
                continue
            examined += 1
            uses = network.traversals_for(graph, path)
            if sum(use.length_m for use in uses) > max_distance:
                break
            consider(path, uses)
        else:
            if examined < distance_budget:
                return Search(
                    tuple(routes),
                    examined,
                    "paths_exhausted",
                    tuple(sorted(reasons)),
                    similar,
                    duplicates,
                )

    indexed = None
    if heuristic:
        topology = (
            network.indexed_topology
            if graph is network.expanded_topology
            else IndexedTopology(graph)
        )
        indexed = IndexedSearch(topology, start.node, end.node, heuristic)

    # Penalise the baseline corridor first, then alternate across accepted corridors.
    # All geometry and costs below are request-local.
    corridor_penalties = {}
    corridor_paths = {}

    def corridor(route):
        tube = baseline_buffer if route is baseline else route.geometry.buffer(request.nearby_m)
        segments = [
            network.segment_ids[i] for i in network.index.query(tube, predicate="intersects")
        ]
        lines = [network.lines[segment] for segment in segments]
        shared = shapely.length(shapely.intersection(lines, tube))
        return {
            segment: float(length) / line.length
            for segment, length, line in zip(segments, shared, lines, strict=True)
        }

    factors = (0.18, 0.35, 0.65, 1.1, 1.8, 3.0)
    baseline_penalties = corridor(baseline)
    corridor_penalties[0] = baseline_penalties

    for attempt in range(request.candidate_limit - examined):
        step, scale_index = divmod(attempt, len(factors))
        # The seed can repeat if discovery stalls. Reuse its result, but account
        # for the attempt exactly as before so the fixed search budget is unchanged.
        seed_index = step % len(routes)
        scale = factors[scale_index]
        key = (seed_index, scale_index)
        if key not in corridor_paths:
            if seed_index not in corridor_penalties:
                seed_penalties = corridor(routes[seed_index])
                corridor_penalties[seed_index] = {
                    segment: seed_penalties.get(segment, 0)
                    + 0.5 * baseline_penalties.get(segment, 0)
                    for segment in seed_penalties.keys() | baseline_penalties.keys()
                }
            penalties = corridor_penalties[seed_index]

            def weight(_u, v, edge):
                distance = edge["length"]
                if not distance:
                    return distance
                segment = graph.nodes[v]["use"].segment_id
                return distance * (1 + penalties.get(segment, 0) * scale)

            if indexed:

                def multiplier(neighbor):
                    segment = indexed.topology.uses[neighbor].segment_id
                    return 1 + penalties.get(segment, 0) * scale

                path = indexed.path(multiplier)
            else:
                _, path = nx.bidirectional_dijkstra(graph, start.node, end.node, weight=weight)
            corridor_paths[key] = path, network.traversals_for(graph, path)
        examined += 1
        consider(*corridor_paths[key])
    if context is not None:

        def context_weight(_u, v, edge):
            distance = edge["length"]
            if not distance:
                return 0
            penalty = context.discovery_penalty(graph.nodes[v]["use"], request.main_classes, alpha)
            return distance * (1 + scale * penalty)

        for alpha, scale in PROBES:
            if indexed:

                def multiplier(neighbor):
                    use = indexed.topology.uses[neighbor]
                    penalty = context.discovery_penalty(use, request.main_classes, alpha)
                    return 1 + scale * penalty

                path = indexed.path(multiplier)
            else:
                _, path = nx.bidirectional_dijkstra(
                    graph, start.node, end.node, weight=context_weight
                )
            examined += 1
            consider(path, network.traversals_for(graph, path))
    return Search(
        tuple(routes), examined, "candidate_limit", tuple(sorted(reasons)), similar, duplicates
    )


def search(network, request, index, *, context=None):
    try:
        start = network.snap(request.origin, request.max_snap_m)
    except RouteError as exc:
        return Search((), 0, "snap_failed", ("origin_snap_failed",), snap_detail=str(exc))
    try:
        end = network.snap(request.destination, request.max_snap_m)
    except RouteError as exc:
        return Search(
            (),
            0,
            "snap_failed",
            ("destination_snap_failed",),
            snap_detail=str(exc),
            origin_snap=start,
        )
    restrictions = {
        k: [r for r in rows if r.indicator == "access"]
        for k, rows in index.by_segment.items()
        if any(r.indicator == "access" for r in rows)
    }
    offsets = {
        key: {x for row in rows for x in (row.start_m, row.end_m)}
        for key, rows in restrictions.items()
    }
    graph = (
        network.expanded_topology
        if request.search_strategy != "distance"
        and not offsets
        and isinstance(start.node, int)
        and isinstance(end.node, int)
        else network._expanded_graph((start, end), restriction_offsets=offsets)
    )
    affected = (
        [
            (n, d["use"])
            for n, d in graph.nodes(data=True)
            if "use" in d and d["use"].segment_id in restrictions
        ]
        if restrictions
        else []
    )
    reasons = set()
    while True:
        try:
            first = nx.dijkstra_path(graph, start.node, end.node, weight="length")
        except nx.NetworkXNoPath:
            return Search(
                (),
                0,
                "disconnected",
                tuple(sorted(reasons)),
                origin_snap=start,
                destination_snap=end,
            )
        baseline = network._route(graph, first, start)
        if not baseline.uses:
            return Search(
                (baseline,), 1, "zero_length", (), origin_snap=start, destination_snap=end
            )
        latest = request.departure + timedelta(
            seconds=baseline.length_m * (1 + request.detour_limit) / request.speed_mps
        )
        blocked = []
        for token, use in affected:
            if token not in graph:
                continue
            states = access_effect(restrictions[use.segment_id], use, request.departure, latest)
            reasons.update(states)
            if states & {
                "confirmed_closure",
                "conservative_time_exclusion",
                "conservative_conflict_exclusion",
            }:
                blocked.append(token)
        if not blocked:
            break
        graph.remove_nodes_from(blocked)
    if request.search_strategy != "distance":
        heuristic = (
            projected_heuristic(network, start, end)
            if not offsets and network.graph.graph.get("projected_candidate_heuristic")
            else None
        )
        found = diverse_routes(
            network,
            graph,
            start,
            end,
            first,
            baseline,
            request,
            reasons,
            heuristic=heuristic,
            context=context,
        )
        return replace(found, origin_snap=start, destination_snap=end)
    routes = [baseline]
    similar = 0
    paths = nx.shortest_simple_paths(graph, start.node, end.node, weight="length")
    stop = "paths_exhausted"
    examined = 0
    for path in islice(paths, request.candidate_limit):
        examined += 1
        route = network._route(graph, path, start)
        if route.length_m > baseline.length_m * (1 + request.detour_limit) + EPSILON:
            stop = "detour_limit"
            break
        if path != first:
            if overlap(baseline, route, request.nearby_m) <= request.max_overlap:
                routes.append(route)
            else:
                similar += 1
    else:
        if examined == request.candidate_limit:
            stop = "candidate_limit"
    return Search(
        tuple(routes),
        examined,
        stop,
        tuple(sorted(reasons)),
        similar,
        origin_snap=start,
        destination_snap=end,
    )
