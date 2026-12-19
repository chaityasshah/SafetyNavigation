"""Independent oracles and application-contract checks on labelled simulated networks."""

import json
from itertools import pairwise
from random import Random

import geopandas as gpd
import networkx as nx
import pytest
from shapely.geometry import Point
from test_illumination import NOW, VERSION, assertion, diamond
from test_routing import X, Y, coords, fixture_network

from safetynavigation.assertions import EvidenceIndex, Policy
from safetynavigation.candidate_search import search
from safetynavigation.comparison import ComparisonEngine, Request
from safetynavigation.illumination import Atom, summarize
from safetynavigation.route_context import PlaceIndex


def test_exact_prefix_windows_against_independent_one_metre_oracle():
    rng = Random(5789)
    for window in (17, 50, 100, 150):
        cells = []
        atoms = []
        for _ in range(12):
            length = rng.randint(3, 22)
            q = rng.choice((0, 0.5, 1))
            value = rng.choice((0, 0.5, 1))
            cells.extend([(q, q * value)] * length)
            atoms.append(Atom(length, int(q > 0), q, q * value))
        p = Policy(window_m=window)
        m = summarize(atoms, p)
        h = min(window, len(cells))
        windows = [cells[i : i + h] for i in range(len(cells) - h + 1)]
        lows = [sum(lower for _, lower in w) / h for w in windows]
        highs = [sum(lower + 1 - q for q, lower in w) / h for w in windows]
        assert m.weakest_bounds == pytest.approx((min(lows), min(highs)))
        valid = [
            (sum(lower for _, lower in w) / sum(q for q, _ in w), i)
            for i, w in enumerate(windows)
            if all(q >= 0.5 for q, _ in w)
        ]
        if valid:
            assert m.weakest_supported.score == pytest.approx(min(valid)[0])
            assert m.weakest_supported.start_m == pytest.approx(min(valid)[1])
        else:
            assert m.weakest_supported is None


def test_exhaustive_small_graph_and_serializable_deterministic_result():
    net, req = diamond()
    paths = nx.all_simple_paths(nx.DiGraph(net.graph), 1, 3)
    lengths = sorted(
        sum(min(e["length"] for e in net.graph[u][v].values()) for u, v in pairwise(path))
        for path in paths
    )
    index = EvidenceIndex(VERSION)
    found = search(net, req, index)
    assert sorted(r.length_m for r in found.routes) == pytest.approx(lengths)
    assert found.stop == "paths_exhausted"
    engine = ComparisonEngine(net, index)
    first = engine.compare(req)
    assert json.dumps(first.payload(), allow_nan=False) == json.dumps(engine.compare(req).payload())
    with pytest.raises(ValueError, match="fingerprint"):
        ComparisonEngine(net, EvidenceIndex("wrong-snapshot"))


def test_turn_is_measured_at_decisions_and_poi_context_alone_cannot_score():
    net = fixture_network(
        {1: (0, 0), 2: (100, 0), 3: (100, 100), 4: (200, 0)},
        [(1, 2, True), (2, 3, True), (2, 4, True)],
    )
    net.graph.graph["snapshot_sha256"] = VERSION
    frame = gpd.GeoDataFrame(
        {
            "category": ["clinic", "clinic"],
            "entity_id": ["near", "far"],
            "sources": ['["osm","overture"]', '["osm"]'],
        },
        geometry=[Point(X + 60, Y + 10), Point(X + 800, Y + 500)],
        crs=net.graph.graph["crs"],
    )
    req = Request(coords(net, 0, 0), coords(net, 100, 100), NOW)
    engine = ComparisonEngine(net, EvidenceIndex(VERSION), places=PlaceIndex(frame, net))
    r = engine.compare(req).routes[0]
    assert r.turns == 1 and r.main_road_share is None
    assert r.illumination.score is None and len(r.mapped_places) == 1
    poi = r.mapped_places[0]
    assert poi.sources == ("osm", "overture") and poi.distance_m == pytest.approx(10)
    assert "unknown" in poi.status


def test_route_direction_and_invalid_scope():
    from dataclasses import replace

    net, req = diamond()
    row = assertion(
        indicator="access",
        value="blocked",
        direction=-1,
        valid_until=NOW.replace(hour=23),
        mode="any",
    )
    found = search(net, req, EvidenceIndex(VERSION, [row]))
    assert found.routes[0].length_m == pytest.approx(200)
    back = search(
        net,
        replace(req, origin=req.destination, destination=req.origin),
        EvidenceIndex(VERSION, [row]),
    )
    assert back.routes[0].length_m > 200
    with pytest.raises(ValueError, match="outside"):
        EvidenceIndex(VERSION, [replace(row, end_m=101)]).validate(net)
    with pytest.raises(ValueError, match="timestamp"):
        Request(req.origin, req.destination, NOW.replace(tzinfo=None))
