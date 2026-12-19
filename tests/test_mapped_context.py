"""Geometry, candidate eligibility and discrimination for the live mapped comparison."""

from types import SimpleNamespace

import pytest
from shapely.geometry import LineString, Point, box

from safetynavigation.mapped_context import MappedContextIndex, experimental_value, pareto_order
from safetynavigation.routing import SegmentUse


def fixture_index(footprint):
    network = SimpleNamespace(
        lines={"a": LineString([(0, 0), (100, 0)]), "b": LineString([(100, 0), (120, 0)])},
        geometry_for=lambda use: LineString([(use.start_m, 0), (use.end_m, 0)]),
    )
    return MappedContextIndex(network, footprint, [Point(20, 0)])


def test_length_weighted_partial_and_reversed_traversals():
    index = fixture_index(box(-1, -1, 125, 1))
    a = SegmentUse(1, 2, "0", "a", 1, 0, 100)
    b = SegmentUse(2, 3, "0", "b", 2, 0, 20)
    route = SimpleNamespace(uses=(a, b), length_m=120)
    full = index.route(route)
    assert full.establishment_share == pytest.approx(0.5)
    assert full.longest_mapped_gap_m == pytest.approx(60)
    for begin, end in [(50, 100), (100, 50)]:
        use = SegmentUse(1, 2, "0", "a", 1, begin, end)
        partial = index.route(SimpleNamespace(uses=(use,), length_m=50))
        assert partial.establishment_share == pytest.approx(0.2)
        assert partial.longest_mapped_gap_m == pytest.approx(40)


def test_missing_footprint_has_no_invented_venue_share_or_gap():
    index = fixture_index(box(-1, -1, 80, 1))
    use = SegmentUse(1, 2, "0", "a", 1, 0, 100)
    summary = index.route(SimpleNamespace(uses=(use,), length_m=100))
    assert summary.footprint_share == pytest.approx(0.8)
    assert summary.establishment_share is None
    assert summary.longest_mapped_gap_m is None
    with pytest.raises(ValueError, match="inventory"):
        MappedContextIndex(index.network, index.footprint, [])


def test_pareto_material_gain_dominance_and_canonical_ties():
    routes = [
        (100, 0.2, 0.4),
        (115, 0.4, 0.3),
        (118, 0.4, 0.3),
        (110, 0.3, 0.5),
        (110, 0.3, 0.5),
        (106, 0.25, 0.4),
        None,
    ]
    assert pareto_order(routes, ["base", "trade", "dominated", "z", "a", "small", "unknown"]) == [
        4,
        3,
        1,
    ]
    assert pareto_order([None, routes[1]], ["base", "trade"]) == []
    assert experimental_value(0.2, 0.4) == pytest.approx(0.3)
