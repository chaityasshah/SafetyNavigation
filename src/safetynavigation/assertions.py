"""Versioned illumination policy and spatially bounded evidence assertions."""

import json
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from math import isfinite
from zoneinfo import ZoneInfo

from safetynavigation.evidence import load_observations, read_sections

LOCAL = ZoneInfo("Asia/Kolkata")
INDICATORS = {
    "lighting": "score",
    "access": "constraint",
    "main_road": "preference",
    "turns": "preference",
    "mapped_assistance": "context",
    "reachable_help_points": "context",
    "footpath": "context",
    "visibility": "context",
    "fixture": "context",
    "activity_count": "context",
    "remote_sensing": "context",
}


def scenario(at):
    if at.utcoffset() is None:
        raise ValueError("Timezone-aware timestamp required")
    hour = at.astimezone(LOCAL).hour
    if 18 <= hour < 22:
        return "evening"
    if hour >= 22 or hour < 2:
        return "late_night"
    return "other"


@dataclass(frozen=True)
class Policy:
    version: str = "illumination-v1-experimental"
    horizon_days: float = 30
    window_m: float = 100
    intermittent: float = 0.5
    critical_quality: float = 0.5
    coverage_gate: float = 0.8
    sufficiency_gate: float = 0.70
    advantage: float = 0.05
    mean_tolerance: float = 0.05

    def __post_init__(self):
        if not self.version or not all(
            isfinite(x) and x > 0 for x in (self.horizon_days, self.window_m)
        ):
            raise ValueError("Invalid policy version, horizon or window")
        for x in (
            self.intermittent,
            self.critical_quality,
            self.coverage_gate,
            self.sufficiency_gate,
            self.advantage,
            self.mean_tolerance,
        ):
            if not 0 <= x <= 1:
                raise ValueError("Policy thresholds must be within [0,1]")


@dataclass(frozen=True, kw_only=True)
class EvidenceAssertion:
    assertion_id: str
    network_version: str
    indicator: str
    segment_id: str
    start_m: float
    end_m: float
    value: str
    kind: str
    source: str
    lineage: tuple[str, ...]
    observed_at: datetime | None
    retrieved_at: datetime
    verified: bool = False
    dark_verified: bool = False
    quality: float = 0
    side: str = "unknown"
    direction: int = 0  # -1 reverse, 0 either, 1 canonical
    mode: str = "any"
    valid_from: datetime | None = None
    valid_until: datetime | None = None
    simulated: bool = False
    source_version: str | None = None
    licence: str | None = None
    parent_assertion_ids: tuple[str, ...] = ()

    def __post_init__(self):
        if not (
            self.assertion_id
            and self.network_version
            and self.source
            and self.lineage
            and self.segment_id
            and self.indicator in INDICATORS
        ):
            raise ValueError("Missing evidence identity, indicator or lineage")
        if self.kind not in {
            "direct_field",
            "historical_visual",
            "mapped_assertion",
            "derived_context",
        }:
            raise ValueError("Unsupported evidence kind")
        if self.side not in {
            "both",
            "centerline",
            "left",
            "right",
            "unknown",
        } or self.direction not in (-1, 0, 1):
            raise ValueError("Invalid traversal scope")
        if self.mode not in {"any", "evening", "late_night", "daylight", "other"}:
            raise ValueError("Invalid time scope")
        if not (0 <= self.start_m < self.end_m and isfinite(self.end_m) and 0 <= self.quality <= 1):
            raise ValueError("Invalid extent or quality")
        for stamp in (self.observed_at, self.retrieved_at, self.valid_from, self.valid_until):
            if stamp is not None and stamp.utcoffset() is None:
                raise ValueError("Timezone-aware timestamp required")
        if self.valid_from and self.valid_until and self.valid_from >= self.valid_until:
            raise ValueError("Empty validity interval")


class EvidenceIndex:
    def __init__(self, network_version, assertions=()):
        if not network_version:
            raise ValueError("Missing network fingerprint")
        self.version = network_version
        self.by_segment = defaultdict(list)
        self.simulated = False
        seen = {}
        for row in assertions:
            if row.network_version != network_version:
                raise ValueError("Mismatched evidence network fingerprint")
            if row.assertion_id in seen:
                if seen[row.assertion_id] != row:
                    raise ValueError("Inconsistent assertion ID")
                continue
            seen[row.assertion_id] = row
            self.by_segment[row.segment_id].append(row)
            self.simulated |= row.simulated

    def validate(self, network):
        for segment, rows in self.by_segment.items():
            if segment not in network.lines or any(
                r.end_m > network.lines[segment].length + 0.001 for r in rows
            ):
                raise ValueError("Evidence outside its network segment")


def field_assertions(path, registry, network_version, retrieved_at, *, confirmed_dark_lines=()):
    """Darkness confirmation is explicit private review of specific CSV lines."""
    layer = json.loads(registry.read_text(encoding="utf-8"))
    if layer["snapshot_sha256"] != network_version:
        raise ValueError("Survey network fingerprint mismatch")
    survey_id, sections = read_sections(registry)
    imported = load_observations(path, survey_id, sections)

    file_id = sha256(path.read_bytes()).hexdigest()
    for obs in imported.observations:
        raw = obs.original
        direct = raw["source"].strip() == "direct_field"
        origin = raw["source_ref"].strip() or f"{file_id}:{obs.line}"
        for n, link in enumerate(imported.links[obs.line]):
            for indicator in (
                "lighting",
                "footpath",
                "visibility",
                "activity_count",
                "reachable_help_points",
            ):
                value = obs.statuses.get(indicator, obs.measurements.get(indicator))
                side = raw["side"].strip()
                if link.start_m > link.end_m:
                    side = {"left": "right", "right": "left"}.get(side, side)
                yield EvidenceAssertion(
                    assertion_id=f"{file_id}:{obs.line}:{n}:{indicator}",
                    network_version=network_version,
                    indicator=indicator,
                    segment_id=link.segment_id,
                    start_m=min(link.start_m, link.end_m),
                    end_m=max(link.start_m, link.end_m),
                    value=str(value) if value is not None else "unknown",
                    kind="direct_field" if direct else "mapped_assertion",
                    source=raw["source"].strip(),
                    lineage=(origin,),
                    observed_at=obs.observed_at,
                    retrieved_at=retrieved_at,
                    verified=direct,
                    dark_verified=obs.line in confirmed_dark_lines,
                    side=side,
                    mode=raw["scenario"].strip(),
                    quality={"clear": 1, "limited": 0.5}.get(raw["uncertainty"].strip(), 0),
                )
