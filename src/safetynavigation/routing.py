"""Offline distance routing over the audited pedestrian network."""

import argparse
import json
from dataclasses import asdict, dataclass
from functools import cached_property
from itertools import islice, pairwise
from math import isclose, isfinite
from pathlib import Path

import geopandas as gpd
import networkx as nx
import osmnx as ox
from pyproj import Transformer
from shapely import STRtree, transform
from shapely.geometry import LineString, Point, mapping
from shapely.ops import substring

from safetynavigation.indexed_search import IndexedTopology
from safetynavigation.osm_features import WGS84

EPSILON = 1e-6
NOTICE = "Mapped walking routes. Pedestrian access and conditions are not field-verified."


class RouteError(ValueError):
    """An invalid coordinate, snap or unreachable route."""


@dataclass(frozen=True)
class Snap:
    node: int | str
    segment_id: str
    offset_m: float
    distance_m: float
    point: Point


@dataclass(frozen=True)
class SegmentUse:
    u: int
    v: int
    key: str
    segment_id: str
    way_id: int
    start_m: float
    end_m: float

    @property
    def length_m(self):
        return abs(self.end_m - self.start_m)


@dataclass(frozen=True)
class Route:
    uses: tuple[SegmentUse, ...]
    geometry: LineString | Point

    @property
    def length_m(self):
        return sum(use.length_m for use in self.uses)


@dataclass(frozen=True)
class Comparison:
    origin: Snap
    destination: Snap
    routes: tuple[Route, ...]
    candidates_examined: int


def physical_overlap(a, b):
    """Shared canonical segment intervals divided by the shorter route distance."""
    intervals = {}
    for use in a.uses:
        intervals.setdefault(use.segment_id, []).append(sorted((use.start_m, use.end_m)))
    shared = 0.0
    for use in b.uses:
        lo, hi = sorted((use.start_m, use.end_m))
        for other_lo, other_hi in intervals.get(use.segment_id, []):
            shared += max(0, min(hi, other_hi) - max(lo, other_lo))
    shortest = min(a.length_m, b.length_m)
    return min(1.0, shared / shortest) if shortest else 1.0


def nearby_overlap(a, b, tolerance_m=12):
    """Screen near-duplicate routes which use parallel mapped lines on the same street."""
    shortest = min(a.length_m, b.length_m)
    if not shortest:
        return 1.0
    shared = min(
        a.geometry.intersection(b.geometry.buffer(tolerance_m)).length,
        b.geometry.intersection(a.geometry.buffer(tolerance_m)).length,
    )
    return min(1.0, shared / shortest)


