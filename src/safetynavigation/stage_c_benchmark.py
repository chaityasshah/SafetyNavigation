"""Replay public map, search and route workloads against a local expanded API."""

import argparse
import gzip
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import perf_counter
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import numpy as np

from safetynavigation.enrichment_sources import write_json

# Fixed public test points around the Vesu road grid, with different journey lengths.
PAIRS = [
    ([72.77386218, 21.14897116], [72.77036640, 21.14549022]),
    ([72.7754837, 21.1491857], [72.7785817, 21.1503054]),
    ([72.7740321, 21.1489896], [72.7912645, 21.1613262]),
    ([72.7469177, 21.1453454], [72.7967296, 21.1523219]),
]
VIEWS = [
    ("overview", [72.71, 21.09, 72.83, 21.21], 12),
    ("neighbourhood", [72.761, 21.137, 72.785, 21.155], 15),
    ("street", [72.771, 21.145, 72.778, 21.152], 17),
]


def request(base, path, data=None):
    req = Request(
        base + path,
        data=json.dumps(data).encode() if data else None,
        headers={"Accept-Encoding": "gzip", "Content-Type": "application/json"},
    )
    start = perf_counter()
    try:
        response = urlopen(req, timeout=120)
    except HTTPError as exc:
        response = exc
    with response:
        encoded = response.read()
        elapsed = round((perf_counter() - start) * 1000, 2)
        raw = (
            gzip.decompress(encoded)
            if response.headers.get("Content-Encoding") == "gzip"
            else encoded
        )
        content = json.loads(raw)
        return {
            "status": response.status,
            "ms": elapsed,
            "transfer_bytes": len(encoded),
            "decoded_bytes": len(raw),
        }, content


def summary(samples):
    times = [item["ms"] for item in samples]
    return {
        "median_ms": round(float(np.median(times)), 2),
        "p95_ms": round(float(np.percentile(times, 95)), 2),
        "samples": samples,
    }


def run(base):
    area = "/api/v1/areas/vesu-expanded"
    _, health = request(base, "/api/v1/health")
    if "vesu-expanded" not in health.get("ready_areas", []):
        raise RuntimeError("Expanded pilot is not ready")
    views = {}
    for name, bbox, zoom in VIEWS:
        path = area + "/viewport?" + urlencode({"bbox": ",".join(map(str, bbox)), "zoom": zoom})
        _, data = request(base, path)  # Warm the optional footprint index.
        if "map" not in data:
            raise RuntimeError(f"Viewport unavailable: {data['error']['code']}")
        measurements = [request(base, path)[0] for _ in range(5)]
        views[name] = {
            **summary(measurements),
            "streets": len(data["map"]["streets"]["features"]),
            "buildings": len((data["map"]["buildings"] or {"features": []})["features"]),
            "places": len(data["places"]["features"]),
            "truncated": data["truncated"],
        }
    searches = summary(
        [
            request(base, area + "/place-search", {"query": query})[0]
            for query in ("Reliance", "Jash", "Hospital", "residency", "Reliace")
            for _ in range(2)
        ]
    )

    def route(index):
        origin, destination = PAIRS[index]
        sample, body = request(
            base,
            "/api/v1/routes/compare",
            {
                "area_id": "vesu-expanded",
                "origin": origin,
                "destination": destination,
                "scenario": "late_night",
                "departure": "2026-11-30T23:00:00+05:30",
                "max_detour_pct": 30,
                "automatic_options": True,
            },
        )
        routes = body.get("routes", [])
        return {
            **sample,
            "pair": index + 1,
            "distance_m": routes[0]["distance_m"] if routes else None,
            "illumination_scores": [route["illumination"]["score"] for route in routes],
            "outcome": body.get("state") or body["error"]["code"],
        }

    serial = summary([route(index) for _ in range(2) for index in range(len(PAIRS))])
    with ThreadPoolExecutor(max_workers=2) as pool:
        concurrent = summary(list(pool.map(route, range(len(PAIRS)))))
    return {
        "backend_startup_s": health["startup_seconds"],
        "viewports": views,
        "search": searches,
        "serial_routes": serial,
        "two_concurrent_routes": concurrent,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default="http://127.0.0.1:8007")
    parser.add_argument("--output", type=Path, default=Path("outputs/stage-c-api.json"))
    args = parser.parse_args()
    write_json(args.output, run(args.base))
