"""Synthetic records for the standalone source matching rules."""

from collections import Counter
from datetime import date

import pytest
from shapely.geometry import Point, box

pytest.importorskip("fastapi")

from safetynavigation.api.geography import PlaceMapFeature  # noqa: E402
from safetynavigation.foursquare_integration import (  # noqa: E402
    apply_actions,
    classification,
    match_plan,
    place_digest,
    search_only_category,
)
from safetynavigation.osm_features import PROJECT  # noqa: E402

TODAY = date(2026, 12, 3)


def point(name="Fixture Store"):
    return PlaceMapFeature(
        geometry={"type": "Point", "coordinates": [72.77, 21.15]},
        properties={
            "entity_id": "overture:old",
            "name": name,
            "category": "shop",
            "sources": ["overture"],
            "providers": [],
            "licenses": ["Apache-2.0"],
            "source_records": ["overture:old"],
            "hours_state": "unknown",
            "potential_assistance": False,
        },
    )


def row(id_, *, lon=72.77, name="Fixture Store", category="shop", close=None):
    return {
        "id": id_,
        "name": name,
        "category": category,
        "coords": [lon, 21.15],
        "point": Point(*PROJECT(lon, 21.15)),
        "inside": True,
        "side": "east",
        "address": "10 Test Tower, Surat",
        "raw_address": "10 Test Tower",
        "refreshed": TODAY,
        "closed": close,
        "flags": [],
    }


def test_source_and_geometry_evidence_preserve_branches_and_existing_pin():
    existing = [point()]
    actions, audit = match_plan(
        [
            row("match"),
            row("separate", lon=72.773),
            row("ambiguous", lon=72.7705),
            row("closed", close=TODAY),
        ],
        existing,
        {},
        set(),
        TODAY,
    )
    assert Counter(d["decision"] for d in audit) == {
        "closed_or_flagged": 1,
        "compatible_local_match": 1,
        "new_search_entry": 1,
        "ambiguous_weak_local_identity": 1,
    }
    before = place_digest(existing)
    plan = {"baseline_sha256": before, "licence": "Apache-2.0", "actions": actions}
    merged, added = apply_actions(existing, plan, box(72.7, 21.1, 72.8, 21.2))
    assert merged.geometry.coordinates == (72.77, 21.15)
    assert merged.properties.entity_id == "overture:old"
    assert merged.properties.address == "10 Test Tower, Surat"
    assert added.properties.hours_state == "unknown"
    assert added.properties.source_records == ["foursquare:separate"]
    with pytest.raises(ValueError, match="rebuilding"):
        apply_actions(existing, plan, box(72.7, 21.1, 72.8, 21.2))


def test_shared_id_does_not_override_coordinate_conflicts_or_enter_ambiguous_category():
    existing = [point()]
    actions, audit = match_plan(
        [
            row("shared", lon=72.773),
            row("conflicting", category="conflicting"),
            row("private", name="Fixture House", category="residential"),
        ],
        existing,
        {"overture:old": {"shared"}},
        {"shared"},
        TODAY,
    )
    assert not actions
    assert {d["decision"] for d in audit} == {
        "shared_id_coordinate_conflict",
        "unclassified_or_conflicting",
        "residential_complex_identity_uncertain",
    }
    assert classification(
        ["Community and Government > Residential Building > Apartment or Condo"]
    ) == ("residential")


def test_city_suffix_does_not_hide_nearby_conflicting_coordinate():
    items = [row("possible_duplicate", lon=72.7708)]
    actions, audit = match_plan(items, [point("Fixture Store Surat")], {}, set(), TODAY)
    assert not actions
    assert audit[0]["decision"] == "ambiguous_weak_local_identity"


def test_addressed_typed_office_is_search_only_and_exact_duplicate_row_is_withheld():
    office = ["Business and Professional Services > Office"]
    assert search_only_category(office, "10 Test Tower") == "other_commercial"
    assert search_only_category(office, None) is None
    assert (
        search_only_category(["Business and Professional Services > Financial Service"], "10")
        is None
    )
    complex_label = "Community and Government > Residential Building > Apartment or Condo"
    home = dict(row("a", name="Fixture Heights", category="residential"), labels=[complex_label])
    clone = dict(home, id="b")
    actions, audit = match_plan([home, clone], [], {}, set(), TODAY)
    assert len(actions) == 1 and actions[0]["category"] == "residential"
    assert {x["decision"] for x in audit} == {
        "new_search_entry",
        "duplicate_identical_addressed_pin",
    }
