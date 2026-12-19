"""Synthetic projected walking graphs for offline routing tests."""

import networkx as nx
import pytest
from shapely.geometry import LineString

from safetynavigation.routing import RouteError, WalkingNetwork, nearby_overlap, physical_overlap

X, Y = 500_000, 1_000_000


def fixture_network(points, edges):
    graph = nx.MultiDiGraph(crs="EPSG:32643")
    projected = {node: (X + x, Y + y) for node, (x, y) in points.items()}
    for node, (x, y) in projected.items():
        graph.add_node(node, x=x, y=y, osm_id=node)
    for index, (u, v, bidirectional) in enumerate(edges):
        line = LineString([projected[u], projected[v]])
        segment = f"fixture:{index}"
        attrs = {"length": line.length, "way_id": index, "from_osm": u, "segment_id": segment}
        graph.add_edge(u, v, key=segment, geometry=line, **attrs)
        if bidirectional:
            graph.add_edge(v, u, key=segment, geometry=line.reverse(), **attrs)
    return WalkingNetwork(graph)


def coords(network, x, y):
    return network.unproject(X + x, Y + y)


def test_route_snaps_to_partial_edge_and_retains_edge_key():
    net = fixture_network({1: (0, 0), 2: (200, 0)}, [(1, 2, True)])
    result = net.compare(coords(net, 20, 4), coords(net, 150, 6))
    route = result.routes[0]
    assert route.length_m == pytest.approx(130, abs=0.001)
    assert result.origin.distance_m == pytest.approx(4, abs=0.001)
    assert route.uses[0].key == "fixture:0"
    assert route.uses[0].start_m == pytest.approx(20, abs=0.001)
    assert net.geojson(result, 3)["features"][0]["properties"]["duration_min"] == 2.6


def test_competing_directed_paths_are_distinct_and_obey_detour_cap():
    net = fixture_network(
        {1: (0, 0), 2: (100, 0), 3: (200, 0), 4: (100, 55)},
        [(1, 2, True), (2, 3, True), (1, 4, True), (4, 3, True)],
    )
    a, b = coords(net, 0, 0), coords(net, 200, 0)
    result = net.compare(a, b, detour_limit=0.20)
    assert len(result.routes) == 2
    first, second = result.routes
    assert first.length_m == pytest.approx(200)
    assert 200 < second.length_m < 240
    assert physical_overlap(first, second) == 0
    assert nearby_overlap(first, second) < 0.70
    assert len(net.compare(a, b, detour_limit=0.10).routes) == 1
    assert net.compare(a, b, candidate_limit=1).candidates_examined == 1


def test_close_parallel_walk_is_filtered_even_with_different_osm_segments():
    net = fixture_network(
        {1: (0, 0), 2: (100, 0), 3: (200, 0), 4: (100, 4)},
        [(1, 2, True), (2, 3, True), (1, 4, True), (4, 3, True)],
    )
    a, b = coords(net, 0, 0), coords(net, 200, 0)
    assert len(net.compare(a, b).routes) == 1


def test_oneway_disconnect_far_snap_and_invalid_coord():
    net = fixture_network(
        {1: (0, 0), 2: (200, 0), 3: (400, 0), 4: (500, 0)}, [(1, 2, False), (3, 4, True)]
    )
    with pytest.raises(RouteError, match="disconnected"):
        net.compare(coords(net, 160, 0), coords(net, 20, 0))
    with pytest.raises(RouteError, match="disconnected"):
        net.compare(coords(net, 20, 0), coords(net, 410, 0))
    with pytest.raises(RouteError, match="snap limit"):
        net.snap(coords(net, 10, 100), 20)
    with pytest.raises(RouteError, match="valid WGS84"):
        net.snap((75, float("nan")))


def test_overlap_uses_partial_offsets_in_either_direction():
    net = fixture_network({1: (0, 0), 2: (200, 0)}, [(1, 2, True)])
    first = net.compare(coords(net, 0, 0), coords(net, 100, 0)).routes[0]
    second = net.compare(coords(net, 150, 0), coords(net, 50, 0)).routes[0]
    assert physical_overlap(first, second) == pytest.approx(0.5)


def test_identical_snaps_return_zero_length():
    net = fixture_network({1: (0, 0), 2: (200, 0)}, [(1, 2, True)])
    point = coords(net, 20, 0)
    result = net.compare(point, point)
    assert result.routes[0].length_m == 0
    assert len(result.routes) == 1


def test_expand_reuses_unsplit_arcs_and_preserves_split_access_offsets():
    net = fixture_network({1: (0, 0), 2: (100, 0), 3: (200, 0)}, [(1, 2, True), (2, 3, True)])
    snap = net.snap(coords(net, 20, 0))
    graph = net._expanded_graph((snap,), restriction_offsets={"fixture:0": {40}})
    used = [attrs["use"] for _, attrs in graph.nodes(data=True) if "use" in attrs]
    second = [arc for arc in used if arc.segment_id == "fixture:1"]
    assert all(arc is net.arcs[arc.u, arc.v, arc.key] for arc in second)
    assert [(arc.start_m, arc.end_m) for arc in used if arc.segment_id == "fixture:0"] == [
        pytest.approx((0, 20)),
        pytest.approx((20, 40)),
        pytest.approx((40, 100)),
        pytest.approx((100, 40)),
        pytest.approx((40, 20)),
        pytest.approx((20, 0)),
    ]
