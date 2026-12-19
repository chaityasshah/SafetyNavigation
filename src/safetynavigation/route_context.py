"""Mapped road, turn and assistance summaries independent of illumination."""

import json
from dataclasses import dataclass
from itertools import pairwise
from math import atan2, degrees

from shapely import STRtree

HELP_CATEGORIES = {"clinic", "hospital", "pharmacy", "police", "public_facility"}


@dataclass(frozen=True)
class MappedPlace:
    entity_id: str
    category: str
    sources: tuple[str, ...]
    distance_m: float
    lon_lat: tuple[float, float]
    name: str | None = None
    status: str = "mapped_potential_assistance_access_hours_staffing_unknown"


class PlaceIndex:
    def __init__(
        self,
        frame,
        network,
        *,
        status="partial",
        note="Available mapped records provide partial real-world coverage.",
    ):
        if status not in {"inventory_complete", "partial"}:
            raise ValueError("Invalid mapped assistance coverage status")
        self.status = status
        self.note = note
        if frame.crs != network.graph.graph["crs"]:
            frame = frame.to_crs(network.graph.graph["crs"])
        self.rows = list(frame[frame.category.isin(HELP_CATEGORIES)].itertuples())
        self.points = [row.geometry.representative_point() for row in self.rows]
        self.tree = STRtree(self.points)

    def near(self, route, network, radius):
        result = []
        for i in self.tree.query(route.geometry, predicate="dwithin", distance=radius):
            row, point = self.rows[i], self.points[i]
            result.append(
                MappedPlace(
                    row.entity_id,
                    row.category,
                    tuple(json.loads(row.sources) if isinstance(row.sources, str) else row.sources),
                    route.geometry.distance(point),
                    network.unproject(point.x, point.y),
                    row.name if isinstance(getattr(row, "name", None), str) else None,
                )
            )
        return tuple(sorted(result, key=lambda row: (row.distance_m, row.entity_id)))


def road_context(network, route, main_classes, turn_degrees):
    known = main = 0.0
    for use in route.uses:
        road = network.graph.edges[use.u, use.v, use.key].get("highway")
        if isinstance(road, str) and road:
            known += use.length_m
            if road in main_classes:
                main += use.length_m
    turns = 0
    for left, right in pairwise(route.uses):
        if left.segment_id == right.segment_id:
            continue
        if len(set(network.graph.successors(left.v)) - {left.u}) < 2:
            continue
        a, b = list(network.geometry_for(left).coords)[-2:]
        c, d = list(network.geometry_for(right).coords)[:2]
        angle = degrees(atan2(d[1] - c[1], d[0] - c[0]) - atan2(b[1] - a[1], b[0] - a[0]))
        if abs((angle + 180) % 360 - 180) >= turn_degrees:
            turns += 1
    share = main / route.length_m if route.length_m and abs(known - route.length_m) < 1e-6 else None
    return share, turns