class WalkingNetwork:
    def __init__(self, graph):
        self.graph = graph
        self.project = Transformer.from_crs(WGS84, graph.graph["crs"], always_xy=True).transform
        self.unproject = Transformer.from_crs(graph.graph["crs"], WGS84, always_xy=True).transform
        self.lines = {}
        self.endpoints = {}
        self.arcs = {}
        for u, v, key, edge in sorted(graph.edges(keys=True, data=True)):
            segment = edge["segment_id"]
            line = edge["geometry"]
            if line.length <= 0 or not isclose(line.length, edge["length"], abs_tol=EPSILON):
                raise ValueError(f"Invalid length for processed edge {key}")
            forward = graph.nodes[u]["osm_id"] == edge["from_osm"]
            canonical = line if forward else line.reverse()
            endpoints = (u, v) if forward else (v, u)
            if segment in self.lines and (
                endpoints != self.endpoints[segment]
                or not self.lines[segment].equals_exact(canonical, EPSILON)
            ):
                raise ValueError(f"Inconsistent geometry for physical segment {segment}")
            self.lines[segment] = canonical
            self.endpoints[segment] = endpoints
            start, end = (0.0, line.length) if forward else (line.length, 0.0)
            self.arcs[u, v, key] = SegmentUse(u, v, key, segment, edge["way_id"], start, end)
        if not self.lines:
            raise ValueError("Processed walking network has no edges")
        self.segment_ids = list(self.lines)
        self.index = STRtree(list(self.lines.values()))

    @classmethod
    def load(cls, directory):
        nodes = gpd.read_parquet(directory / "nodes.parquet")
        edges = gpd.read_parquet(directory / "edges.parquet")
        if nodes.crs != edges.crs or not edges.crs or not edges.crs.is_projected:
            raise ValueError("Processed network must use a common projected CRS in metres")
        if any(axis.unit_name != "metre" for axis in edges.crs.axis_info):
            raise ValueError("Processed network CRS must use metres")
        graph = ox.convert.graph_from_gdfs(nodes, edges, graph_attrs={"crs": edges.crs})
        return cls(graph)

    def snap(self, lon_lat, max_distance_m=60):
        lon, lat = lon_lat
        if not (isfinite(lon) and isfinite(lat) and -180 <= lon <= 180 and -90 <= lat <= 90):
            raise RouteError("Use valid WGS84 longitude and latitude")
        if not isfinite(max_distance_m) or max_distance_m <= 0:
            raise RouteError("Snap distance must be positive and finite")
        projected = self.project(lon, lat)
        if not all(isfinite(value) for value in projected):
            raise RouteError("Coordinates cannot be projected into the pilot CRS")
        point = Point(projected)
        indices = self.index.query_nearest(point, max_distance=max_distance_m)
        matches = {}
        for index in sorted(indices):
            segment = self.segment_ids[index]
            line = self.lines[segment]
            offset = line.project(point)
            u, v = self.endpoints[segment]
            if offset <= EPSILON:
                node, offset = u, 0.0
            elif line.length - offset <= EPSILON:
                node, offset = v, line.length
            else:
                node = f"{segment}@{offset:.6f}"
            snapped = line.interpolate(offset)
            matches[node] = Snap(node, segment, offset, point.distance(snapped), snapped)
        if not matches:
            raise RouteError("No mapped walking edge within the snap limit")
        if len(matches) > 1:
            raise RouteError("Ambiguous snap to multiple disconnected edge positions")
        return next(iter(matches.values()))

    def geometry_for(self, use):
        return substring(self.lines[use.segment_id], use.start_m, use.end_m)

    def _expanded_graph(self, snaps, *, restriction_offsets=None):
        splits = {}
        for snap in snaps:
            if isinstance(snap.node, str):
                splits.setdefault(snap.segment_id, {})[snap.node] = snap.offset_m
        for segment, offsets in (restriction_offsets or {}).items():
            positions = splits.setdefault(segment, {})
            length = self.lines[segment].length
            snapped_offsets = set(positions.values())
            for offset in sorted(offsets):
                if EPSILON < offset < length - EPSILON and offset not in snapped_offsets:
                    positions[("restriction", segment, offset)] = offset
        expanded = nx.DiGraph()
        expanded.add_nodes_from(snap.node for snap in snaps)
        for arc in self.arcs.values():
            positions = splits.get(arc.segment_id)
            if positions or arc.u == arc.v:
                offsets = {arc.u: arc.start_m, arc.v: arc.end_m}
                offsets.update(positions or {})
                ordered = sorted(offsets, key=offsets.get, reverse=arc.start_m > arc.end_m)
                traversals = (
                    (
                        a,
                        b,
                        SegmentUse(
                            arc.u,
                            arc.v,
                            arc.key,
                            arc.segment_id,
                            arc.way_id,
                            offsets[a],
                            offsets[b],
                        ),
                    )
                    for a, b in pairwise(ordered)
                )
            else:
                traversals = ((arc.u, arc.v, arc),)
            for a, b, use in traversals:
                token = (arc.u, arc.v, arc.key, a, b)
                expanded.add_node(token, use=use)
                expanded.add_edge(a, token, length=use.length_m)
                expanded.add_edge(token, b, length=0.0)
        return expanded

    @cached_property
    def expanded_topology(self):
        """Reuse immutable unsplit topology within this loaded network version."""
        return nx.freeze(self._expanded_graph(()))

    @cached_property
    def indexed_topology(self):
        return IndexedTopology(self.expanded_topology)

    def traversals_for(self, expanded, path):
        return tuple(expanded.nodes[node]["use"] for node in path[1::2])

    def _route(self, expanded, path, origin):
        uses = self.traversals_for(expanded, path)
        if not uses:
            return Route(uses, origin.point)
        coords = list(self.geometry_for(uses[0]).coords)
        for use in uses[1:]:
            coords.extend(list(self.geometry_for(use).coords)[1:])
        return Route(uses, LineString(coords))

    def compare(
        self,
        origin,
        destination,
        *,
        max_snap_m=60,
        detour_limit=0.30,
        max_overlap=0.70,
        alternatives=2,
        candidate_limit=100,
    ):
        if (
            not isfinite(detour_limit)
            or detour_limit < 0
            or not 0 <= max_overlap < 1
            or alternatives < 0
            or candidate_limit < 1
        ):
            raise RouteError("Invalid detour, overlap or candidate settings")
        start = self.snap(origin, max_snap_m)
        end = self.snap(destination, max_snap_m)
        expanded = self._expanded_graph((start, end))
        try:
            first = nx.dijkstra_path(expanded, start.node, end.node, weight="length")
        except nx.NetworkXNoPath as error:
            raise RouteError("Snapped endpoints are disconnected in the walking graph") from error
        baseline = self._route(expanded, first, start)
        chosen = [baseline]
        examined = 0
        if alternatives and baseline.length_m:
            candidates = nx.shortest_simple_paths(expanded, start.node, end.node, weight="length")
            for path in islice(candidates, candidate_limit):
                examined += 1
                if path == first:
                    continue
                route = self._route(expanded, path, start)
                if route.length_m > baseline.length_m * (1 + detour_limit) + EPSILON:
                    break
                if all(
                    max(physical_overlap(route, existing), nearby_overlap(route, existing))
                    <= max_overlap
                    for existing in chosen
                ):
                    chosen.append(route)
                if len(chosen) == alternatives + 1:
                    break
        return Comparison(start, end, tuple(chosen), examined)

    def geojson(self, comparison, walk_kmh=4.5):
        if not isfinite(walk_kmh) or walk_kmh <= 0:
            raise RouteError("Walking speed must be positive and finite")
        features = []
        baseline = comparison.routes[0]
        for index, route in enumerate(comparison.routes):
            to_wgs84 = transform(route.geometry, self.unproject, interleaved=False)
            features.append(
                {
                    "type": "Feature",
                    "geometry": mapping(to_wgs84),
                    "properties": {
                        "route": "shortest_distance" if index == 0 else f"alternative_{index}",
                        "length_m": round(route.length_m, 2),
                        "duration_min": round(route.length_m * 0.06 / walk_kmh, 2),
                        "detour_pct": round(100 * (route.length_m / baseline.length_m - 1), 2)
                        if baseline.length_m
                        else 0,
                        "shared_with_baseline_pct": round(
                            100 * physical_overlap(baseline, route), 2
                        ),
                        "nearby_overlap_pct": round(100 * nearby_overlap(baseline, route), 2),
                        "segments": [asdict(use) for use in route.uses],
                    },
                }
            )
        return {
            "type": "FeatureCollection",
            "features": features,
            "notice": NOTICE,
            "snap_distances_m": [
                round(snap.distance_m, 2) for snap in (comparison.origin, comparison.destination)
            ],
            "candidates_examined": comparison.candidates_examined,
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--network", type=Path, default=Path("data/vesu/processed"))
    parser.add_argument("--origin", nargs=2, type=float, required=True, metavar=("LON", "LAT"))
    parser.add_argument("--destination", nargs=2, type=float, required=True, metavar=("LON", "LAT"))
    parser.add_argument("--max-snap-m", type=float, default=60)
    parser.add_argument("--detour-limit", type=float, default=0.30)
    parser.add_argument("--max-overlap", type=float, default=0.70)
    parser.add_argument("--alternatives", type=int, default=2)
    parser.add_argument("--candidate-limit", type=int, default=100)
    parser.add_argument("--walk-kmh", type=float, default=4.5)
    arguments = parser.parse_args()
    network = WalkingNetwork.load(arguments.network)
    try:
        result = network.compare(
            arguments.origin,
            arguments.destination,
            max_snap_m=arguments.max_snap_m,
            detour_limit=arguments.detour_limit,
            max_overlap=arguments.max_overlap,
            alternatives=arguments.alternatives,
            candidate_limit=arguments.candidate_limit,
        )
        print(json.dumps(network.geojson(result, arguments.walk_kmh), allow_nan=False))
    except RouteError as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
