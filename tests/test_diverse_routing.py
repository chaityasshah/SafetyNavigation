"""Synthetic routing correctness, budget and in-process application contracts."""

from dataclasses import replace
from itertools import pairwise

import geopandas as gpd
import networkx as nx
import pytest
from shapely.geometry import box
from test_illumination import NOW, VERSION, assertion, diamond
from test_routing import coords, fixture_network

from safetynavigation.assertions import EvidenceIndex
from safetynavigation.candidate_search import physical_sequence, search
from safetynavigation.comparison import ComparisonEngine, Request
from safetynavigation.route_context import PlaceIndex
from safetynavigation.route_service import AreaRouter, LocationError, RoutingService
from safetynavigation.routing import nearby_overlap, physical_overlap


def crowded_fixture():
    network = fixture_network(
        {1: (0, 0), 2: (200, 0), 3: (100, 2), 4: (100, -3), 5: (100, 4), 6: (100, 55)},
        [
            (1, 2, True),
            (1, 3, True),
            (3, 2, True),
            (1, 4, True),
            (4, 2, True),
            (1, 5, True),
            (5, 2, True),
            (1, 6, True),
            (6, 2, True),
        ],
    )
    network.graph.graph["snapshot_sha256"] = VERSION
    return network, Request(coords(network, 0, 0), coords(network, 200, 0), NOW)


@pytest.mark.parametrize("strategy", ["penalty", "hybrid"])
def test_diversity_recovers_exhaustive_alternative_in_a_crowded_fixture(strategy):
    network, req = crowded_fixture()
    index = EvidenceIndex(VERSION)
    oracle = []
    for path in nx.all_simple_paths(network.graph, 1, 2):
        graph = network.expanded_topology
        expanded = [path[0]]
        for u, v in pairwise(path):
            key = next(iter(network.graph[u][v]))
            expanded.extend(((u, v, key, u, v), v))
        oracle.append(network._route(graph, expanded, network.snap(req.origin)))
    baseline = min(oracle, key=lambda r: r.length_m)
    eligible = [
        r
        for r in oracle
        if r.length_m <= 1.30 * baseline.length_m
        and max(nearby_overlap(r, baseline), physical_overlap(r, baseline)) <= 0.70
    ]
    assert len(eligible) == 1
    short = replace(req, candidate_limit=4)
    old = search(network, short, index)
    improved = search(network, replace(short, search_strategy=strategy), index)
    assert len(old.routes) == 1
    assert improved.routes == (baseline, eligible[0])
    assert improved.examined <= 4 and improved.stop == "candidate_limit"
    strict = search(network, replace(short, search_strategy=strategy, detour_limit=0.10), index)
    assert strict.routes == (baseline,)


def test_physical_dedup_and_strict_caps():
    network, req = crowded_fixture()
    route = search(network, req, EvidenceIndex(VERSION)).routes[0]
    use = route.uses[0]
    assert physical_sequence((use,)) == physical_sequence(
        (
            replace(use, end_m=80),
            replace(use, start_m=80),
        )
    )
    assert physical_sequence((use,)) != physical_sequence(
        (replace(use, start_m=use.end_m, end_m=use.start_m),)
    )
    engine = ComparisonEngine(network, EvidenceIndex(VERSION))
    for cap in (1, 2, 3, 12):
        r = replace(req, candidate_limit=cap, search_strategy="hybrid")
        a, b = engine.compare(r), engine.compare(r)
        assert a.payload() == b.payload()
        assert a.candidates_examined <= cap
        assert len({route.route_id for route in a.routes}) == len(a.routes)
        assert a.illumination_winner is None
    assert a.duplicate_candidates > 0
    new_net, _ = crowded_fixture()
    assert new_net.expanded_topology is not network.expanded_topology


def test_warm_topology_never_reuses_temporal_permission():
    network, req = diamond()
    req = replace(req, search_strategy="hybrid")
    topology = network.expanded_topology
    index = EvidenceIndex(VERSION)
    baseline = search(network, req, index).routes[0]
    verified = assertion(
        indicator="access",
        value="blocked",
        mode="evening",
        a=40,
        b=70,
        valid_until=NOW.replace(hour=22),
    )
    with_closure = EvidenceIndex(VERSION, [verified])
    evening = search(network, req, with_closure)
    late = search(network, replace(req, departure=NOW.replace(hour=23)), with_closure)
    assert evening.routes[0].length_m > baseline.length_m
    assert late.routes[0].length_m == pytest.approx(baseline.length_m)
    assert topology is network.expanded_topology
    assert search(network, req, index).routes[0] == baseline


def test_service_area_and_inventory_status():
    network, req = diamond()
    boundary = box(
        req.origin[0] - 0.01,
        req.origin[1] - 0.01,
        req.destination[0] + 0.01,
        req.destination[1] + 0.01,
    )
    frame = gpd.GeoDataFrame(
        {"category": [], "entity_id": [], "sources": []},
        geometry=[],
        crs=network.graph.graph["crs"],
    )
    available = ComparisonEngine(
        network,
        EvidenceIndex(VERSION),
        places=PlaceIndex(frame, network, status="inventory_complete"),
    )
    missing = ComparisonEngine(network, EvidenceIndex(VERSION))
    service = RoutingService(
        {"available": AreaRouter(available, boundary), "missing": AreaRouter(missing, boundary)}
    )
    req = service.request(req.origin, req.destination, NOW, preference="main_road")
    a = service.compare("available", req)
    b = service.compare("missing", req)
    assert a.search_strategy == "hybrid"
    assert a.routes[0].mapped_places == () and a.poi_inventory == "inventory_complete"
    assert b.routes[0].mapped_places is None and b.poi_inventory == "unavailable"
    assert a.preference_route == a.routes[1].route_id and a.illumination_winner is None
    bad_snap = service.compare("available", replace(req, destination=coords(network, 120, 300)))
    assert bad_snap.state == "no_feasible_mapped_route"
    assert "destination_snap_failed" in bad_snap.reasons and "snap limit" in bad_snap.snap_detail
    with pytest.raises(LocationError, match="destination_outside_supported_area"):
        service.compare("available", replace(req, destination=(0, 0)))
    with pytest.raises(LocationError, match="area_not_loaded"):
        service.compare("unknown", req)
