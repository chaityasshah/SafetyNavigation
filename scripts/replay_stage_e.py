"""Replay approved public-junction pairs against the loopback Stage E API."""

import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit

import numpy as np
from shapely import transform
from shapely.geometry import shape

from safetynavigation.enrichment_sources import write_json
from safetynavigation.mapped_context import experimental_value
from safetynavigation.osm_features import PROJECT
from safetynavigation.stage_c_benchmark import request

CAPS = (10, 20, 30)


def found_context(body):
    return next(
        (r for r in body["routes"] if "contextual" in body["option_labels"].get(r["route_id"], ())),
        None,
    )


def matches_saved(chosen, saved):
    if chosen is None or saved is None:
        return chosen is None and saved is None
    return (
        abs(chosen["distance_m"] - saved["length_m"]) < 1e-5
        and abs(chosen["main_road_share"] - saved["main_road_share"]) < 1e-6
        and abs(
            chosen["mapped_context"]["establishment_share"]
            - saved["profiles"]["observed"]["low"][0]
        )
        < 1e-6
    )


def run(base_url, rows, review):
    url = urlsplit(base_url)
    if url.scheme != "http" or url.hostname not in {"127.0.0.1", "localhost", "::1"}:
        raise ValueError("Replay endpoints only over the local preview")
    path = "/api/v1/routes/compare"
    output = []
    for i, pair in enumerate(rows, 1):
        for cap in CAPS:
            payload = {
                "area_id": "vesu-expanded",
                "origin": pair["positions"][0],
                "destination": pair["positions"][1],
                "scenario": "late_night",
                "departure": "2026-11-30T23:00:00+05:30",
                "max_detour_pct": cap,
                "automatic_options": True,
            }
            time, body = request(base_url, path, payload)
            if time["status"] != 200:
                raise ValueError(f"Route comparison {i} at {cap}% returned {time['status']}")
            routes = body["routes"]
            fastest = routes[0]
            assert abs(fastest["distance_m"] - pair["graph_distance_m"]) < 1e-5
            assert all(r["illumination"]["score"] is None for r in routes)
            for r in routes:
                geom = transform(shape(r["geometry"]), PROJECT, interleaved=False)
                assert abs(geom.length - r["distance_m"]) < 0.01
                assert r["detour_pct"] <= cap + 1e-6
            winner = found_context(body)
            assert (
                sum("contextual" in body["option_labels"].get(r["route_id"], ()) for r in routes)
                <= 1
            )
            assert bool(winner) == (body["context_status"] == "offered")
            changes = {}
            if winner:
                assert (
                    max(winner["physical_overlap"], winner["near_parallel_overlap"]) <= 0.7 + 1e-7
                )
                r0, f0 = (
                    fastest["main_road_share"],
                    fastest["mapped_context"]["establishment_share"],
                )
                r, f = winner["main_road_share"], winner["mapped_context"]["establishment_share"]
                assert max(r - r0, f - f0) >= 0.10 - 1e-7
                changes = {
                    "extra_m": winner["distance_m"] - fastest["distance_m"],
                    "detour_pct": winner["detour_pct"],
                    "road_share_change": r - r0,
                    "venue_share_change": f - f0,
                    "experimental_change": (experimental_value(r, f) - experimental_value(r0, f0)),
                    "fastest_road": r0,
                    "alternative_road": r,
                    "fastest_frontage": f0,
                    "alternative_frontage": f,
                    "fastest_gap_m": fastest["mapped_context"]["longest_mapped_gap_m"],
                    "alternative_gap_m": winner["mapped_context"]["longest_mapped_gap_m"],
                }
            expected = review[str(i)][str(cap)]["policies"]["0.1"]["pareto"]
            archived = pair["routes"][expected] if expected else None
            output.append(
                {
                    "pair": i,
                    "zone": pair["zone"],
                    "split": pair["split"],
                    "cap": cap,
                    "archived_offered": bool(expected),
                    "offered": bool(winner),
                    "same_archived_metrics": matches_saved(winner, archived),
                    "status": body["context_status"],
                    "ms": time["ms"],
                    "fastest_m": fastest["distance_m"],
                    "candidates_examined": body["candidates_examined"],
                    **changes,
                }
            )
        if i % 12 == 0:
            print(f"Replayed {i}/{len(rows)} pairs", flush=True)

    def compare_again(args):
        pair, scenario, stamp = args
        return request(
            base_url,
            path,
            {
                "area_id": "vesu-expanded",
                "origin": pair["positions"][0],
                "destination": pair["positions"][1],
                "scenario": scenario,
                "departure": stamp,
                "max_detour_pct": 30,
                "automatic_options": True,
            },
        )

    checks = [
        (rows[23], "evening", "2026-11-30T20:00:00+05:30"),
        (rows[23], "late_night", "2026-11-30T23:00:00+05:30"),
    ]
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(compare_again, checks))
    assert all(status["status"] == 200 for status, _ in results)
    bodies = [body for _, body in results]
    assert bodies[0]["option_labels"] == bodies[1]["option_labels"]
    assert [r["mapped_context"] for r in bodies[0]["routes"]] == [
        r["mapped_context"] for r in bodies[1]["routes"]
    ]
    return {
        "rows": output,
        "median_ms": float(np.median([r["ms"] for r in output])),
        "p95_ms": float(np.percentile([r["ms"] for r in output], 95)),
        "concurrent_ms": [status["ms"] for status, _ in results],
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--base", default="http://127.0.0.1:8013")
    p.add_argument(
        "--archive", type=Path, default=Path("outputs/foursquare-integration/stage-d.json")
    )
    p.add_argument("--review", type=Path, default=Path("outputs/stage-d-acceptance/review.json"))
    p.add_argument("--out", type=Path, default=Path("outputs/stage-e/replay.json"))
    a = p.parse_args()
    archive = json.loads(a.archive.read_text(encoding="utf-8"))
    review = json.loads(a.review.read_text(encoding="utf-8"))
    if archive["input_sha256"] != review["input_hashes"]:
        raise ValueError("Stage D archive and review are different snapshots")
    a.out.parent.mkdir(parents=True, exist_ok=True)
    write_json(a.out, run(a.base, archive["pairs"], review["pair_cases"]))


if __name__ == "__main__":
    main()
