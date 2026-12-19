"""Validate authorized capture metadata and measure geometry-only coverage proxies."""

import json
from calendar import isleap, monthrange
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import UTC, date, datetime
from math import asin, cos, degrees, floor, isfinite, pi, radians, sin

from shapely import STRtree, union_all
from shapely.geometry import Point

from safetynavigation.enrichment_sources import sha256_file


@dataclass(frozen=True)
class Frame:
    image_id: str
    point: Point
    captured_at: datetime | None
    sequence: str | None
    heading: float | None
    is_pano: bool | None
    geometry_source: str | None
    solar_class: str


def utc_timestamp(value):
    try:
        timestamp = datetime.fromisoformat(value)
        if timestamp.utcoffset() is not None:
            return timestamp.astimezone(UTC)
    except TypeError, ValueError:
        pass
    return None


def solar_elevation(timestamp, lon, lat):
    """Approximate sun elevation from NOAA's fractional-year equations."""
    utc = timestamp.astimezone(UTC)
    hours = utc.hour + utc.minute / 60 + utc.second / 3600
    year_days = 366 if isleap(utc.year) else 365
    phase = 2 * pi / year_days * (utc.timetuple().tm_yday - 1 + (hours - 12) / 24)
    eot = 229.18 * (
        0.000075
        + 0.001868 * cos(phase)
        - 0.032077 * sin(phase)
        - 0.014615 * cos(2 * phase)
        - 0.040849 * sin(2 * phase)
    )
    decl = (
        0.006918
        - 0.399912 * cos(phase)
        + 0.070257 * sin(phase)
        - 0.006758 * cos(2 * phase)
        + 0.000907 * sin(2 * phase)
        - 0.002697 * cos(3 * phase)
        + 0.00148 * sin(3 * phase)
    )
    solar_minutes = (hours * 60 + eot + 4 * lon) % 1440
    hour_angle = radians(solar_minutes / 4 - 180)
    latitude = radians(lat)
    sine = sin(latitude) * sin(decl) + cos(latitude) * cos(decl) * cos(hour_angle)
    return degrees(asin(max(-1, min(1, sine))))


def solar_class(timestamp, lon, lat):
    if timestamp is None:
        return "unknown"
    elevation = solar_elevation(timestamp, lon, lat)
    if elevation >= -0.833:
        return "daylight"
    if elevation >= -6:
        return "civil_twilight"
    return "below_civil_twilight"


def valid_box(value):
    if (
        not isinstance(value, list)
        or len(value) != 4
        or not all(type(x) in (float, int) and isfinite(x) for x in value)
    ):
        raise ValueError("Capture export bbox must have four finite WGS84 coordinates")
    west, south, east, north = value
    if not -180 <= west < east <= 180 or not -90 <= south < north <= 90:
        raise ValueError("Capture export bbox has invalid WGS84 bounds")
    return west, south, east, north


