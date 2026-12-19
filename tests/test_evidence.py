"""Synthetic section links and CSV rows used only for unit tests."""

import csv
import json

import pytest

from safetynavigation.evidence import COLUMNS, EvidenceError, load_observations, read_sections
from safetynavigation.routing import SegmentUse
from safetynavigation.survey import section_groups, uncovered_intervals


@pytest.fixture
def registry(tmp_path):
    path = tmp_path / "fixture.geojson"
    path.write_text(
        json.dumps(
            {
                "survey_id": "fixture",
                "features": [
                    {
                        "properties": {
                            "section_id": "S01",
                            "length_m": 95,
                            "links": [
                                {
                                    "segment_id": "fixture:A",
                                    "way_id": 1,
                                    "start_m": 10,
                                    "end_m": 50,
                                },
                                {
                                    "segment_id": "fixture:B",
                                    "way_id": 2,
                                    "start_m": 85,
                                    "end_m": 30,
                                },
                            ],
                        }
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    return read_sections(path)


def observation(**values):
    return (
        dict.fromkeys(COLUMNS, "")
        | {
            "survey_id": "fixture",
            "section_id": "S01",
            "observed_at": "2020-01-01T20:00:00+05:30",
            "scenario": "evening",
            "source": "direct_field",
            "side": "left",
            "from_m": "30",
            "to_m": "55",
        }
        | values
    )


def import_rows(tmp_path, registry, *rows):
    path = tmp_path / "fixture.csv"
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    return load_observations(path, *registry)


def test_preserves_negative_missing_unable_and_projects_partial_extent(tmp_path, registry):
    obs = observation(lighting="absent", visibility="unable_to_observe", open_establishments="0")
    import_result = import_rows(tmp_path, registry, obs)
    row = import_result.observations[0]
    assert row.original == obs
    assert row.statuses["lighting"] == "absent"
    assert row.statuses["visibility"] == "unable_to_observe"
    assert row.statuses["footpath"] is None
    assert row.measurements["open_establishments"] == 0
    links = import_result.links[row.line]
    assert [(link.segment_id, link.start_m, link.end_m) for link in links] == [
        ("fixture:A", 40, 50),
        ("fixture:B", 85, 70),
    ]


def test_conflicts_keep_both_readings_and_compare_only_matching_scenarios(tmp_path, registry):
    rows = [
        observation(lighting="continuous"),
        observation(lighting="absent", side="both"),
        observation(lighting="absent", scenario="late_night"),
        observation(lighting="absent", side="right", from_m="60", to_m="65"),
    ]
    results = import_rows(tmp_path, registry, *rows)
    assert len(results.observations) == 4
    assert results.potential_disagreements == ((2, 3, "lighting"),)


def test_unable_to_observe_can_be_recorded_without_extent(tmp_path, registry):
    result = import_rows(
        tmp_path,
        registry,
        observation(from_m="", to_m="", lighting="unable_to_observe", activity_count="unknown"),
    )
    assert result.links[2] == ()


@pytest.mark.parametrize(
    ("update", "message"),
    [
        ({"section_id": "S99"}, "Unknown section"),
        ({"survey_id": "mismatched"}, "Survey ID"),
        ({"observed_at": "2020-01-01T20:00:00"}, "time-zone offset"),
        ({"to_m": "120"}, "exceeds section length"),
        ({"lighting": "absent", "from_m": "", "to_m": ""}, "from_m"),
        ({"activity_count": "0", "activity_seconds": "60"}, "120 seconds"),
        ({"longest_known_open_gap_m": "10", "open_establishments": "1"}, "Known gap"),
        ({"source": "official_publication"}, "source_ref"),
    ],
)
def test_rejects_invalid_row(tmp_path, registry, update, message):
    with pytest.raises(EvidenceError, match=message):
        import_rows(tmp_path, registry, observation(**update))


def test_survey_partition_and_overlap_subtraction_preserve_lengths():
    assert uncovered_intervals(75, 0, [(10, 20), (18, 30)]) == [(75, 30), (10, 0)]
    arc = SegmentUse(1, 2, "fixture", "fixture", 1, 200, 0)
    groups = list(section_groups([arc], 110))
    assert [(group[0].start_m, group[-1].end_m) for group in groups] == [(200, 100), (100, 0)]
