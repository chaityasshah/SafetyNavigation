"""Freeze and evaluate public, previously unused expanded Vesu routes offline."""

import argparse
import cProfile
import json
import random
from collections import Counter
from datetime import datetime
from hashlib import sha256
from math import ceil, isclose
from pathlib import Path
from time import perf_counter
from unittest.mock import patch

import networkx as nx
import numpy as np
import shapely
from shapely.geometry import Point, shape
from shapely.ops import substring

from safetynavigation import comparison
from safetynavigation.api.config import Settings
from safetynavigation.api.pilots import load_runtime
from safetynavigation.api.routes import POLICY
from safetynavigation.expanded_properties import HOUSING
from safetynavigation.mapped_context import FRONTAGE_CATEGORIES
from safetynavigation.stage_c_benchmark import PAIRS

AREA = "vesu-expanded"
STAMP = "2026-11-30T23:00:00+05:30"
CAPS = (10, 20, 30)
BANDS = ((400, 1200), (1200, 2600), (2600, 4600))
SEED = 611049
FIXTURE = Path("config/benchmarks/vesu-stage-f.json")
OUT = Path("outputs/stage-f")
ARCHIVE = Path("outputs/foursquare-integration/stage-d.json")
RESERVED = Path("config/benchmarks/vesu-heldout-junctions.json")
CLASSES = {"primary", "secondary", "tertiary", "trunk"}
EPS = 1e-7


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")


def load():
    runtime = load_runtime(Settings(include_expanded=True))
    router = runtime.service.areas[AREA]
    return runtime, router, router.engine.network


def sources(runtime, network):
    places = runtime.expanded_map.places
    venues = [
        Point(network.project(*p.geometry.coordinates))
        for p in places
        if p.properties.name and p.properties.category in FRONTAGE_CATEGORIES
    ]
    records = sorted(
        (
            p.properties.entity_id,
            p.properties.name or "",
            p.properties.category,
            list(p.geometry.coordinates),
            p.properties.hours_state,
            p.properties.address or "",
            tuple(sorted(p.properties.aliases)),
        )
        for p in places
    )
    summed = {
        "named_count": sum(bool(p.properties.name) for p in places),
        "venue_count": len(venues),
        "inventory_sha256": sha256(json.dumps(records, ensure_ascii=True).encode()).hexdigest(),
        "files": {
            str(path).replace("\\", "/"): sha256(path.read_bytes()).hexdigest()
            for path in sorted(Path("data/vesu-expanded/processed").glob("*.parquet"))
            if not path.name.startswith("environment-")
        },
    }
    assert summed["named_count"] == 5483, summed
    return summed, venues


