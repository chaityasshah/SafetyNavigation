"""Snapshot-bound facts and Pareto comparison for mapped walking context."""

from dataclasses import dataclass
from math import fsum, isclose

import numpy as np
import shapely
from shapely import STRtree

FRONTAGE_CATEGORIES = {"shop", "supermarket", "convenience", "food_drink"}
FRONTAGE_RADIUS_M = 35
SAMPLE_M = 10
MATERIAL_GAIN = 0.10
EPS = 1e-7
PROBES = ((0.5, 0.5), (0.5, 1.25), (0.2, 1.25))


@dataclass(frozen=True)
class MappedContext:
    establishment_share: float | None
    footprint_share: float
    longest_mapped_gap_m: float | None


class MappedContextIndex:
    """Precompute complete directed edges. Re-sample transient partial traversals in memory."""

    def __init__(self, network, footprint, venues):
        if not venues or footprint.is_empty:
            raise ValueError("Mapped context requires an inventory and reporting footprint")
        self.network = network
        self.footprint = footprint
        shapely.prepare(self.footprint)
        self.venues = STRtree(venues)
        self.keys = tuple(network.lines)
        forward = np.asarray([network.lines[key] for key in self.keys], dtype=object)
        lines = np.concatenate((forward, shapely.reverse(forward)))
        measures = self.measure(lines)
        size = len(self.keys)
        self.edges = {
            key: (tuple(measures[i]), tuple(measures[i + size])) for i, key in enumerate(self.keys)
        }

    def measure(self, lines):
        """Return observed metres, mapped proximity and continuous gap lengths per traversal."""
        lengths = shapely.length(lines)
        counts = np.maximum(1, np.ceil(lengths / SAMPLE_M).astype(int))
        groups = np.repeat(np.arange(len(lines)), counts)
        starts = SAMPLE_M * (np.arange(len(groups)) - np.repeat(np.cumsum(counts) - counts, counts))
        widths = np.minimum(SAMPLE_M, lengths[groups] - starts)
        points = shapely.line_interpolate_point(lines[groups], starts + widths / 2)
        covered = shapely.covers(self.footprint, points)
        local = np.unique(
            self.venues.query(points, predicate="dwithin", distance=FRONTAGE_RADIUS_M + EPS)[0]
        )
        eligible = local[covered[local]]
        inside = np.bincount(groups[covered], weights=widths[covered], minlength=len(lines))
        nearby = np.bincount(groups[eligible], weights=widths[eligible], minlength=len(lines))
        gap = np.ones(len(groups), dtype=bool)
        gap[eligible] = False
        boundaries = groups[1:] != groups[:-1]
        begin = np.flatnonzero(gap & np.r_[True, boundaries | ~gap[:-1]])
        end = np.flatnonzero(gap & np.r_[boundaries | ~gap[1:], True])
        starts_m, ends_m = starts[begin], starts[end] + widths[end]
        group = groups[begin]
        longest = np.zeros(len(lines))
        np.maximum.at(longest, group, ends_m - starts_m)
        prefix, suffix = np.zeros(len(lines)), np.zeros(len(lines))
        first = starts_m == 0
        last = abs(ends_m - lengths[group]) <= EPS
        prefix[group[first]] = ends_m[first]
        suffix[group[last]] = ends_m[last] - starts_m[last]
        return np.column_stack((inside, nearby, prefix, suffix, longest))

    def traversed(self, use):
        length = self.network.lines[use.segment_id].length
        if isclose(use.length_m, length, abs_tol=EPS, rel_tol=0):
            return self.edges[use.segment_id][use.start_m > use.end_m]
        return tuple(self.measure(np.asarray([self.network.geometry_for(use)], dtype=object))[0])

    def route(self, route):
        if not route.uses:
            return MappedContext(None, 0.0, None)
        measures = [self.traversed(use) for use in route.uses]
        length = route.length_m
        observed = min(1.0, fsum(row[0] for row in measures) / length)
        if observed < 1 - EPS:
            return MappedContext(None, observed, None)
        running = longest = 0.0
        for _, nearby, prefix, suffix, local_gap in measures:
            longest = max(longest, running + prefix, local_gap)
            running = running + prefix if nearby == 0 else suffix
        return MappedContext(min(1.0, fsum(row[1] for row in measures) / length), observed, longest)

    def discovery_penalty(self, use, road_classes, road_weight):
        # Use the canonical full-edge summary as a discovery proxy, including on endpoint splits.
        # Exact traversed samples determine the final route comparison.
        length = self.network.lines[use.segment_id].length
        inside, nearby, *_ = self.edges[use.segment_id][0]
        road = self.network.graph.edges[use.u, use.v, use.key].get("highway")
        r = float(road in road_classes) if road else 0.5
        f = 0.5 + 0.5 * min(1.0, nearby / length)
        if not inside:
            f = 0.5
        return 1 - (road_weight * r + (1 - road_weight) * f)


def experimental_value(road, frontage):
    """Internal 50/50 mapped comparator. No value is serialized as a score."""
    return (road + frontage) / 2


def dominates(a, b):
    differences = (b[0] - a[0], a[1] - b[1], a[2] - b[2])
    return min(differences) >= -EPS and max(differences) > EPS


def pareto_order(values, stable_keys):
    """Return qualifying indices ordered by length and canonical physical sequence."""
    if not values or values[0] is None:
        return []
    base = values[0]
    comparable = [(i, value) for i, value in enumerate(values) if value is not None]
    return sorted(
        (
            i
            for i, value in comparable
            if i
            and max(value[1] - base[1], value[2] - base[2]) >= MATERIAL_GAIN - EPS
            and not any(dominates(rival, value) for j, rival in comparable if i != j)
        ),
        key=lambda i: (values[i][0], stable_keys[i]),
    )