def validate_export(path, expected_box, project):
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict) or data.get("complete") is not True:
        raise ValueError("Capture export must declare a completed query")
    bbox = valid_box(data.get("bbox"))
    west, south, east, north = bbox
    if (
        west > expected_box[0]
        or south > expected_box[1]
        or (east < expected_box[2] or north < expected_box[3])
    ):
        raise ValueError("Capture export does not cover the expected bounding box")
    retrieved_at = utc_timestamp(data.get("retrieved_utc"))
    rows = data.get("frames")
    if retrieved_at is None or not isinstance(rows, list):
        raise ValueError("Capture export requires a UTC-aware retrieval time and frames list")
    audit = Counter()
    row_groups = defaultdict(list)
    for row in rows:
        if not isinstance(row, dict):
            audit["invalid_rows"] += 1
            continue
        key = row.get("id")
        if type(key) not in (str, int) or not str(key).strip():
            audit["missing_ids"] += 1
            continue
        row_groups[str(key)].append(row)
    accepted = []
    coordinates = Counter()
    for key, group in sorted(row_groups.items()):
        row = group[0]
        audit["duplicate_id_rows"] += len(group) - 1
        if any(other != row for other in group[1:]):
            audit["conflicting_duplicate_ids_excluded"] += 1
            continue
        lon, lat = row.get("longitude"), row.get("latitude")
        if lon is None or lat is None:
            audit["missing_coordinates"] += 1
            continue
        if not all(type(x) in (int, float) and isfinite(x) for x in (lon, lat)) or not (
            -180 <= lon <= 180 and -90 <= lat <= 90
        ):
            audit["invalid_coordinates"] += 1
            continue
        if not west <= lon <= east or not south <= lat <= north:
            audit["outside_query_bbox"] += 1
            continue
        coordinates[(lon, lat)] += 1
        captured = utc_timestamp(row.get("captured_at"))
        if captured is not None and captured > retrieved_at:
            audit["capture_after_retrieval"] += 1
            captured = None
        heading = row.get("heading")
        heading = float(heading) if type(heading) in (int, float) and 0 <= heading <= 360 else None
        sequence = row.get("sequence_id")
        sequence = str(sequence) if type(sequence) in (str, int) and str(sequence).strip() else None
        pano = row.get("is_pano")
        source = row.get("geometry_source")
        accepted.append(
            Frame(
                key,
                Point(project(lon, lat)),
                captured,
                sequence,
                heading,
                pano if isinstance(pano, bool) else None,
                source if isinstance(source, str) and source else None,
                solar_class(captured, lon, lat),
            )
        )
    report = {
        "bytes": path.stat().st_size,
        "sha256": sha256_file(path),
        "bbox_wsen": list(bbox),
        "retrieved_utc": retrieved_at.isoformat(),
        "provider": "Mapillary",
        "acquisition": "authorized owner-supplied metadata export",
        "query_declared_complete": True,
        "input_rows": len(rows),
        "unique_input_ids": len(row_groups),
        "accepted": len(accepted),
        "validation_counts": {
            field: audit[field]
            for field in (
                "invalid_rows",
                "missing_ids",
                "duplicate_id_rows",
                "conflicting_duplicate_ids_excluded",
                "missing_coordinates",
                "invalid_coordinates",
                "outside_query_bbox",
                "capture_after_retrieval",
            )
        },
        "exact_duplicate_coordinate_groups": sum(count > 1 for count in coordinates.values()),
        "exact_duplicate_coordinate_records_beyond_first": sum(
            count - 1 for count in coordinates.values()
        ),
        "license_reference": "https://www.mapillary.com/terms",
        **summarize_frames(accepted),
    }
    return accepted, report


def summarize_frames(frames, center=None):
    dates = sorted(f.captured_at for f in frames if f.captured_at is not None)
    sequences = Counter(f.sequence for f in frames if f.sequence is not None)
    cells = Counter((floor(f.point.x / 100), floor(f.point.y / 100)) for f in frames)
    quadrants = Counter()
    if center is not None:
        quadrants.update(
            ("N" if f.point.y >= center.y else "S") + ("E" if f.point.x >= center.x else "W")
            for f in frames
        )
    return {
        "frames": len(frames),
        "unique_image_ids": len({f.image_id for f in frames}),
        "sequence_count": len(sequences),
        "frames_with_sequence": sum(sequences.values()),
        "largest_sequence_frame_count": max(sequences.values(), default=0),
        "repeated_sequences": sum(count > 1 for count in sequences.values()),
        "frames_by_capture_year": dict(sorted(Counter(d.year for d in dates).items())),
        "first_capture_utc": dates[0].isoformat() if dates else None,
        "last_capture_utc": dates[-1].isoformat() if dates else None,
        "frames_without_capture_time": len(frames) - len(dates),
        "geometry_source": dict(Counter(f.geometry_source or "unknown" for f in frames)),
        "frames_with_heading": sum(f.heading is not None for f in frames),
        "panorama_true": sum(f.is_pano is True for f in frames),
        "panorama_false": sum(f.is_pano is False for f in frames),
        "panorama_unknown": sum(f.is_pano is None for f in frames),
        "solar_class_estimate": dict(Counter(f.solar_class for f in frames)),
        "frames_by_quadrant": dict(quadrants),
        "occupied_100m_grid_cells": len(cells),
        "max_frames_in_100m_grid_cell": max(cells.values(), default=0),
    }


