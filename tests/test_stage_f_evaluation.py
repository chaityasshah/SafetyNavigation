"""Regression checks for the held-out benchmark and independent verification math."""

from collections import Counter
from types import SimpleNamespace

import pytest
import shapely
from shapely.geometry import LineString, Point, box

from safetynavigation.routing import Route, SegmentUse
from scripts.evaluate_stage_f import (
    BANDS,
    FIXTURE,
    RESERVED,
    choice,
    independent_overlap,
    read,
    reference_route,
)


def test_frozen_cases_are_balanced_and_do_not_reuse_junctions():
    data = read(FIXTURE)
    pairs = data["pairs"]
    assert data["inventory"]["named_count"] == 5483
    assert len(pairs) == 126
    assert len({node for row in pairs for node in row["nodes"]}) == 252
    cells = Counter((row["zone"], tuple(row["band"])) for row in pairs)
    assert cells == {(zone, band): 14 for zone in ("east", "west", "cross") for band in BANDS}
    assert all(row["band"][0] <= row["air_m"] < row["band"][1] for row in pairs)
    assert all(
        row["venue_count_150m"][0] == 0 for row in pairs if row["group"] == "sparse_endpoint"
    )
    reserve = read(RESERVED)
    assert data["graph_sha256"] == reserve["graph_sha256"]
    assert [row["nodes"] for row in pairs if row["group"] == "reserved"] == [
        [row["origin_osm_node"], row["destination_osm_node"]] for row in reserve["pairs"]
    ]


def test_independent_partial_edge_geometry_and_overlap():
    a = SegmentUse(1, 2, "0", "a", 1, 50, 100)
    b = SegmentUse(1, 2, "0", "a", 1, 70, 120)
    first = Route((a,), LineString([(50, 0), (100, 0)]))
    second = Route((b,), LineString([(70, 0), (120, 0)]))
    network = SimpleNamespace(
        lines={"a": LineString([(0, 0), (120, 0)])},
        graph=SimpleNamespace(edges={(1, 2, "0"): {"highway": "primary"}}),
    )
    measured = reference_route(first, network, box(0, -1, 120, 1), shapely.STRtree([Point(20, 0)]))
    assert measured[:3] == (50, 1, 1)
    assert measured[3][35] == pytest.approx((0.2, 40))
    assert independent_overlap(first, second) == pytest.approx((0.6, 0.84))


def test_independent_pareto_reference_filters_dominated_and_unknown():
    base = (100, 0.2, 0.4)
    options = [base, (110, 0.3, 0.4), (112, 0.3, 0.39), (107, 0.25, 0.4), None]
    assert choice(options, 0.10) == [1]
    assert choice(options, 0.15) == []
    assert choice([None, options[1]], 0.10) is None
