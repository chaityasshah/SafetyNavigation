"""Tests use fictitious candidates and do not send live requests."""

import json

import pytest
from shapely.geometry import box

pytest.importorskip("fastapi")

from safetynavigation.batch_location_coverage import (  # noqa: E402
    Candidate,
    Query,
    audit,
    classify,
    load_queries,
    match_kind,
    report,
)


def test_match_rules_distinguish_aliases_and_competing_names():
    assert match_kind("fixture", "fixture", (), "")[0] == "exact"
    assert match_kind("fixture", "original", ("fixture",), "")[0] == "alias"
    assert match_kind("fixture he", "fixture heights", (), "")[0] == "partial"
    assert match_kind("rivloi heights", "rivoli heights", (), "")[0] == "fuzzy"
    assert match_kind("fixture", "unrelated", (), "opposite fixture")[0] == "address only"
    assert classify(["exact", "alias"]) == "ambiguous match"
    assert classify(["partial"]) == "probable match"
    assert classify([]) == "missing"


def test_read_text_and_reviewed_csv(tmp_path):
    text = tmp_path / "names.txt"
    text.write_text("Fixture One\n\nFixture Two\n", encoding="utf-8")
    assert load_queries(text) == [Query("Fixture One"), Query("Fixture Two")]
    reviewed = tmp_path / "review.csv"
    reviewed.write_text("name,reviewed_correct_ids\nFixture One,one|osm:node/2\n", encoding="utf-8")
    assert load_queries(reviewed) == [Query("Fixture One", frozenset({"one", "osm:node/2"}))]
    text.write_text("Fixture\nfixture\n", encoding="utf-8")
    assert load_queries(text) == [Query("Fixture"), Query("fixture")]


def test_only_reviewed_targets_enter_top_k_and_missing_raw_records_stay_distinct(tmp_path):
    def candidate(name, entity, ref):
        return Candidate(name, (), "", ("osm",), (ref,), (72.77, 21.15), entity_id=entity)

    first = candidate("Fixture Alpha", "one", "osm:node/1")
    second = candidate("Fixture Alpha", "two", "osm:node/2")
    excluded = candidate("Fixture Hidden", "", "osm:node/3")

    class FixtureTrace:
        boundary = box(72.72, 21.1, 72.82, 21.2)
        indexed = {first.source_records[0], second.source_records[0]}

        def hits(self, key, _limit):
            return (1, [("exact", 1.0, excluded)]) if key == "fixture hidden" else (0, [])

        def stage(self, _candidate, _refs):
            return "raw; absent from processed tables and local search index"

    names = [
        Query("Fixture Alpha", frozenset({"osm:node/2"})),
        Query("Fixture Hidden", frozenset({"osm:node/3"})),
        Query("Fixture Other"),
    ]
    summary, matches = audit(
        names,
        lambda name: {
            "Fixture Alpha": [first, second],
            "Fixture Other": [first],
            "Fixture Hidden": [],
        }[name],
        FixtureTrace(),
        20,
    )
    assert summary[0]["classification"] == "ambiguous match"
    assert summary[0]["correct_rank"] == 2
    assert summary[1]["classification"] == "missing"
    assert summary[1]["raw_unindexed_lead"]
    report(tmp_path, summary, matches)
    run = json.loads((tmp_path / "run.json").read_text(encoding="utf-8"))
    assert (run["reviewed"], run["top_1_rate"], run["top_5_rate"]) == (2, 0.0, 0.5)
    assert "absent from processed tables" in (tmp_path / "candidates.csv").read_text()
