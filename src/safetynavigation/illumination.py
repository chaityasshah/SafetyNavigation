"""Exact route-order integration of piecewise-constant illumination evidence."""

from bisect import bisect_right
from dataclasses import dataclass
from datetime import datetime, timedelta
from itertools import pairwise

from safetynavigation.assertions import LOCAL, scenario

EPS = 1e-8


@dataclass(frozen=True)
class Atom:
    length: float
    coverage: float = 0
    quality: float = 0
    lower: float = 0
    reason: str = "missing_illumination"
    dates: tuple[str, ...] = ()

    @property
    def upper(self):
        return self.lower + 1 - self.quality

    @property
    def score(self):
        return self.lower / self.quality if self.quality else None


def resolve(length, records, use, offset, at, passage, policy):
    values = {"continuous": 1, "intermittent": policy.intermittent, "absent": 0}
    eligible = []
    reasons = set()
    for row in records:
        if not row.start_m <= offset < row.end_m:
            continue
        if row.value not in values:
            reasons.add("unknown_value")
        elif row.kind != "direct_field" or not row.verified or not row.dark_verified:
            reasons.add("unverified_nighttime_condition")
        elif row.side not in {"both", "centerline"} or row.direction not in (
            0,
            1 if use.end_m > use.start_m else -1,
        ):
            reasons.add("unresolved_traversal_scope")
        elif not row.observed_at or row.observed_at > at or row.retrieved_at > at:
            reasons.add("unavailable_at_assessment")
        elif (
            row.mode not in {"evening", "late_night"}
            or scenario(row.observed_at) != row.mode
            or scenario(passage) != row.mode
        ):
            reasons.add("time_mode_mismatch")
        elif (row.valid_from and passage < row.valid_from) or (
            row.valid_until and passage >= row.valid_until
        ):
            reasons.add("outside_validity")
        else:
            age = (at - row.observed_at).total_seconds() / 86400
            freshness = max(0, 1 - age / policy.horizon_days)
            if freshness:
                eligible.append((row.value, row.quality * freshness, row.observed_at.isoformat()))
            else:
                reasons.add("stale_illumination")
    if not eligible:
        return Atom(length, reason="|".join(sorted(reasons)) or "missing_illumination")
    dates = tuple(sorted({date for _, _, date in eligible}))
    if len({value for value, _, _ in eligible}) > 1:
        return Atom(length, 1, reason="conflicting_illumination", dates=dates)
    value, quality, _ = max(eligible, key=lambda item: item[1])
    return Atom(length, 1, quality, quality * values[value], "observed", dates)


def route_profile(route, index, at, speed_mps, policy):
    atoms = []
    walked = 0
    for use in route.uses:
        records = [
            row for row in index.by_segment.get(use.segment_id, ()) if row.indicator == "lighting"
        ]
        if not records:
            atoms.append(Atom(use.length_m))
            walked += use.length_m
            continue
        lo, hi = sorted((use.start_m, use.end_m))
        cuts = {0.0, use.length_m}
        begin = at + timedelta(seconds=walked / speed_mps)
        end = at + timedelta(seconds=(walked + use.length_m) / speed_mps)
        dates = set()
        day = begin.astimezone(LOCAL).date()
        while day <= end.astimezone(LOCAL).date():
            for hour in (2, 18, 22):
                dates.add(datetime(day.year, day.month, day.day, hour, tzinfo=LOCAL))
            day += timedelta(days=1)
        for row in records:
            cuts.update(abs(x - use.start_m) for x in (row.start_m, row.end_m) if lo < x < hi)
            dates.update(t for t in (row.valid_from, row.valid_until) if t)
        cuts.update(
            min(use.length_m, max(0, (t - begin).total_seconds() * speed_mps))
            for t in dates
            if begin < t < end
        )
        for a, b in pairwise(sorted(cuts)):
            mid = (a + b) / 2
            offset = use.start_m + (mid if use.end_m > use.start_m else -mid)
            atoms.append(
                resolve(
                    b - a,
                    records,
                    use,
                    offset,
                    at,
                    begin + timedelta(seconds=mid / speed_mps),
                    policy,
                )
            )
        walked += use.length_m
    return atoms


@dataclass(frozen=True)
class Window:
    start_m: float
    end_m: float
    score: float


@dataclass(frozen=True)
class Metrics:
    coverage: float
    sufficiency: float
    score: float | None
    bounds: tuple[float, float]
    weakest_bounds: tuple[float, float] | None
    weakest_supported: Window | None
    longest_insufficient: tuple[float, float]
    reason_codes: tuple[str, ...]
    observation_dates: tuple[str, ...]


def summarize(atoms, policy):
    if not atoms:
        return Metrics(0, 0, None, (0, 1), None, None, (0, 0), ("zero_length",), ())
    ends = [0.0]
    totals = [(0.0,) * 4]
    slopes = []
    longest = (0.0, 0.0)
    gap = None
    dates = set()
    reasons = set()
    for atom in atoms:
        start = ends[-1]
        end = start + atom.length
        poor = atom.quality <= 0 or atom.quality + EPS < policy.critical_quality
        if poor:
            if gap is None:
                gap = start
            if end - gap > longest[1] - longest[0] + EPS:
                longest = (gap, end)
        else:
            gap = None
        slope = (atom.coverage, atom.quality, atom.lower, float(poor))
        slopes.append(slope)
        totals.append(tuple(v + atom.length * k for v, k in zip(totals[-1], slope, strict=True)))
        ends.append(end)
        dates.update(atom.dates)
        if atom.reason != "observed":
            reasons.update(atom.reason.split("|"))
    distance = ends[-1]
    window = min(policy.window_m, distance)

    def integral(x):
        if x >= distance:
            return totals[-1]
        i = bisect_right(ends, x) - 1
        return tuple(v + (x - ends[i]) * k for v, k in zip(totals[i], slopes[i], strict=True))

    starts = {0.0, distance - window}
    for x in ends:
        starts.update(t for t in (x, x - window) if 0 <= t <= distance - window)
    low = high = 1.0
    best = None
    for t in sorted(starts):
        _, q, lower_mass, bad = (
            b - a for a, b in zip(integral(t), integral(t + window), strict=True)
        )
        low = min(low, lower_mass / window)
        high = min(high, (lower_mass + window - q) / window)
        if bad <= EPS and q > 0 and (best is None or lower_mass / q < best.score - EPS):
            best = Window(t, t + window, lower_mass / q)
    c, q, lower_mass, _ = totals[-1]
    ordered = sorted(dates, key=datetime.fromisoformat)
    freshness = (ordered[0], ordered[-1]) if ordered else ()
    return Metrics(
        c / distance,
        q / distance,
        lower_mass / q if q else None,
        (lower_mass / distance, (lower_mass + distance - q) / distance),
        (low, high),
        best,
        longest,
        tuple(sorted(reasons)),
        freshness,
    )
