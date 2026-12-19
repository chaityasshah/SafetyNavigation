"""Framework-independent evidence-aware walking comparison. Requests are transient."""

from dataclasses import asdict, dataclass, field
from datetime import datetime
from hashlib import sha256
from math import isfinite

from shapely import transform
from shapely.geometry import mapping

from safetynavigation.assertions import Policy, scenario
from safetynavigation.candidate_search import overlap, physical_sequence, search
from safetynavigation.illumination import EPS, Atom, Metrics, route_profile, summarize
from safetynavigation.mapped_context import MappedContext, pareto_order
from safetynavigation.route_context import MappedPlace, road_context
from safetynavigation.routing import nearby_overlap, physical_overlap


@dataclass(frozen=True)
class Request:
    origin: tuple[float, float]
    destination: tuple[float, float]
    departure: datetime
    preference: str = "distance"
    max_snap_m: float = 60
    detour_limit: float = 0.30
    candidate_limit: int = 100
    max_overlap: float = 0.70
    nearby_m: float = 12
    walk_kmh: float = 4.5
    main_classes: tuple[str, ...] = ("primary", "secondary", "tertiary", "trunk")
    turn_degrees: float = 45
    poi_radius_m: float = 35
    search_strategy: str = "distance"
    automatic_options: bool = False
    contextual_options: bool = False

    def __post_init__(self):
        for location in (self.origin, self.destination):
            if len(location) != 2 or not (-180 <= location[0] <= 180 and -90 <= location[1] <= 90):
                raise ValueError("Use valid WGS84 longitude and latitude")
        if scenario(self.departure) not in {"evening", "late_night"}:
            raise ValueError("Select an evening or late-night departure in Asia/Kolkata")
        if self.search_strategy not in {"distance", "penalty", "hybrid"}:
            raise ValueError("Invalid candidate-search strategy")
        if self.preference not in {"distance", "main_road", "fewest_turns"}:
            raise ValueError("Invalid walking preference")
        if not all(isfinite(x) and x > 0 for x in (self.walk_kmh, self.max_snap_m, self.nearby_m)):
            raise ValueError("Speed, snap and overlap distances must be positive and finite")
        if (
            not 0 <= self.max_overlap < 1
            or not isfinite(self.detour_limit)
            or self.detour_limit < 0
            or not isinstance(self.candidate_limit, int)
            or self.candidate_limit < 1
            or not 0 < self.turn_degrees <= 180
            or not isfinite(self.poi_radius_m)
            or self.poi_radius_m < 0
        ):
            raise ValueError("Invalid comparison settings")

    @property
    def speed_mps(self):
        return self.walk_kmh / 3.6


@dataclass(frozen=True)
class RouteResult:
    route_id: str
    geometry: dict
    distance_m: float
    duration_min: float
    detour_pct: float | None
    physical_overlap: float
    near_parallel_overlap: float
    main_road_share: float | None
    turns: int
    illumination: Metrics
    mapped_places: tuple[MappedPlace, ...] | None
    gate_failures: tuple[str, ...]
    measured_illumination_m: float
    supported_indicators: tuple[str, ...]
    mapped_context: MappedContext | None = None


@dataclass(frozen=True)
class Endpoint:
    original: tuple[float, float]
    snapped: tuple[float, float] | None
    snap_distance_m: float | None


@dataclass(frozen=True)
class Result:
    state: str
    reasons: tuple[str, ...]
    explanation: str
    routes: tuple[RouteResult, ...]
    illumination_winner: str | None
    preference: str
    preference_route: str | None
    supported_average_leaders: tuple[str, ...]
    candidates_examined: int
    distinct_from_baseline_pool: int
    search_stop: str
    policy: Policy
    network_version: str
    departure: str
    scenario: str
    walking_kmh: float
    attribution: tuple[str, ...]

    search_strategy: str
    similar_candidates: int
    duplicate_candidates: int
    poi_inventory: str
    poi_inventory_note: str
    snap_detail: str | None
    origin: Endpoint
    destination: Endpoint

    option_labels: dict[str, tuple[str, ...]] = field(default_factory=dict)
    context_status: str | None = None

    def payload(self):
        return asdict(self)


def gate(metrics, length, policy):
    failed = []
    if metrics.coverage + EPS < policy.coverage_gate:
        failed.append("insufficient_illumination_coverage")
    if metrics.sufficiency + EPS < policy.sufficiency_gate:
        failed.append("insufficient_illumination_quality")
    if not metrics.weakest_supported:
        failed.append("no_supported_window")
    a, b = metrics.longest_insufficient
    if length and b - a + EPS >= min(length, policy.window_m):
        failed.append("long_unsupported_section")
    return tuple(failed)