def freeze(runtime, router, network, provenance, venues):
    rng = random.Random(SEED)
    reserve = read(RESERVED)
    assert reserve["graph_sha256"] == network.graph.graph["snapshot_sha256"]
    archive = read(ARCHIVE)["pairs"]
    assert len(archive) == 66
    excluded_nodes = {pair[k] for pair in archive for k in ("origin", "destination")}
    excluded_points = shapely.STRtree(
        [Point(network.project(*xy)) for pair in PAIRS for xy in pair]
    )
    zones = ("west", "east", "cross")
    centre = Point(network.project(72.7697, 21.1456))
    footprint = router.engine.context.footprint
    legacy = runtime.service.areas["vesu"].boundary
    scc = max(nx.strongly_connected_components(network.graph), key=len)
    xy = {n: (d["x"], d["y"]) for n, d in network.graph.nodes(data=True) if n in scc}
    nodes = [
        n
        for n in sorted(xy)
        if n not in excluded_nodes
        and footprint.covers(Point(xy[n]))
        and not legacy.covers(Point(network.unproject(*xy[n])))
        and not len(excluded_points.query(Point(xy[n]), predicate="dwithin", distance=70))
    ]
    nodeset = set(nodes)
    used = set()
    pairs = []
    venue_tree = shapely.STRtree(venues)
    places = runtime.expanded_map.places
    home = shapely.STRtree(
        [
            Point(network.project(*p.geometry.coordinates))
            for p in places
            if p.properties.name and p.properties.category in HOUSING
        ]
    )
    commercial = shapely.STRtree(venues)
    density_counts = np.bincount(
        venue_tree.query([Point(xy[n]) for n in nodes], predicate="dwithin", distance=150)[0],
        minlength=len(nodes),
    )
    density = dict(zip(nodes, density_counts.tolist(), strict=True))
    dense = int(np.percentile(density_counts, 75))

    def from_area(n):
        return "west" if xy[n][0] < centre.x else "east"

    def direction(a, b):
        return from_area(a) if from_area(a) == from_area(b) else "cross"

    def distance(a, b):
        return Point(xy[a]).distance(Point(xy[b]))

    def add(a, b, band, group):
        assert a in nodeset and b in nodeset and a != b and not (used & {a, b})
        assert band[0] <= distance(a, b) < band[1]
        used.update((a, b))
        pairs.append(
            {
                "id": f"F{len(pairs) + 1:03}",
                "group": group,
                "zone": direction(a, b),
                "band": list(band),
                "air_m": round(distance(a, b), 3),
                "nodes": [a, b],
                "positions": [list(network.unproject(*xy[n])) for n in (a, b)],
                "venue_count_150m": [density[a], density[b]],
            }
        )

    for pair in reserve["pairs"]:
        add(
            pair["origin_osm_node"], pair["destination_osm_node"], pair["aerial_band_m"], "reserved"
        )

    # Four independent picks per geographic/length cell for each mapping-density regime.
    sparse_pool = [n for n in nodes if density[n] == 0]
    dense_pool = [n for n in nodes if density[n] >= max(dense, 1)]
    for label, pool in (("sparse_endpoint", sparse_pool), ("dense_endpoint", dense_pool)):
        for zone in zones:
            for band in BANDS:
                for _ in range(4):
                    for _ in range(400_000):
                        a, b = rng.choice(pool), rng.choice(nodes)
                        if (
                            a not in used
                            and b not in used
                            and direction(a, b) == zone
                            and band[0] <= distance(a, b) < band[1]
                        ):
                            add(a, b, band, label)
                            break
                    else:
                        raise ValueError(f"No eligible stratum {label}, {zone}, {band}")
    homes = [n for n in nodes if len(home.query(Point(xy[n]), predicate="dwithin", distance=85))]
    shops = [
        n for n in nodes if len(commercial.query(Point(xy[n]), predicate="dwithin", distance=45))
    ]
    for zone in zones:
        for band in BANDS:
            for _ in range(2):
                for _ in range(400_000):
                    a, b = rng.choice(homes), rng.choice(shops)
                    if (
                        a not in used
                        and b not in used
                        and direction(a, b) == zone
                        and band[0] <= distance(a, b) < band[1]
                    ):
                        add(a, b, band, "residential_to_commercial")
                        break
                else:
                    raise ValueError(
                        f"No eligible residential-to-commercial stratum {zone}, {band}"
                    )
    return {
        "inventory": {**provenance, "archive_sha256": sha256(ARCHIVE.read_bytes()).hexdigest()},
        "graph_sha256": reserve["graph_sha256"],
        "seed": SEED,
        "dense_endpoint_min_150m": max(dense, 1),
        "pairs": pairs,
    }


def reference_route(route, network, footprint, tree):
    """Rebuild ordered traversals independently of the cached mapped-context measure."""
    travelled, known, major = 0.0, 0.0, 0.0
    points, widths = [], []
    for edge in route.uses:
        piece = substring(network.lines[edge.segment_id], edge.start_m, edge.end_m)
        length = piece.length
        travelled += length
        highway = network.graph.edges[edge.u, edge.v, edge.key]["highway"]
        known += length if highway else 0
        major += length if highway in CLASSES else 0
        local = np.arange(ceil(length / 10)) * 10
        width = np.minimum(10, length - local)
        points.extend(shapely.line_interpolate_point(piece, local + width / 2))
        widths.extend(width)
    width = np.asarray(widths)
    inside = shapely.covers(footprint, points)
    indices, distances = tree.query_nearest(points, all_matches=False, return_distance=True)
    nearest = np.empty(len(points))
    nearest[indices[0]] = distances
    footprint_share = float(np.sum(width[inside]) / travelled)
    assert len(nearest) == len(width)
    assert abs(route.geometry.length - travelled) < 0.001
    assert abs(route.length_m - travelled) < 0.001
    mapped = {}
    for radius in (20, 35, 50):
        hits = nearest <= radius + EPS
        gap = longest = 0.0
        for w, have_place in zip(width, hits, strict=True):
            gap = 0.0 if have_place else gap + w
            longest = max(gap, longest)
        mapped[radius] = (
            (float(np.sum(width[hits]) / travelled), float(longest))
            if footprint_share >= 1 - EPS
            else (None, None)
        )
    return (
        travelled,
        major / travelled if isclose(known, travelled, abs_tol=1e-6) else None,
        footprint_share,
        mapped,
    )


