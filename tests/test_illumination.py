"""Simulated evidence only. No fixtures describe either pilot."""

import csv
import json
from dataclasses import replace
from datetime import datetime, timedelta

import pytest
from test_routing import coords, fixture_network

from safetynavigation.assertions import (
    LOCAL,
    EvidenceAssertion,
    EvidenceIndex,
    Policy,
    field_assertions,
    scenario,
)
from safetynavigation.comparison import ComparisonEngine, Request, _evaluate, decide, gate
from safetynavigation.evidence import COLUMNS
from safetynavigation.illumination import Atom, route_profile, summarize
from safetynavigation.routing import Route, SegmentUse

NOW = datetime(2026, 11, 29, 20, tzinfo=LOCAL)
VERSION = "simulated-fixture"
POLICY = Policy()


def assertion(key="fixture:0", value="continuous", a=0, b=100, **changes):
    row = EvidenceAssertion(
        assertion_id=f"{key}:{value}:{a}:{b}",
        network_version=VERSION,
        indicator="lighting",
        segment_id=key,
        start_m=a,
        end_m=b,
        value=value,
        kind="direct_field",
        source="simulated",
        lineage=("simulated-session",),
        observed_at=NOW,
        retrieved_at=NOW,
        verified=True,
        dark_verified=True,
        quality=1,
        side="both",
        mode="evening",
        simulated=True,
    )
    return replace(row, **changes)


def walk(*pieces):
    return Route(tuple(SegmentUse(0, 1, key, key, 1, a, b) for key, a, b in pieces), None)


def summary(rows, route=None, policy=POLICY, departure=NOW):
    r = route or walk(("fixture:0", 0, 100))
    return summarize(route_profile(r, EvidenceIndex(VERSION, rows), departure, 1, policy), policy)


def test_absent_missing_partial_and_conflict():
    unknown = summary([])
    assert (unknown.coverage, unknown.sufficiency, unknown.score, unknown.bounds) == (
        0,
        0,
        None,
        (0, 1),
    )
    absent = summary([assertion(value="absent")])
    assert (absent.score, absent.bounds) == (0, (0, 0))
    m = summary([assertion(b=60)])
    assert (m.coverage, m.score, m.bounds, m.longest_insufficient) == (0.6, 1, (0.6, 1), (60, 100))
    assert m.weakest_supported is None
    m = summary([assertion(), assertion(value="absent", a=40, b=80)])
    assert m.coverage == 1 and m.sufficiency == pytest.approx(0.6)
    assert "conflicting_illumination" in m.reason_codes


@pytest.mark.parametrize(
    "changes",
    [
        {"mode": "late_night"},
        {"kind": "historical_visual"},
        {"kind": "derived_context"},
        {"kind": "mapped_assertion"},
        {"side": "left"},
        {"dark_verified": False},
        {"observed_at": NOW + timedelta(days=1)},
        {"observed_at": NOW - timedelta(days=30)},
        {"value": "unable_to_observe"},
        {"valid_until": NOW},
    ],
)
def test_inapplicable_evidence(changes):
    assert summary([assertion(**changes)]).score is None


def test_no_bonus_for_copy_or_same_lineage():
    r = assertion(quality=0.5)
    assert summary([r]) == summary([r, replace(r, assertion_id="provider-copy")])
    with pytest.raises(ValueError, match="fingerprint"):
        EvidenceIndex("different", [r])


def test_reversal_partial_segmentation_and_cross_edge_gap():
    m = summary([assertion(a=10, b=60)], walk(("fixture:0", 90, 20)), Policy(window_m=25))
    assert m.longest_insufficient == (0, 30) and m.weakest_supported.start_m == 30
    whole = summary([assertion(b=60)])
    split = summary([assertion(b=60)], walk(("fixture:0", 0, 70), ("fixture:1", 0, 30)))
    assert split == whole


@pytest.mark.parametrize("window,expected", [(50, 0), (100, 0.5), (150, 2 / 3)])
def test_window_sensitivity(window, expected):
    p = Policy(window_m=window)
    m = summarize([Atom(83, 1, 1, 1), Atom(50, 1, 1, 0), Atom(190, 1, 1, 1)], p)
    assert m.weakest_supported.score == pytest.approx(expected)
    assert m.weakest_bounds == pytest.approx((expected, expected))
    assert m.weakest_supported.start_m == max(0, 133 - window)


@pytest.mark.parametrize("horizon", [7, 30, 60])
@pytest.mark.parametrize("gate_value", [0.6, 0.7, 0.8])
def test_freshness_and_sufficiency_threshold(horizon, gate_value):
    p = Policy(horizon_days=horizon, sufficiency_gate=gate_value)
    # Change assessment by whole days to preserve scenario, retain fractional-age arithmetic.
    age = int(horizon * (1 - gate_value) + 1e-8)
    for days in (age, age + 1):
        m = summary([assertion(observed_at=NOW - timedelta(days=days))], policy=p)
        assert m.coverage == 1 and m.sufficiency == pytest.approx(1 - days / horizon)
        assert m.bounds == pytest.approx((1 - days / horizon, 1))
        assert ("insufficient_illumination_quality" in gate(m, 100, p)) == (days > age)