def decide(metrics, failures, policy):
    if len(metrics) == 1:
        return "shortest_only", None, ("no_distinct_alternative",)
    if any(failures):
        return "insufficient_evidence", None, tuple(sorted({k for row in failures for k in row}))
    for i, m in enumerate(metrics):
        rivals = [n for j, n in enumerate(metrics) if i != j]
        if all(
            m.weakest_bounds[0] > n.weakest_bounds[1] + EPS
            and m.weakest_bounds[0] + EPS >= n.weakest_bounds[1] + policy.advantage
            for n in rivals
        ):
            if all(m.bounds[0] + policy.mean_tolerance + EPS >= n.bounds[1] for n in rivals):
                return "better_supported_illumination_route", i, ("robust_window_advantage",)
            tradeoff = any(m.bounds[1] + policy.mean_tolerance + EPS < n.bounds[0] for n in rivals)
            reason = "mean_objective_tradeoff" if tradeoff else "uncertain_mean_difference"
            return "unranked_evidence_comparison", None, (reason,)
    return "unranked_evidence_comparison", None, ("weakest_bounds_overlap_or_margin",)


EXPLAIN = {
    "already_at_destination": "Both locations snap to the same walking position.",
    "no_feasible_mapped_route": "No feasible walk was found. See the access and snap details.",
    "shortest_only": "Only the shortest route qualified for display within this search.",
    "insufficient_evidence": "At least one walk lacks sufficient nighttime illumination evidence.",
    "unranked_evidence_comparison": "The compared walks have no robust illumination winner.",
    "better_supported_illumination_route": (
        "Better-supported illumination route. Its weakest window has a robust advantage "
        "and its average meets the tolerance among examined alternatives."
    ),
}


class ComparisonEngine:
    def __init__(
        self,
        network,
        evidence,
        *,
        places=None,
        context=None,
        attribution=("© OpenStreetMap contributors · ODbL",),
    ):
        if network.graph.graph.get("snapshot_sha256") != evidence.version:
            raise ValueError("Network fingerprint mismatch")
        if evidence.simulated:
            raise ValueError("Simulated evidence is restricted to offline test fixtures")
        evidence.validate(network)
        self.context = context
        self.network, self.evidence, self.places, self.attribution = (
            network,
            evidence,
            places,
            attribution,
        )

    def compare(self, request: Request, policy: Policy = Policy()) -> Result:
        return _evaluate(
            self.network,
            self.evidence,
            self.places,
            self.attribution,
            request,
            policy,
            context=self.context
            if request.contextual_options and request.automatic_options
            else None,
        )


def _endpoint(network, original, snap):
    if snap is None:
        return Endpoint(original, None, None)
    return Endpoint(original, network.unproject(snap.point.x, snap.point.y), snap.distance_m)


def legacy_display(pool, ordered, ids, leaders, preferred, winner, req):
    if leaders:
        best_average = next(i for i in ordered if ids[i] in leaders)
        ordered.remove(best_average)
        ordered.insert(0, best_average)
    if preferred is not None and preferred != 0:
        ordered.remove(preferred)
        ordered.insert(0, preferred)
    if winner is not None:
        ordered.remove(winner)
        ordered.insert(0, winner)
    display = [0] if pool else []
    for i in ordered:
        if i and all(overlap(pool[i], pool[j], req.nearby_m) <= req.max_overlap for j in display):
            display.append(i)
        if len(display) == 3:
            break
    return display


def automatic_display(pool, ordered, road, winner, req, mapped, context_status):
    """Select qualifying options from the already scored candidate pool."""
    if not pool or not pool[0].length_m:
        return ([0] if pool else []), {}, context_status
    labels = {0: ["fastest"]}

    def eligible(i):
        return all(
            i == shown or overlap(pool[i], pool[shown], req.nearby_m) <= req.max_overlap
            for shown in labels
        )

    if winner is not None:
        labels.setdefault(winner, []).append("illumination")
    if context_status == "searching":
        comparable = [
            (r.length_m, road[i][0], mapped[i].establishment_share)
            if road[i][0] is not None and mapped[i].establishment_share is not None
            else None
            for i, r in enumerate(pool)
        ]
        options = pareto_order(comparable, [physical_sequence(r.uses) for r in pool])
        choice = next((i for i in options if eligible(i)), None)
        if choice is not None:
            labels.setdefault(choice, []).append("contextual")
            context_status = "offered"
        elif options:
            context_status = "overlaps_displayed_route"
        elif comparable[0] is None or not any(v is not None for v in comparable[1:]):
            context_status = (
                "outside_comparable_coverage" if len(pool) > 1 else "no_distinct_candidate"
            )
        else:
            context_status = "no_material_improvement"
    elif not req.contextual_options and winner is None and road[0][0] is not None:
        improved = (i for i in ordered if road[i][0] is not None and road[i][0] > road[0][0] + EPS)
        main = next((i for i in sorted(improved, key=lambda i: -road[i][0]) if eligible(i)), None)
        if main is not None:
            labels[main] = ["main_road"]

    turns = min(
        (i for i in ordered if i in labels or (len(labels) < 3 and eligible(i))),
        key=lambda i: road[i][1],
    )
    # Only label a displayed route if it also has the minimum turns among diverse choices.
    if road[turns][1] == min(road[i][1] for i in ordered if eligible(i)):
        labels.setdefault(turns, []).append("fewest_turns")
    return list(labels), labels, context_status


