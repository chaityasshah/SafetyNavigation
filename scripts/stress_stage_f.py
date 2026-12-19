"""Isolated stress cases on public mapped geometry without changing the frozen model."""

import cProfile
from collections import Counter
from dataclasses import replace

import networkx as nx
import shapely
from evaluate_stage_f import (
    FIXTURE,
    OUT,
    load,
    read,
    reference_route,
    request_for,
    sources,
    timed,
    write,
)
from shapely.geometry import Point

from safetynavigation.api.routes import POLICY, area_place_access
from safetynavigation.comparison import ComparisonEngine
from safetynavigation.route_service import AreaRouter, LocationError


def split_oracle(network, start, end):
    """Use ordinary graph vertices plus the two independent fractional snap positions."""
    graph = nx.DiGraph()
    for u, v, key, edge in network.graph.edges(keys=True, data=True):
        arc = network.arcs[u, v, key]
        midpoints = [
            (snap.offset_m, snap.node) for snap in (start, end) if snap.segment_id == arc.segment_id
        ]
        ordered = sorted(
            [(arc.start_m, u), (arc.end_m, v), *midpoints], reverse=arc.start_m > arc.end_m
        )
        for (first, a), (last, b) in zip(ordered, ordered[1:]):
            cost = abs(last - first)
            if cost < graph.get_edge_data(a, b, {}).get("weight", float("inf")):
                graph.add_edge(a, b, weight=cost)
    return nx.shortest_path_length(graph, start.node, end.node, weight="weight")


def main():
    runtime, router, network = load()
    sample = read(FIXTURE)["pairs"]
    _, venues = sources(runtime, network)
    tree = shapely.STRtree(venues)
    footprint = router.engine.context.footprint
    pair = next(p for p in sample if p["id"] == "F001")
    baseline_request = request_for(runtime, pair["positions"], 30)
    base, search, _, _ = timed(runtime, router, baseline_request)
    endpoints = search.routes[0].uses[0], search.routes[0].uses[-1]
    altered = []
    for offset in (0, 5, -5):
        points = []
        for edge, fraction in zip(endpoints, (0.33, 0.69), strict=True):
            line = network.lines[edge.segment_id]
            point = line.interpolate(line.length * fraction)
            points.append(network.unproject(point.x + offset, point.y))
        req = request_for(runtime, points, 30)
        result, found, elapsed, search_ms = timed(runtime, router, req)
        assert isinstance(found.origin_snap.node, str) and isinstance(
            found.destination_snap.node, str
        )
        exact = split_oracle(network, found.origin_snap, found.destination_snap)
        assert abs(exact - result.routes[0].distance_m) <= 1e-5
        reference = reference_route(found.routes[0], network, footprint, tree)
        assert abs(reference[3][35][0] - result.routes[0].mapped_context.establishment_share) < 1e-6
        assert result.illumination_winner is None
        altered.append(
            {
                "shift_easting_m": offset,
                "distance_m": exact,
                "total_ms": elapsed,
                "search_ms": search_ms,
                "origin_snap_m": found.origin_snap.distance_m,
                "destination_snap_m": found.destination_snap.distance_m,
                "status": result.context_status,
                "labels": result.option_labels,
            }
        )
        if offset == 0:
            profile = cProfile.Profile()
            profile.runcall(router.compare, req, POLICY)
            profile.dump_stats(str(OUT / "partial.prof"))
    missing = AreaRouter(ComparisonEngine(network, router.engine.evidence), router.boundary)
    without = missing.compare(baseline_request, POLICY)
    assert without.context_status == "unavailable" and without.routes[0].mapped_context is None
    assert without.routes[0].distance_m == base.routes[0].distance_m
    assert without.illumination_winner is None
    start = pair["nodes"][0]
    reachable = nx.descendants(network.graph, start) | {start}
    disconnected = None
    for node, data in sorted(network.graph.nodes(data=True)):
        if node in reachable:
            continue
        point = network.unproject(data["x"], data["y"])
        if not router.boundary.covers(Point(point)):
            continue
        result, found, *_ = timed(runtime, router, replace(baseline_request, destination=point))
        if found.stop == "disconnected":
            assert not result.routes and result.illumination_winner is None
            disconnected = {"node": node, "stop": found.stop, "state": result.state}
            break
    assert disconnected is not None
    eligible = [
        (footprint.boundary.distance(Point(d["x"], d["y"])), n, d)
        for n, d in network.graph.nodes(data=True)
        if n in reachable and footprint.covers(Point(d["x"], d["y"]))
    ]
    for margin, node, data in sorted(eligible, key=lambda item: (item[0], item[1])):
        point = network.unproject(data["x"], data["y"])
        result, found, *_ = timed(runtime, router, replace(baseline_request, destination=point))
        if result.routes:
            assert result.illumination_winner is None
            near = {
                "margin_m": margin,
                "node": node,
                "distance_m": result.routes[0].distance_m,
                "status": result.context_status,
                "footprint_share": result.routes[0].mapped_context.footprint_share,
            }
            break
    else:
        raise ValueError("No usable boundary probe")

    outside = replace(
        baseline_request,
        destination=network.unproject(footprint.bounds[2] + 100, footprint.centroid.y),
    )
    try:
        router.compare(outside, POLICY)
    except LocationError as error:
        assert error.code == "destination_outside_supported_area"
    else:
        raise ValueError("Accepted an outside endpoint")
    unresolved = None
    for place in sorted(runtime.expanded_map.places, key=lambda p: p.properties.entity_id):
        if not place.properties.name or place.properties.category not in {
            "residential",
            "apartment",
        }:
            continue
        access = area_place_access("vesu-expanded", runtime, place.properties.entity_id)
        if access.preferred is None and not access.options:
            unresolved = {
                "entity": place.properties.entity_id,
                "name": place.properties.name,
                "fallback_issue": access.fallback_issue,
            }
            break
    assert unresolved is not None
    inventory = {}
    for name, west in (("west", True), ("east", False)):
        places = [
            p
            for p in runtime.expanded_map.places
            if p.properties.name and (p.geometry.coordinates[0] < 72.7697) == west
        ]
        inventory[name] = {
            "named": len(places),
            "housing": sum(
                p.properties.category in {"residential", "named_property"} for p in places
            ),
            "venue": sum(
                p.properties.category in {"shop", "supermarket", "convenience", "food_drink"}
                for p in places
            ),
            "hours": dict(Counter(p.properties.hours_state for p in places)),
        }
    # Requests differ only in scenario. The map snapshot has no time-varying inputs here.
    evening = router.compare(
        replace(baseline_request, departure=baseline_request.departure.replace(hour=20)), POLICY
    )
    assert evening.option_labels == base.option_labels and evening.illumination_winner is None
    write(
        OUT / "robustness.json",
        {
            "partial": altered,
            "disconnected": disconnected,
            "near_boundary": near,
            "outside": "destination_outside_supported_area",
            "missing_context": without.context_status,
            "unresolved": unresolved,
            "same_context_in_evening": True,
            "inventory": inventory,
        },
    )


if __name__ == "__main__":
    main()