def independent_overlap(a, b, radius=12):
    shared = 0.0
    first = {}
    for edge in a.uses:
        first.setdefault(edge.segment_id, []).append(sorted((edge.start_m, edge.end_m)))
    for edge in b.uses:
        lo, hi = sorted((edge.start_m, edge.end_m))
        for left, right in first.get(edge.segment_id, []):
            shared += max(0.0, min(hi, right) - max(lo, left))
    length = min(a.geometry.length, b.geometry.length)
    geometric = min(
        a.geometry.intersection(b.geometry.buffer(radius)).length,
        b.geometry.intersection(a.geometry.buffer(radius)).length,
    )
    return min(1, shared / length), min(1, geometric / length)


def choice(vectors, minimum):
    if vectors[0] is None:
        return None
    base = vectors[0]
    frontier = []
    for i, v in enumerate(vectors[1:], 1):
        if v is None or max(v[1] - base[1], v[2] - base[2]) < minimum - EPS:
            continue

        def dominates(other):
            deltas = (v[0] - other[0], other[1] - v[1], other[2] - v[2])
            return all(x >= -EPS for x in deltas) and any(x > EPS for x in deltas)

        if not any(dominates(other) for other in vectors if other is not None):
            frontier.append(i)
    return frontier


def route_key(route, version):
    return "walk-" + sha256(repr((version, route.uses)).encode()).hexdigest()[:16]


def request_for(runtime, positions, cap):
    return runtime.service.request(
        *map(tuple, positions),
        datetime.fromisoformat(STAMP),
        search_strategy="penalty",
        detour_limit=cap / 100,
        automatic_options=True,
        contextual_options=True,
    )


def timed(runtime, router, req):
    recorded = []
    search = comparison.search

    def intercept(*args, **kwargs):
        start = perf_counter()
        found = search(*args, **kwargs)
        recorded.append((found, 1000 * (perf_counter() - start)))
        return found

    with patch.object(comparison, "search", intercept):
        start = perf_counter()
        result = router.compare(req, POLICY)
        total = 1000 * (perf_counter() - start)
    [(found, search_ms)] = recorded
    return result, found, total, search_ms


