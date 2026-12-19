"""Synthetic math and access fixtures for the offline Stage D experiment."""

from types import SimpleNamespace

import networkx as nx
import numpy as np
import pytest
from shapely.geometry import Point

pytest.importorskip("fastapi")
pytest.importorskip("rasterio")

from safetynavigation.routing import SegmentUse, Snap  # noqa: E402
from safetynavigation.stage_d_experiment import (  # noqa: E402
    assistance_distances,
    distance_to_facilities,
    score,
    select,
    window_min,
)


def test_window_min_uses_continuous_distance_and_short_route():
    widths = np.array([60.0, 60.0, 60.0])
    values = np.array([1.0, 0.0, 1.0])
    assert window_min(widths, values, 100) == pytest.approx(0.4)
    assert window_min(widths, values, 300) == pytest.approx(2 / 3)


def test_directed_facility_distance_with_internal_entrance_and_no_sources():
    arc = SegmentUse(1, 2, "fixture", "segment", 1, 0, 100)
    graph = nx.MultiDiGraph()
    graph.add_edge(1, 2, length=100)
    net = SimpleNamespace(graph=graph, arcs={1: arc})
    entrance = Snap("fixture", "segment", 60, 0, Point(60, 0))
    mapped = distance_to_facilities(net, [entrance])
    assert assistance_distances(mapped, arc, np.array([0.0, 40.0, 80.0])).tolist() == [
        60.0,
        20.0,
        np.inf,
    ]
    empty = distance_to_facilities(net, [])
    assert np.isinf(assistance_distances(empty, arc, np.array([40.0]))[0])


def row(length, observed, bounds=(0.0, 1.0)):
    return {
        "length_m": length,
        "profiles": {
            "observed": {
                "low": [observed, 0.2, 0.0, 0.0],
                "high": [1.0, 0.2, 1.0, 1.0],
                "support": [observed, 1.0, 0.0, 0.0],
                "windows": {100: bounds},
            }
        },
    }


def test_unmapped_family_retains_weight_and_bounds_prevent_false_winner():
    a, b = row(1000, 0), row(1100, 0.6)
    weights = (0.5, 0.5, 0.0, 0.0)
    results = [score(a, weights), score(b, weights)]
    assert results[0] == pytest.approx(dict(low=0.1, high=0.6, mid=0.35, support=0.5))
    assert results[1]["mid"] - results[0]["mid"] == pytest.approx(0.15)
    assert select([a, b], results) == (1, 0)