def test_time_crossings_and_midnight():
    assert scenario(NOW.replace(hour=0)) == "late_night"
    assert scenario(NOW.replace(hour=2)) == "other"
    assert scenario(NOW.replace(hour=22)) == "late_night"
    at = NOW.replace(hour=21, minute=59, second=30)
    m = summary([assertion()], departure=at)
    assert m.coverage == pytest.approx(0.30)
    assert m.longest_insufficient == (30, 100)
    m = summary([assertion(valid_until=NOW + timedelta(seconds=25))])
    assert m.coverage == pytest.approx(0.25)


def test_robust_advantage_and_average_tradeoff():
    first = summarize([Atom(400, 1, 1, 1), Atom(100, 1, 1, 0)], POLICY)
    second = summarize([Atom(300, 1, 1, 1), Atom(250, 1, 1, 0.5)], POLICY)
    assert second.score == pytest.approx(425 / 550)
    assert decide([first, second], [(), ()], POLICY)[:2] == (
        "better_supported_illumination_route",
        1,
    )
    assert (
        decide([first, second], [(), ()], Policy(mean_tolerance=0))[0]
        == "unranked_evidence_comparison"
    )
    partial = summarize([Atom(90, 1, 1, 1), Atom(10), Atom(100, 1, 1, 1)], POLICY)
    complete = summarize([Atom(200, 1, 1, 1)], POLICY)
    assert not gate(partial, 200, POLICY)
    assert decide([partial, complete], [(), ()], POLICY)[1] is None


def test_registry_adapter(tmp_path):
    reg = tmp_path / "sections.json"
    reg.write_text(
        json.dumps(
            {
                "survey_id": "test",
                "snapshot_sha256": VERSION,
                "features": [
                    {
                        "properties": {
                            "section_id": "ONE",
                            "length_m": 100,
                            "links": [
                                {"segment_id": "fixture:0", "way_id": 1, "start_m": 100, "end_m": 0}
                            ],
                        }
                    }
                ],
            }
        )
    )
    path = tmp_path / "private.csv"
    with path.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerow(
            dict(
                survey_id="test",
                section_id="ONE",
                observed_at=NOW.isoformat(),
                scenario="evening",
                side="left",
                from_m=0,
                to_m=50,
                lighting="absent",
                uncertainty="clear",
                source="direct_field",
            )
        )
    rows = list(field_assertions(path, reg, VERSION, NOW))
    light = rows[0]
    assert (light.start_m, light.end_m, light.side, light.value, light.dark_verified) == (
        50,
        100,
        "right",
        "absent",
        False,
    )
    with pytest.raises(ValueError, match="fingerprint"):
        list(field_assertions(path, reg, "other-network", NOW))


def diamond():
    net = fixture_network(
        {1: (0, 0), 2: (100, 0), 3: (200, 0), 4: (100, 55)},
        [(1, 2, True), (2, 3, True), (1, 4, True), (4, 3, True)],
    )
    net.graph.graph["snapshot_sha256"] = VERSION
    for u, v, key, data in net.graph.edges(keys=True, data=True):
        data["highway"] = "primary" if key in {"fixture:2", "fixture:3"} else "residential"
    req = Request(coords(net, 0, 0), coords(net, 200, 0), NOW)
    return net, req


def test_bounded_pool_public_separation_and_preferences():
    net, req = diamond()
    index = EvidenceIndex(VERSION)
    engine = ComparisonEngine(net, index)
    r = engine.compare(replace(req, preference="main_road"))
    assert r.state == "insufficient_evidence" and r.preference_route == r.routes[1].route_id
    assert [x.main_road_share for x in r.routes] == [0, 1]
    assert r.routes[0].distance_m == pytest.approx(
        net.compare(req.origin, req.destination).routes[0].length_m
    )
    assert (
        engine.compare(replace(req, preference="fewest_turns")).preference_route
        == r.routes[0].route_id
    )
    assert engine.compare(replace(req, candidate_limit=1)).search_stop == "candidate_limit"
    assert engine.compare(replace(req, detour_limit=0.1)).state == "shortest_only"
    assert engine.compare(replace(req, destination=req.origin)).state == "already_at_destination"
    rows = [
        assertion(k, "absent" if k == "fixture:0" else "continuous", b=line.length)
        for k, line in net.lines.items()
    ]
    fixture = EvidenceIndex(VERSION, rows)
    with pytest.raises(ValueError, match="Simulated"):
        ComparisonEngine(net, fixture)
    scored = _evaluate(net, fixture, None, ("simulated",), req, POLICY)
    assert scored.illumination_winner == scored.routes[1].route_id
    assert scored.state == "better_supported_illumination_route"


def test_verified_partial_closure_and_conservative_exclusions():
    net, req = diamond()
    r = assertion(
        value="blocked",
        a=40,
        b=70,
        indicator="access",
        mode="any",
        valid_until=NOW + timedelta(days=1),
    )

    def test_walk(row, request=req):
        return _evaluate(net, EvidenceIndex(VERSION, [row]), None, ("simulated",), request, POLICY)

    out = test_walk(r)
    assert out.routes[0].distance_m > 200 and "confirmed_closure" in out.reasons
    assert test_walk(r, replace(req, destination=coords(net, 30, 0))).routes[
        0
    ].distance_m == pytest.approx(30, abs=0.001)
    out = test_walk(replace(r, side="left"))
    assert out.routes[0].distance_m == pytest.approx(200) and "unresolved_access" in out.reasons
    out = test_walk(replace(r, valid_from=NOW + timedelta(seconds=10)))
    assert "conservative_time_exclusion" in out.reasons
    out = test_walk(r, replace(req, origin=coords(net, 50, 0)))
    assert out.state == "no_feasible_mapped_route"