def freshness_groups(frames, reference):
    year = reference.year - 1
    start = date(year, reference.month, min(reference.day, monthrange(year, reference.month)[1]))
    cutoffs = {
        "from_2024": date(2024, 1, 1),
        "from_2025": date(2025, 1, 1),
        "preceding_12_months": start,
    }
    return {
        "all": frames,
        **{
            label: [
                f
                for f in frames
                if f.captured_at is not None and after <= f.captured_at.date() <= reference
            ]
            for label, after in cutoffs.items()
        },
    }, cutoffs


class Proximity:
    def __init__(self, frames, radius):
        self.frames = frames
        self.radius = radius
        points = [f.point for f in frames]
        self.index = STRtree(points)
        self.footprint = union_all([point.buffer(radius, quad_segs=16) for point in points])

    def near(self, shape):
        return [
            self.frames[i]
            for i in self.index.query(shape, predicate="dwithin", distance=self.radius)
        ]

    def network(self, segments):
        details = []
        near_ids = set()
        near_sequences = set()
        total = full = covered = 0.0
        nearby_count = 0
        for key, line in segments:
            frames = self.near(line)
            timestamps = [f.captured_at for f in frames if f.captured_at is not None]
            if frames:
                nearby_count += 1
                full += line.length
            near_ids.update(f.image_id for f in frames)
            near_sequences.update(f.sequence for f in frames if f.sequence is not None)
            metres = min(line.length, line.intersection(self.footprint).length)
            covered += metres
            total += line.length
            details.append(
                {
                    "segment_id": key,
                    "length_m": line.length,
                    "nearby_frames": len(frames),
                    "covered_m": metres,
                    "latest_nearby_utc": max(timestamps).isoformat() if timestamps else None,
                }
            )
        return {
            "images_within_distance": len(near_ids),
            "sequences_within_distance": len(near_sequences),
            "physical_segments": len(details),
            "segments_with_nearby_frames": nearby_count,
            "segments_without_nearby_frames": len(details) - nearby_count,
            "total_network_m": total,
            "full_length_of_segments_with_nearby_frames_m": full,
            "covered_network_m": covered,
            "uncovered_network_m": max(0.0, total - covered),
            "covered_pct": 100 * covered / total if total else None,
        }, details

    def route(self, edges):
        covers = []
        cumulative = 0.0
        near_ids = set()
        sequences = set()
        for edge in edges:
            for frame in self.near(edge):
                near_ids.add(frame.image_id)
                if frame.sequence is not None:
                    sequences.add(frame.sequence)
            for part in linear_parts(edge.intersection(self.footprint)):
                a, b = sorted(
                    (edge.project(Point(part.coords[0])), edge.project(Point(part.coords[-1])))
                )
                covers.append((cumulative + a, cumulative + b))
            cumulative += edge.length
        previous_end = 0.0
        longest = 0.0
        covered = 0.0
        for start, stop in sorted(covers):
            longest = max(longest, start - previous_end)
            covered += max(0.0, stop - max(start, previous_end))
            previous_end = max(previous_end, stop)
        return {
            "length_m": cumulative,
            "covered_m": covered,
            "covered_pct": 100 * covered / cumulative if cumulative else None,
            "frames_near_route": len(near_ids),
            "sequences_near_route": len(sequences),
            "longest_uncovered_m": max(longest, cumulative - previous_end),
        }


def linear_parts(geometry):
    if geometry.geom_type == "LineString" and not geometry.is_empty:
        yield geometry
    elif geometry.geom_type in {"MultiLineString", "GeometryCollection"}:
        for part in geometry.geoms:
            yield from linear_parts(part)
