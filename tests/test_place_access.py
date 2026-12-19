"""Synthetic access fixtures test entrance selection independently of route search."""

from types import SimpleNamespace

import networkx as nx
import pytest
from shapely.geometry import Point, box

pytest.importorskip("fastapi")

from safetynavigation.api.access import EntranceReview, build_access  # noqa: E402
from safetynavigation.api.geography import PlaceMapFeature  # noqa: E402
from safetynavigation.routing import RouteError  # noqa: E402

BASE = (72.77, 21.15)
CORNER = (72.7698, 21.1498)
OTHER = (72.7702, 21.1498)


def fixture_place(refs=("osm:way/1", "overture:fixture")):
    return PlaceMapFeature.model_validate(
        {
            "geometry": {"type": "Point", "coordinates": BASE},
            "properties": {
                "entity_id": "fixture",
                "name": "Test property",
                "category": "shop",
                "sources": ["osm", "overture"],
                "source_records": refs,
                "providers": [],
                "licenses": ["ODbL-1.0"],
                "hours_state": "unknown",
                "potential_assistance": False,
            },
        }
    )


def fixture_map(**tags):
    coordinates = [CORNER, OTHER, (72.7702, 21.1502), (72.7698, 21.1502), CORNER]
    return {
        "osm:way/1": {
            "type": "way",
            "id": 1,
            "nodes": [10, 20, 30, 40, 10],
            "tags": {"building": "retail"},
            "geometry": [{"lon": x, "lat": y} for x, y in coordinates],
        },
        "osm:node/10": {
            "type": "node",
            "id": 10,
            "tags": {"entrance": "main", **tags},
            "lon": CORNER[0],
            "lat": CORNER[1],
        },
        "osm:node/20": {
            "type": "node",
            "id": 20,
            "tags": {"entrance": "yes"},
            "lon": OTHER[0],
            "lat": OTHER[1],
        },
    }


class FixtureNetwork:
    def __init__(self, connected, distance=47):
        self.graph = nx.DiGraph((node, 500 + node) for node in connected)
        self.distance = distance

    def project(self, lon, lat):
        return lon * 100_000, lat * 100_000

    def snap(self, coordinates, max_distance_m=60):
        distance = self.distance if tuple(coordinates) == BASE else 2
        if distance > max_distance_m:
            raise RouteError("Fixture has no snap")
        return SimpleNamespace(distance_m=distance)


def fixture_area(*connected, distance=47):
    return SimpleNamespace(
        boundary=box(72.76, 21.14, 72.78, 21.16),
        engine=SimpleNamespace(network=FixtureNetwork(connected, distance)),
    )


def test_source_identity_beats_proximity_to_unrelated_footprint():
    place = fixture_place(("overture:fixture",))
    access = build_access(place, fixture_area(10), fixture_map())
    assert access.options == [] and access.footprint is None and access.preferred is None
    assert access.approximate_snap_m == 47


def test_conflicting_footprint_identities_do_not_supply_an_entrance():
    rows = fixture_map()
    rows["osm:way/2"] = {**rows["osm:way/1"], "id": 2}
    place = fixture_place(("osm:way/1", "osm:way/2"))
    access = build_access(place, fixture_area(10), rows)
    assert access.options == [] and access.preferred is None


def test_centroid_fallback_and_exactly_one_connected_entrance():
    place = fixture_place()
    access = build_access(place, fixture_area(10), fixture_map())
    assert access.preferred.position == CORNER
    assert access.approximate_snap_m == 47 and access.footprint.type == "Polygon"
    assert place.geometry.coordinates == BASE
    missing = build_access(place, fixture_area(distance=61), fixture_map())
    assert missing.preferred is None and missing.approximate_snap_m is None


def test_multiple_connected_entrances_require_a_choice():
    access = build_access(fixture_place(), fixture_area(10, 20), fixture_map())
    assert {choice.position for choice in access.options} == {CORNER, OTHER}
    assert access.preferred is None


@pytest.mark.parametrize(
    "tags",
    [{"access": "private"}, {"foot": "no"}, {"locked": "yes"}, {"foot": "yes", "locked": "yes"}],
)
def test_restricted_entrance_is_excluded_even_if_fixture_graph_has_a_node(tags):
    access = build_access(fixture_place(), fixture_area(10, 20), fixture_map(**tags))
    assert [choice.position for choice in access.options] == [OTHER]


def test_local_review_is_bound_to_source_and_preserves_the_original_coordinate():
    review = EntranceReview.model_validate(
        {
            "place_id": "fixture",
            "source_records": ["osm:way/1", "overture:fixture"],
            "original_position": BASE,
            "entrance_position": CORNER,
            "verification_status": "locally_reviewed",
            "reviewed_on": "2026-11-30",
            "reason": "Synthetic fixture reason",
            "provenance": "Synthetic fixture reviewer",
        }
    )
    place = fixture_place()
    area = fixture_area(10, 20)
    access = build_access(place, area, fixture_map(), (review,))
    assert access.preferred.source == "locally_reviewed" and access.preferred.position == CORNER
    assert access.preferred.reference == "local entrance review"
    assert place.geometry.coordinates == BASE
    stale = review.model_copy(update={"original_position": OTHER})
    assert build_access(place, area, fixture_map(), (stale,)).preferred is None
    blocked = fixture_map(access="private")
    assert build_access(place, area, blocked, (review,)).preferred.position == OTHER
    assert Point(*review.entrance_position).distance(Point(*BASE)) > 0


@pytest.mark.parametrize("barrier", [False, True])
def test_shared_path_resolves_only_when_the_mapped_connection_is_unobstructed(barrier):
    area = fixture_area()
    graph = area.engine.network.graph
    graph.add_edge(10, 11, way_id=3)
    graph.add_edge(11, 12, way_id=4)
    rows = fixture_map()
    rows["osm:node/10"]["tags"] = {}
    rows["osm:node/11"] = {"type": "node", "lon": 72.7697, "lat": 21.1496}
    rows["osm:way/3"] = {"type": "way", "id": 3, "tags": {"highway": "footway"}}
    if barrier:
        rows["osm:way/4"] = {
            "type": "way",
            "id": 4,
            "tags": {"barrier": "fence"},
            "geometry": [{"lon": 72.7696, "lat": 21.1497}, {"lon": 72.7699, "lat": 21.1497}],
        }
    access = build_access(fixture_place(), area, rows)
    if barrier:
        assert access.preferred is None
    else:
        assert access.preferred.source == "mapped_access_path"
        assert access.preferred.reference == "osm:way/3"
        assert access.preferred.position == CORNER


def test_unspecified_gate_access_is_not_assumed():
    access = build_access(fixture_place(), fixture_area(10, 20), fixture_map(barrier="gate"))
    assert [choice.position for choice in access.options] == [OTHER]
