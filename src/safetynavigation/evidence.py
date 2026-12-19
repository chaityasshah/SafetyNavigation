"""Validate field CSVs and link observation extents to audited physical segments."""

import argparse
import csv
import json
from dataclasses import dataclass
from datetime import datetime
from itertools import combinations
from math import isclose, isfinite
from pathlib import Path

UNMEASURED = {"", "unknown", "unable_to_observe"}
RATINGS = {
    "lighting": {"continuous", "intermittent", "absent"},
    "visibility": {"clear", "partly_obstructed", "obstructed"},
    "footpath": {"continuous", "intermittent", "absent"},
    "accessibility": {"passable", "limited", "blocked"},
    "barriers": {"none_observed", "partial", "blocked"},
}
COUNTS = ("open_establishments", "reachable_help_points", "activity_count")
COLUMNS = (
    "survey_id",
    "section_id",
    "observed_at",
    "scenario",
    "side",
    "from_m",
    "to_m",
    "lighting",
    "visibility",
    "footpath",
    "accessibility",
    "barriers",
    *COUNTS,
    "activity_seconds",
    "longest_known_open_gap_m",
    "source",
    "source_ref",
    "uncertainty",
    "notes",
)
ACTIVITY_SECONDS = 120
METRE_TOLERANCE = 0.001


class EvidenceError(ValueError):
    """A structural observation or section-registry error."""


@dataclass(frozen=True)
class SegmentLink:
    segment_id: str
    way_id: int
    start_m: float
    end_m: float


@dataclass(frozen=True)
class Section:
    length_m: float
    links: tuple[SegmentLink, ...]


@dataclass(frozen=True)
class Observation:
    line: int
    original: dict[str, str]
    observed_at: datetime
    from_m: float | None
    to_m: float | None
    statuses: dict[str, str | None]
    measurements: dict[str, float | int | str | None]


@dataclass(frozen=True)
class EvidenceImport:
    observations: tuple[Observation, ...]
    links: dict[int, tuple[SegmentLink, ...]]
    potential_disagreements: tuple[tuple[int, int, str], ...]


def read_sections(path):
    layer = json.loads(path.read_text(encoding="utf-8"))
    registry = {}
    survey_id = layer["survey_id"]
    if not isinstance(survey_id, str) or not survey_id:
        raise EvidenceError("Section registry has no survey ID")
    for feature in layer["features"]:
        row = feature["properties"]
        section_id = row["section_id"]
        links = tuple(SegmentLink(**link) for link in row["links"])
        if section_id in registry:
            raise EvidenceError(f"Duplicate section ID {section_id}")
        if not links or any(
            not isfinite(link.start_m)
            or not isfinite(link.end_m)
            or min(link.start_m, link.end_m) < 0
            or link.start_m == link.end_m
            for link in links
        ):
            raise EvidenceError(f"Invalid physical segment links for {section_id}")
        covered = sum(abs(link.end_m - link.start_m) for link in links)
        if not isclose(covered, row["length_m"], abs_tol=METRE_TOLERANCE):
            raise EvidenceError(f"Section length and link length disagree for {section_id}")
        registry[section_id] = Section(covered, links)
    if not registry:
        raise EvidenceError("Section registry has no sections")
    return survey_id, registry


def choice(value, allowed, field):
    if value not in allowed:
        raise EvidenceError(f"Invalid {field}. Expected {', '.join(sorted(allowed))}")
    return value or None


def number(value, field, *, integer=False, allow_unmeasured=True):
    if allow_unmeasured and value in UNMEASURED:
        return value or None
    try:
        result = int(value) if integer else float(value)
    except ValueError as error:
        raise EvidenceError(
            f"{field} must be a nonnegative {'integer' if integer else 'number'}"
        ) from error
    if not isfinite(result) or result < 0:
        raise EvidenceError(f"{field} must be finite and nonnegative")
    return result