def _evaluate(network, index, places, attribution, req, policy, *, found=None, context=None):
    if found is None:
        found = search(network, req, index, context=context)
    pool = found.routes
    if req.search_strategy != "distance" and not any(
        row.indicator == "lighting" for rows in index.by_segment.values() for row in rows
    ):
        profiles = [summarize([Atom(r.length_m)] if r.length_m else [], policy) for r in pool]
    else:
        profiles = [
            summarize(route_profile(r, index, req.departure, req.speed_mps, policy), policy)
            for r in pool
        ]
    gates = [gate(m, r.length_m, policy) for m, r in zip(profiles, pool, strict=True)]
    road = [road_context(network, r, req.main_classes, req.turn_degrees) for r in pool]
    ids = ["walk-" + sha256(repr((index.version, r.uses)).encode()).hexdigest()[:16] for r in pool]
    winner = None
    leaders = ()
    if not pool:
        state, reasons = "no_feasible_mapped_route", (found.stop,)
    elif not pool[0].length_m:
        state, reasons = "already_at_destination", ("zero_length",)
    else:
        state, winner, reasons = decide(profiles, gates, policy)
        if not any(gates):
            peak = max(m.score for m in profiles)
            leaders = tuple(ids[i] for i, m in enumerate(profiles) if abs(m.score - peak) <= EPS)
    ordered = sorted(range(len(pool)), key=lambda i: (pool[i].length_m, i))
    preferred = None
    if (
        not req.automatic_options
        and pool
        and req.preference == "main_road"
        and all(s is not None for s, _ in road)
    ):
        preferred = max(ordered, key=lambda i: road[i][0])
    elif not req.automatic_options and pool and req.preference == "fewest_turns":
        preferred = min(ordered, key=lambda i: road[i][1])
    labels = {}
    mapped = [context.route(r) if context is not None else None for r in pool]
    context_status = None
    if req.contextual_options:
        if context is None:
            context_status = "unavailable"
        elif len(pool) < 2 or not pool[0].uses:
            context_status = "no_distinct_candidate"
        else:
            context_status = "searching"
    if req.automatic_options:
        display, labels, context_status = automatic_display(
            pool, ordered, road, winner, req, mapped, context_status
        )
    else:
        display = legacy_display(pool, ordered, ids, leaders, preferred, winner, req)
    routes = []
    for i in display:
        r = pool[i]
        dist = r.length_m
        routes.append(
            RouteResult(
                ids[i],
                mapping(transform(r.geometry, network.unproject, interleaved=False)),
                dist,
                dist / req.speed_mps / 60,
                100 * (dist / pool[0].length_m - 1) if pool[0].length_m else None,
                physical_overlap(r, pool[0]),
                nearby_overlap(r, pool[0], req.nearby_m),
                *road[i],
                profiles[i],
                places.near(r, network, req.poi_radius_m) if places is not None else None,
                gates[i],
                profiles[i].coverage * dist,
                ("lighting",) if profiles[i].score is not None else (),
                mapped[i],
            )
        )
    reasons = (*reasons, *found.access_reasons)
    if found.stop == "candidate_limit":
        reasons += ("bounded_search_cap",)
    if req.search_strategy != "distance" and found.stop == "candidate_limit":
        reasons += ("heuristic_candidate_discovery",)
    if preferred is not None and preferred not in display:
        reasons += ("preference_overlaps_displayed_route",)
    return Result(
        state,
        reasons,
        EXPLAIN[state],
        tuple(routes),
        ids[winner] if winner is not None else None,
        req.preference,
        ids[preferred] if preferred in display else None,
        tuple(ids[i] for i in display if ids[i] in leaders),
        found.examined,
        len(pool),
        found.stop,
        policy,
        index.version,
        req.departure.isoformat(),
        scenario(req.departure),
        req.walk_kmh,
        attribution,
        req.search_strategy,
        found.similar,
        found.duplicates,
        places.status if places is not None else "unavailable",
        places.note if places is not None else "No mapped assistance inventory supplied.",
        found.snap_detail,
        _endpoint(network, req.origin, found.origin_snap),
        _endpoint(network, req.destination, found.destination_snap),
        {ids[i]: tuple(roles) for i, roles in labels.items()},
        context_status,
    )