def run(runtime, router, network, dataset, venues):
    tree = shapely.STRtree(venues)
    footprint = router.engine.context.footprint
    assert not router.engine.evidence.by_segment  # Independent simple graph is equivalent here.
    # A separately constructed ordinary node graph, retaining minimum parallel edge distance.
    oracle = nx.DiGraph()
    for u, v, edge in network.graph.edges(data=True):
        current = oracle.get_edge_data(u, v, {}).get("weight", float("inf"))
        if edge["geometry"].length < current:
            oracle.add_edge(u, v, weight=edge["geometry"].length)
    walk_version = dataset["graph_sha256"]
    rows, profiles = [], {}
    for pair in dataset["pairs"]:
        exact = nx.dijkstra_path_length(oracle, *pair["nodes"])
        for cap in CAPS:
            req = request_for(runtime, pair["positions"], cap)
            body, search, elapsed, search_ms = timed(runtime, router, req)
            assert [search.origin_snap.node, search.destination_snap.node] == pair["nodes"], pair[
                "id"
            ]
            routes = search.routes
            keys = [route_key(r, walk_version) for r in routes]
            assert abs(body.routes[0].distance_m - exact) < 1e-5
            assert body.illumination_winner is None
            assert all(r.illumination.score is None for r in body.routes)
            context = next(
                (r for r in body.routes if "contextual" in body.option_labels.get(r.route_id, ())),
                None,
            )
            assert bool(context) == (body.context_status == "offered")
            measures = [reference_route(r, network, footprint, tree) for r in routes]
            overlaps = [(1, 1)] + [independent_overlap(routes[0], r) for r in routes[1:]]
            assert all(max(pair_overlap) <= 0.70 + EPS for pair_overlap in overlaps[1:])
            assert all(m[0] <= exact * (1 + cap / 100) + 1e-5 for m in measures)
            vectors = {
                radius: [
                    (m[0], m[1], m[3][radius][0])
                    if m[1] is not None and m[3][radius][0] is not None
                    else None
                    for m in measures
                ]
                for radius in (20, 35, 50)
            }
            frontier = choice(vectors[35], 0.10)
            chosen = keys.index(context.route_id) if context else None
            if chosen is not None:
                assert chosen in frontier
                assert measures[chosen][0] <= min(measures[i][0] for i in frontier) + 1e-5
            else:
                assert not frontier
            for result in body.routes:
                i = keys.index(result.route_id)
                length, road, support, venue = measures[i]
                projected = shapely.transform(
                    shape(result.geometry), network.project, interleaved=False
                )
                assert abs(projected.length - result.distance_m) < 0.001
                assert abs(length - result.distance_m) < 0.001
                assert abs(length / (req.speed_mps * 60) - result.duration_min) < 1e-5
                assert close(road, result.main_road_share)
                assert close(support, result.mapped_context.footprint_share)
                assert close(venue[35][0], result.mapped_context.establishment_share)
                assert close(venue[35][1], result.mapped_context.longest_mapped_gap_m, 0.002)
                assert all(
                    close(x, y, 0.00001)
                    for x, y in zip(
                        overlaps[i],
                        (result.physical_overlap, result.near_parallel_overlap),
                        strict=True,
                    )
                )
            sensitivity = {}
            for radius, threshold in ((20, 0.10), (35, 0.05), (35, 0.10), (35, 0.15), (50, 0.10)):
                options = choice(vectors[radius], threshold)
                selected = min(
                    options or (),
                    key=lambda i: (measures[i][0], comparison.physical_sequence(routes[i].uses)),
                    default=None,
                )
                sensitivity[f"{radius}m/{round(threshold * 100)}pp"] = {
                    "offered": selected is not None,
                    "same": selected == chosen,
                }
            row = {
                "id": pair["id"],
                "zone": pair["zone"],
                "group": pair["group"],
                "cap": cap,
                "fastest_m": exact,
                "fastest_road": measures[0][1],
                "fastest_venue": measures[0][3][35][0],
                "context_status": body.context_status,
                "route_ids": keys,
                "shown": list(body.option_labels),
                "examined": search.examined,
                "comparable": sum(v is not None for v in vectors[35]),
                "ms": elapsed,
                "search_ms": search_ms,
                "sensitivity": sensitivity,
            }
            if chosen is not None:
                alt = measures[chosen]
                row.update(
                    {
                        "extra_m": alt[0] - exact,
                        "extra_min": (alt[0] - exact) / (req.speed_mps * 60),
                        "detour_pct": 100 * (alt[0] / exact - 1),
                        "road_pp": 100 * (alt[1] - measures[0][1]),
                        "venue_pp": 100 * (alt[3][35][0] - measures[0][3][35][0]),
                        "physical_overlap": overlaps[chosen][0],
                        "geometric_overlap": overlaps[chosen][1],
                    }
                )
            rows.append(row)
        if len(rows) % 36 == 0:
            print(f"Verified {len(rows)} comparisons", flush=True)
            write(OUT / "progress.json", rows)
    for label, candidates in (
        ("short", sorted([r for r in rows if r["cap"] == 30], key=lambda r: r["fastest_m"])),
        ("tail", sorted([r for r in rows if r["cap"] == 30], key=lambda r: r["ms"])),
    ):
        probe = candidates[0 if label == "short" else -1]
        pair = next(p for p in dataset["pairs"] if p["id"] == probe["id"])
        req = request_for(runtime, pair["positions"], 30)
        profile = cProfile.Profile()
        repeated = profile.runcall(router.compare, req, POLICY)
        assert list(repeated.option_labels) == probe["shown"]
        profile.dump_stats(str(OUT / f"{label}.prof"))
        profiles[label] = probe["id"]
    return {"startup_s": runtime.startup_seconds, "profiles": profiles, "rows": rows}


def close(a, b, tolerance=1e-6):
    return a is b if a is None or b is None else abs(a - b) < tolerance


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--freeze", action="store_true")
    parser.add_argument("--evaluate", action="store_true")
    args = parser.parse_args()
    if not args.freeze and not args.evaluate:
        parser.error("Specify --freeze or --evaluate")
    runtime, router, network = load()
    provenance, venues = sources(runtime, network)
    if args.freeze:
        if FIXTURE.exists():
            raise FileExistsError("The independent sample is already frozen")
        frozen = freeze(runtime, router, network, provenance, venues)
        write(FIXTURE, frozen)
        print(Counter((p["zone"], p["group"]) for p in frozen["pairs"]), flush=True)
    if args.evaluate:
        dataset = read(FIXTURE)
        saved_inventory = {k: v for k, v in dataset["inventory"].items() if k != "archive_sha256"}
        assert saved_inventory == provenance
        write(OUT / "evaluation.json", run(runtime, router, network, dataset, venues))


if __name__ == "__main__":
    main()
