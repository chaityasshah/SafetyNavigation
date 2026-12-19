"""Synthetic tests of metadata and coverage mechanics, without provider access."""

import json
from datetime import UTC, date, datetime

import pytest
from shapely.geometry import LineString, Point

from safetynavigation.imagery_coverage import (
    Frame,
    Proximity,
    freshness_groups,
    solar_class,
    validate_export,
)

BBOX = (70, 18, 80, 22)
REFERENCE = date(2026, 11, 29)


def raw(image_id, **changes):
    return {
        "id": image_id,
        "longitude": 72.9,
        "latitude": 19.08,
        "captured_at": "2025-12-24T07:52:27Z",
        "sequence_id": "fixture_sequence",
        "heading": 90,
        "is_pano": False,
        "geometry_source": "computed_geometry",
        **changes,
    }


def put(path, rows, **overrides):
    payload = {
        "bbox": list(BBOX),
        "complete": True,
        "retrieved_utc": "2026-11-29T08:45:43Z",
        "frames": rows,
        **overrides,
    }
    path.write_text(json.dumps(payload), encoding="utf-8-sig")
    return path


def identity(lon, lat):
    return lon, lat


def test_validate_unique_ids_coordinates_dates_and_provenance(tmp_path):
    path = put(
        tmp_path / "fixture.json",
        [
            raw("a"),
            raw("a"),
            raw("b"),
            raw("c", longitude=90),
            raw("d", latitude=None),
            raw("e", latitude=float("nan")),
            raw("f"),
            raw("f", heading=120),
            raw("g", captured_at="2025-12-24"),
        ],
    )
    frames, report = validate_export(path, BBOX, identity)
    assert [entry.image_id for entry in frames] == ["a", "b", "g"]
    assert report["input_rows"] == 9 and report["unique_input_ids"] == 7
    assert report["exact_duplicate_coordinate_records_beyond_first"] == 2
    assert report["frames_without_capture_time"] == 1 and len(report["sha256"]) == 64
    counts = report["validation_counts"]
    assert counts["duplicate_id_rows"] == 2 and counts["conflicting_duplicate_ids_excluded"] == 1
    assert counts["outside_query_bbox"] == counts["missing_coordinates"] == 1
    assert counts["invalid_coordinates"] == 1


def test_invalid_missing_and_measured_empty_are_distinct(tmp_path):
    path = tmp_path / "fixture.json"
    with pytest.raises(FileNotFoundError):
        validate_export(path, BBOX, identity)
    with pytest.raises(ValueError, match="completed query"):
        validate_export(put(path, [], complete=False), BBOX, identity)
    with pytest.raises(ValueError, match="expected bounding box"):
        validate_export(put(path, [], bbox=[70, 18, 79, 22]), BBOX, identity)
    frames, report = validate_export(put(path, []), BBOX, identity)
    assert not frames and report["query_declared_complete"] and report["accepted"] == 0


def fixture_frame(key, x, timestamp, sequence="s"):
    return Frame(key, Point(x, 0), timestamp, sequence, None, None, None, "unknown")


def test_freshness_boundaries_and_solar_estimation():
    before = fixture_frame("a", 0, datetime(2025, 11, 28, 23, 59, tzinfo=UTC))
    after = fixture_frame("b", 0, datetime(2025, 11, 29, tzinfo=UTC))
    unknown = fixture_frame("c", 0, None)
    future = fixture_frame("d", 0, datetime(2026, 12, 1, tzinfo=UTC))
    groups, cutoffs = freshness_groups([before, after, unknown, future], REFERENCE)
    assert groups["from_2025"] == [before, after]
    assert groups["preceding_12_months"] == [after]
    assert cutoffs["preceding_12_months"] == date(2025, 11, 29)
    assert solar_class(datetime(2025, 12, 24, 7, tzinfo=UTC), 72.9, 19.08) == "daylight"
    assert (
        solar_class(datetime(2025, 12, 24, 21, tzinfo=UTC), 72.9, 19.08) == "below_civil_twilight"
    )


def test_length_union_sequence_dedup_and_newest_per_segment():
    old = datetime(2024, 1, 1, tzinfo=UTC)
    recent = datetime(2025, 12, 24, tzinfo=UTC)
    frames = [fixture_frame("a", 50, old), fixture_frame("b", 50, recent)]
    prox = Proximity(frames, 10)
    line = LineString([(0, 0), (100, 0)])
    other = LineString([(0, 40), (100, 40)])
    stats, details = prox.network([("s1", line), ("s2", other)])
    assert stats["covered_network_m"] == pytest.approx(20)
    assert stats["uncovered_network_m"] == pytest.approx(180)
    assert stats["full_length_of_segments_with_nearby_frames_m"] == 100
    assert stats["segments_with_nearby_frames"] == stats["segments_without_nearby_frames"] == 1
    assert stats["images_within_distance"] == 2 and stats["sequences_within_distance"] == 1
    assert details[0]["latest_nearby_utc"] == recent.isoformat()
    assert details[1]["latest_nearby_utc"] is None
    assert Proximity(frames, 10).network([("s1", line), ("s2", other)]) == (stats, details)


def test_route_gaps_continue_across_edge_boundaries():
    edges = [
        LineString([(0, 0), (20, 0)]),
        LineString([(20, 0), (30, 0)]),
        LineString([(30, 0), (100, 0)]),
    ]
    single = Proximity([fixture_frame("a", 35, None)], 10).route(edges)
    assert single["covered_pct"] == pytest.approx(20)
    assert single["longest_uncovered_m"] == pytest.approx(55)
    assert single["sequences_near_route"] == 1
    empty = Proximity([], 10).route(edges)
    assert empty["longest_uncovered_m"] == 100 and empty["covered_pct"] == 0