def parse_observation(line, original, survey_id, sections):
    values = {key: value.strip() for key, value in original.items()}
    if values["survey_id"] != survey_id:
        raise EvidenceError("Survey ID does not match the section map")
    section = sections.get(values["section_id"])
    if section is None:
        raise EvidenceError("Unknown section ID")
    try:
        timestamp = datetime.fromisoformat(values["observed_at"])
    except ValueError as error:
        raise EvidenceError("observed_at must be an ISO date-time with offset") from error
    if timestamp.utcoffset() is None:
        raise EvidenceError("observed_at requires a time-zone offset")
    choice(values["scenario"], {"evening", "late_night", "daylight", "other"}, "scenario")
    choice(values["side"], {"left", "right", "both", "centerline", "unknown"}, "side")
    choice(values["uncertainty"], {"clear", "limited", "uncertain", *UNMEASURED}, "uncertainty")
    source = choice(values["source"], {"direct_field", "official_publication"}, "source")
    if source == "official_publication" and not values["source_ref"]:
        raise EvidenceError("Official publication requires a source_ref")
    statuses = {
        key: choice(values[key], allowed | UNMEASURED, key) for key, allowed in RATINGS.items()
    }
    measurements = {key: number(values[key], key, integer=True) for key in COUNTS}
    gap_key = "longest_known_open_gap_m"
    measurements[gap_key] = number(values[gap_key], gap_key)
    measured = any(
        value is not None and value not in UNMEASURED
        for value in (*statuses.values(), *measurements.values())
    )
    start, end = None, None
    if measured or values["from_m"] or values["to_m"]:
        start = number(values["from_m"], "from_m", allow_unmeasured=False)
        end = number(values["to_m"], "to_m", allow_unmeasured=False)
        if end > section.length_m + METRE_TOLERANCE:
            raise EvidenceError("Observation extent exceeds section length")
        end = min(end, section.length_m)
        if not start < end:
            raise EvidenceError("Observation extent must have from_m < to_m")
    if isinstance(measurements["activity_count"], int):
        duration = number(
            values["activity_seconds"], "activity_seconds", integer=True, allow_unmeasured=False
        )
        if duration != ACTIVITY_SECONDS:
            raise EvidenceError(f"Count activity over exactly {ACTIVITY_SECONDS} seconds")
        measurements["activity_seconds"] = duration
    elif values["activity_seconds"]:
        raise EvidenceError("activity_seconds requires an activity count")
    gap = measurements[gap_key]
    if isinstance(gap, (float, int)):
        count = measurements["open_establishments"]
        if not isinstance(count, int) or count < 2 or gap > end - start + METRE_TOLERANCE:
            raise EvidenceError(
                "Known gap requires at least two open establishments and valid extent"
            )
    return Observation(line, original, timestamp, start, end, statuses, measurements)


def observation_links(observation, section):
    if observation.from_m is None:
        return ()
    extent = []
    section_at = 0.0
    for link in section.links:
        length = abs(link.end_m - link.start_m)
        lo = max(0.0, observation.from_m - section_at)
        hi = min(length, observation.to_m - section_at)
        if hi > lo:
            sign = 1 if link.end_m > link.start_m else -1
            extent.append(
                SegmentLink(
                    link.segment_id, link.way_id, link.start_m + sign * lo, link.start_m + sign * hi
                )
            )
        section_at += length
    return tuple(extent)


def potential_disagreements(observations):
    for a, b in combinations(observations, 2):
        left, right = a.original, b.original
        if (
            left["section_id"].strip() != right["section_id"].strip()
            or left["scenario"].strip() != right["scenario"].strip()
            or a.from_m is None
            or b.from_m is None
            or max(a.from_m, b.from_m) >= min(a.to_m, b.to_m)
        ):
            continue
        a_side, b_side = left["side"].strip(), right["side"].strip()
        if (
            a_side == "unknown"
            or b_side == "unknown"
            or not (
                a_side == b_side
                or (
                    a_side in {"left", "right", "both"}
                    and b_side in {"left", "right", "both"}
                    and "both" in {a_side, b_side}
                )
            )
        ):
            continue
        for key, value in a.statuses.items():
            other = b.statuses[key]
            if (
                value
                and other
                and value not in UNMEASURED
                and other not in UNMEASURED
                and value != other
            ):
                yield a.line, b.line, key


def load_observations(path, survey_id, sections):
    observations = []
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if len(reader.fieldnames or ()) != len(COLUMNS) or set(reader.fieldnames or ()) != set(
            COLUMNS
        ):
            raise EvidenceError("CSV headers do not match the blank observation template")
        for row in reader:
            line = reader.line_num
            if None in row or any(value is None for value in row.values()):
                raise EvidenceError(f"CSV record ending on line {line}: wrong number of cells")
            if not any(value.strip() for value in row.values()):
                continue
            try:
                observations.append(parse_observation(line, row, survey_id, sections))
            except EvidenceError as error:
                raise EvidenceError(f"CSV record ending on line {line}: {error}") from error
    links = {
        obs.line: observation_links(obs, sections[obs.original["section_id"].strip()])
        for obs in observations
    }
    return EvidenceImport(tuple(observations), links, tuple(potential_disagreements(observations)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("observations", type=Path)
    parser.add_argument("--sections", type=Path, default=Path("data/vesu/survey/sections.geojson"))
    arguments = parser.parse_args()
    try:
        survey_id, registry = read_sections(arguments.sections)
        evidence = load_observations(arguments.observations, survey_id, registry)
    except (EvidenceError, OSError, KeyError, json.JSONDecodeError) as error:
        parser.error(str(error))
    print(
        json.dumps(
            {
                "records": len(evidence.observations),
                "linked_records": sum(bool(links) for links in evidence.links.values()),
                "potential_disagreements": len(evidence.potential_disagreements),
            }
        )
    )


if __name__ == "__main__":
    main()
