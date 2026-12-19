"""Synthetic fixtures for audit mechanics. No fixture describes Vesu."""

import json
from pathlib import Path

import pytest
from shapely.geometry import Point

from safetynavigation import osm_snapshot
from safetynavigation.osm_features import (
    PROJECT,
    binary_status,
    indicator_statuses,
    inventory_pois,
    summarize_coverage,
    walking_graph,
)
from safetynavigation.osm_snapshot import SnapshotError, digest, load_snapshot, validate_response
from safetynavigation.vesu_audit import pilot_segments, study_geometry

CONFIG = {
    "center_lon_lat": [75.0, 10.0],
    "report_radius_m": 40,
    "buffer_m": 25,
    "download_bbox_lon_lat": [74.99, 9.99, 75.01, 10.01],
}


def node(osm_id, lon, lat=10.0, **tags):
    return {"type": "node", "id": osm_id, "lon": lon, "lat": lat, "tags": tags}


def way(osm_id, nodes, **tags):
    return {"type": "way", "id": osm_id, "nodes": nodes, "tags": tags}


def test_distinguishes_explicit_no_missing_and_unclassified_tag():
    states = [binary_status(value, {"yes"}, {"no"}) for value in ("no", None, "automatic", "yes")]
    assert states == ["negative", "missing", "other", "positive"]


def test_boundary_is_projected_and_download_covers_buffer():
    _, reporting, extraction = study_geometry(CONFIG)
    assert reporting.is_valid and extraction.is_valid
    assert reporting.area == pytest.approx(3.14159 * 40**2, rel=0.001)
    assert extraction.contains(reporting)
    with pytest.raises(ValueError, match="outside the download bbox"):
        study_geometry({**CONFIG, "buffer_m": 3000})


def test_length_counts_reciprocal_edges_once_and_clips_to_pilot():
    _, reporting, extraction = study_geometry(CONFIG)
    elements = [node(1, 74.998), node(2, 75.002), way(10, [1, 2], highway="residential")]
    graph, physical, _ = walking_graph(elements, extraction)
    assert graph.number_of_edges() == 2
    assert len(physical) == 1
    rows = list(pilot_segments(physical, reporting))
    assert rows[0]["report_m"] == pytest.approx(80, abs=0.02)


def test_foot_restrictions_and_barriers_are_not_silently_connected():
    _, _, extraction = study_geometry(CONFIG)
    elements = [
        node(1, 74.9998),
        node(2, 75.0, barrier="gate", access="private"),
        node(3, 75.0002),
        way(
            10,
            [1, 2, 3],
            highway="residential",
            access="private",
            foot="yes",
            **{"oneway:foot": "yes"},
        ),
        way(11, [1, 3], highway="service", foot="no"),
    ]
    graph, physical, _ = walking_graph(elements, extraction)
    assert set(physical) == {"10:0", "10:1"}
    assert graph.number_of_edges() == 2
    assert len([number for number in graph if number < 0]) == 2


def test_opening_hours_and_poi_dedup_keep_source_identifiers():
    point = (75, 10)
    outline = [
        (74.9999, 9.9999),
        (75.0001, 9.9999),
        (75.0001, 10.0001),
        (74.9999, 10.0001),
        (74.9999, 9.9999),
    ]
    area = {
        **way(25, [], amenity="cafe", name="Fixture Cafe"),
        "geometry": [{"lon": lon, "lat": lat} for lon, lat in outline],
    }
    elements = [
        node(4, *point, name="FIXTURE Cafe", amenity="cafe", opening_hours="24/7"),
        node(5, *point, name="Different Venue", shop="books"),
        area,
    ]
    pois, _ = inventory_pois(elements, Point(PROJECT(*point)).buffer(50))
    assert len(pois) == 2
    cafe = pois.loc[pois.category == "food_drink_market"].iloc[0]
    assert cafe.osm_sources == ["way/25", "node/4"]
    assert cafe.opening_hours == "24/7"
    assert pois.loc[pois.category == "shop", "opening_hours"].isna().all()


def test_coverage_weights_metres_and_preserves_unknown():
    base = dict(
        highway="residential",
        sidewalk=None,
        sidewalk_left=None,
        sidewalk_right=None,
        sidewalk_both=None,
        width=None,
        lanes=None,
    )
    rows = [
        {**base, "lit": value, "report_m": length}
        for value, length in [("yes", 10), ("no", 20), (None, 70)]
    ]
    assert summarize_coverage(rows)["lighting"] == {
        "metres": {"positive": 10, "negative": 20, "missing": 70, "other": 0},
        "known_pct": 30,
    }
    assert indicator_statuses({**rows[0], "sidewalk_left": "no"})["sidewalk"] == "other"


def response(elements, total=None, **fields):
    expected_nodes = len(elements)
    count = {
        "type": "count",
        "tags": {
            "total": str(expected_nodes if total is None else total),
            "nodes": str(expected_nodes),
            "ways": "0",
            "relations": "0",
        },
    }
    return json.dumps(
        {
            "elements": [*elements, count],
            "osm3s": {"timestamp_osm_base": "2026-01-01T00:00:00Z"},
            **fields,
        }
    )


def test_verified_empty_differs_from_incomplete_response():
    assert validate_response(response([]))[0] == []
    with pytest.raises(SnapshotError, match="mismatch"):
        validate_response(response([], total=12))
    with pytest.raises(SnapshotError, match="timeout"):
        validate_response(response([], remark="timeout"))
    with pytest.raises(SnapshotError, match="terminal count"):
        validate_response('{"elements": []}')


def test_offline_cache_replays_without_network(monkeypatch, tmp_path):
    def unavailable(*args, **kwargs):
        pytest.fail("Offline processing attempted a network request")

    monkeypatch.setattr(osm_snapshot, "urlopen", unavailable)
    snapshot_path = Path(tmp_path) / "snapshot.json"
    with pytest.raises(SnapshotError, match="No cached snapshot"):
        load_snapshot("fixture", snapshot_path, offline=True)
    expected = [node(1, 75.0)]
    raw = response(expected)
    snapshot_path.write_text(
        json.dumps(
            {
                "query": "fixture",
                "metadata": {},
                "response": raw,
                "response_sha256": digest(raw),
            }
        ),
        encoding="utf-8",
    )
    assert load_snapshot("fixture", snapshot_path, offline=True)[0] == expected
    with pytest.raises(SnapshotError, match="mismatch"):
        load_snapshot("different", snapshot_path, offline=True)


def test_failed_online_acquisition_does_not_cache_partial_response(monkeypatch, tmp_path):
    class Partial:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def read(self):
            return response([], remark="timeout").encode()

    monkeypatch.setattr(osm_snapshot, "urlopen", lambda *a, **kw: Partial())
    snapshot = tmp_path / "snapshot.json"
    with pytest.raises(SnapshotError, match="Overpass reported timeout"):
        load_snapshot("fixture", snapshot)
    assert not snapshot.exists()
