"""Replay a bounded automation-first enrichment audit over an existing walking extract."""

import argparse
import json
import re
from collections import Counter
from html import escape
from math import ceil, floor
from pathlib import Path

import geopandas as gpd
from shapely import union_all
from shapely.geometry import Point, mapping
from shapely.ops import unary_union

from safetynavigation.enrichment_sources import (
    SourceUnavailable,
    kartaview_frames,
    overture_extract,
    read_json,
    write_json,
)
from safetynavigation.osm_features import summarize_coverage
from safetynavigation.place_matching import (
    as_frame,
    deduplicate,
    make_entities,
    osm_records,
    overture_records,
    summarize_venues,
)

WGS84 = "EPSG:4326"
IMAGERY_RADIUS_M = 20


def load_boundaries(path, crs):
    frame = gpd.read_file(path)
    if not frame.crs or "area" not in frame:
        raise ValueError("Boundary layer must define a CRS and area labels")
    frame = frame.to_crs(crs)
    polygons = []
    for label in ("reporting", "buffered_extraction"):
        selected = frame.loc[frame["area"] == label, "geometry"]
        if len(selected) != 1:
            raise ValueError(f"Expected exactly one {label} geometry")
        polygon = selected.iloc[0]
        if (
            polygon.geom_type not in {"Polygon", "MultiPolygon"}
            or not polygon.is_valid
            or polygon.is_empty
            or polygon.area <= 0
        ):
            raise ValueError(f"Invalid {label} polygon")
        polygons.append(polygon)
    if not polygons[1].covers(polygons[0]):
        raise ValueError("Reporting area must be contained in extraction area")
    west, south, east, north = gpd.GeoSeries([polygons[1]], crs=crs).to_crs(WGS84).total_bounds
    if not (-180 <= west < east <= 180 and -90 <= south < north <= 90 and east - west < 180):
        raise ValueError("Use a local WGS84 extent without antimeridian wrapping")
    scale = 10_000_000
    bbox = (
        floor(west * scale) / scale,
        floor(south * scale) / scale,
        ceil(east * scale) / scale,
        ceil(north * scale) / scale,
    )
    return *polygons, bbox


def frame_geometry(frames, crs):
    return gpd.GeoSeries(
        [Point(row["longitude"], row["latitude"]) for row in frames], crs=WGS84
    ).to_crs(crs)


def imagery_coverage(frames, sections, reporting, extraction, crs, radius_m=IMAGERY_RADIUS_M):
    points = frame_geometry(frames, crs)
    inside = [i for i, point in enumerate(points) if extraction.covers(point)]
    pilot = [i for i in inside if reporting.covers(points.iloc[i])]
    buffers = union_all(points.iloc[inside].buffer(radius_m).array)
    captures = sorted(str(frames[i]["captured_at"]) for i in inside if frames[i].get("captured_at"))
    detail = {
        row.section_id: round(row.geometry.intersection(buffers).length, 2)
        for row in sections.itertuples()
    }
    # Union sections before summing so any shared linework is only counted once.
    section_lines = unary_union(sections.geometry)
    approximate = section_lines.intersection(buffers).length
    return {
        "reporting_images": len(pilot),
        "extraction_images": len(inside),
        "sections_with_nearby_frames": sum(value > 0 for value in detail.values()),
        "sections_total": len(sections),
        "section_metres_near_frames": round(approximate, 2),
        "section_metres_total": round(section_lines.length, 2),
        "proxy_radius_m": radius_m,
        "per_section_metres": detail,
        "first_capture": captures[0] if captures else None,
        "last_capture": captures[-1] if captures else None,
        "frames_with_capture_date": len(captures),
        "day_night_verified": None,
    }, points.iloc[inside]


def mapillary_export(path, bbox):
    """Read a user-supplied, complete authorized image metadata export."""
    snapshot = read_json(path)
    coverage = snapshot["bbox"]
    if snapshot.get("complete") is not True or (
        coverage[0] > bbox[0]
        or coverage[1] > bbox[1]
        or coverage[2] < bbox[2]
        or coverage[3] < bbox[3]
    ):
        raise SourceUnavailable(
            "Mapillary export must attest complete coverage of the extraction box"
        )
    frames = snapshot["frames"]
    keys = {str(row["id"]) for row in frames}
    if len(keys) != len(frames):
        raise SourceUnavailable("Mapillary export contains repeated frame IDs")
    for row in frames:
        lon, lat = float(row["longitude"]), float(row["latitude"])
        if not (coverage[0] <= lon <= coverage[2] and coverage[1] <= lat <= coverage[3]):
            raise SourceUnavailable("Mapillary frame falls outside its declared query bounds")
        row["longitude"], row["latitude"] = lon, lat
    return snapshot


def render_map(path, pilot, extraction, network, sections, entities, imagery, statuses):
    west, south, east, north = extraction.bounds
    scale = 750 / max(east - west, north - south)

    def xy(x, y):
        return (x - west) * scale + 25, (north - y) * scale + 25

    def markup(geometry, style):
        if geometry.geom_type == "Polygon":
            yield from markup(geometry.exterior, style)
        elif geometry.geom_type in {"LineString", "LinearRing"}:
            coords = " ".join(f"{x:.2f},{y:.2f}" for x, y in (xy(*p) for p in geometry.coords))
            yield f'<polyline points="{coords}" style="{style}" fill="none"/>'
        elif hasattr(geometry, "geoms"):
            for part in geometry.geoms:
                yield from markup(part, style)

    svg = ['<svg viewBox="0 0 800 800" role="img" aria-label="Enrichment evidence map">']
    for line in network.geometry:
        svg.extend(markup(line.intersection(extraction), "stroke:#c8cdd8;stroke-width:0.8"))
    for boundary, pattern in ((extraction, "5 4"), (pilot, "none")):
        svg.extend(markup(boundary, f"stroke:#4c596c;stroke-width:1.7;stroke-dasharray:{pattern}"))
    for row in sections.itertuples():
        svg.extend(markup(row.geometry, "stroke:#694db0;stroke-width:2"))
        x, y = xy(*row.geometry.interpolate(0.5, normalized=True).coords[0])
        svg.append(f'<text x="{x:.1f}" y="{y - 4:.1f}">{escape(row.section_id)}</text>')
    colors = {"osm": "#bd4f0f", "overture": "#1269a4", "osm+overture": "#167244"}
    for row in entities:
        if not row["in_reporting_area"]:
            continue
        x, y = xy(*row["geometry"].coords[0])
        source = "+".join(row["sources"])
        label = escape(f"{row['name'] or row['category']} · {source} · mapped assertion")
        svg.append(
            f'<circle cx="{x:.1f}" cy="{y:.1f}" r="2.3" fill="{colors[source]}">'
            f"<title>{label} · entrance unknown</title></circle>"
        )
    for provider, points in imagery.items():
        for point in points:
            x, y = xy(*point.coords[0])
            svg.append(
                f'<circle cx="{x:.1f}" cy="{y:.1f}" r="3" fill="#a21369">'
                f"<title>{escape(provider)} capture metadata</title></circle>"
            )
    svg.append("</svg>")
    mapillary_credit = (
        ' · <a href="https://www.mapillary.com/">Mapillary capture metadata</a>'
        if "mapillary" in imagery
        else ""
    )
    path.write_text(
        '<!doctype html><html lang="en"><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        "<title>Online evidence coverage</title><style>body{font:16px system-ui;margin:24px}"
        "main{max-width:850px;margin:auto}svg{width:100%;background:#f8fafc}"
        "svg text{font:10px system-ui;paint-order:stroke;stroke:white;stroke-width:2.5px}"
        "</style><main><h1>Online evidence coverage</h1>"
        '<p><span style="color:#bd4f0f">OSM</span> · '
        '<span style="color:#1269a4">Overture</span> · '
        '<span style="color:#167244">Matched records</span> · '
        '<span style="color:#694db0">Survey sections</span> · '
        '<span style="color:#a21369">Image positions, where available</span></p>'
        "<p>Solid reporting boundary and dashed extraction boundary. "
        "Points are mapped assertions. Walking entrances and current opening are unknown.</p>"
        f"<p>{escape(statuses)}</p>"
        + "\n".join(svg)
        + '<p><a href="https://www.openstreetmap.org/copyright">© OpenStreetMap contributors</a> · '
        '<a href="https://docs.overturemaps.org/attribution/">Overture Maps Foundation, including '
        "Meta, BrightQuery, Microsoft, Foursquare and other upstream sources</a> · "
        '<a href="https://kartaview.org/terms">© Grab and KartaView Contributors</a>'
        f"{mapillary_credit}</p></main></html>",
        encoding="utf-8",
    )


def run(data_dir, boundaries_path, release, *, offline, mapillary_path=None):
    processed = data_dir / "processed"
    root = data_dir / "enrichment"
    cache = root / "raw"
    root.mkdir(parents=True, exist_ok=True)
    network = gpd.read_parquet(processed / "edges.parquet")
    crs = network.crs
    if not crs or not crs.is_projected or any(a.unit_name != "metre" for a in crs.axis_info):
        raise ValueError("Walking network needs a projected CRS in metres")
    reporting, extraction, bbox = load_boundaries(boundaries_path, crs)
    reference = processed / "boundaries.geojson"
    if boundaries_path.resolve() != reference.resolve():
        _, baseline_extraction, _ = load_boundaries(reference, crs)
        if not baseline_extraction.covers(extraction):
            raise ValueError("Build the baseline walking extract for the larger area first")
    sections_file = data_dir / "survey" / "sections.geojson"
    if sections_file.exists():
        sections = gpd.read_file(sections_file).to_crs(crs)
        if boundaries_path.resolve() != reference.resolve():
            sections.geometry = sections.geometry.intersection(reporting)
            sections = sections.loc[sections.geometry.length > 0]
    else:
        sections = gpd.GeoDataFrame({"section_id": [], "geometry": []}, crs=crs)
    manifest = read_json(data_dir / "manifest.json")
    spatial_sources = {"osm": {"state": "available", "base_utc": manifest["osm_base_utc"]}}
    base = gpd.read_parquet(processed / "pois.parquet").to_crs(crs)
    places = osm_records(base, manifest["retrieved_utc"])
    try:
        extra, metadata = overture_extract(cache, bbox, release, offline=offline)
        extra = extra.to_crs(crs)
        extra = extra.loc[extra.geometry.representative_point().covered_by(extraction)]
        places.extend(overture_records(extra, metadata["retrieved_utc"]))
        spatial_sources["overture"] = {
            **metadata,
            "state": "available",
            "rows_in_extraction": len(extra),
        }
    except (ValueError, OSError, KeyError) as error:
        spatial_sources["overture"] = {
            "state": "unavailable",
            "reason": str(error),
            "release": release,
        }
    places = [row for row in places if extraction.covers(row["geometry"].representative_point())]
    groups, ambiguous = deduplicate(places)
    entities = make_entities(groups, reporting, network)
    summary = summarize_venues(places, entities, reporting)
    summary["ambiguous_unmerged_extraction"] = ambiguous
    summary["entities_in_extraction"] = len(entities)
    summary["records_extraction"] = dict(Counter(row["source"] for row in places))
    observed = sorted(
        row["source_updated_at"]
        for row in places
        if row["source"] == "overture"
        and reporting.covers(row["geometry"].representative_point())
        and row["source_updated_at"]
    )
    summary["overture_latest_upstream_update_range"] = (
        [observed[0], observed[-1]] if observed else None
    )
    summary["overture_records_with_upstream_update"] = len(observed)
    imagery = {}
    frames_for_map = {}

    def add_imagery(provider, snapshot):
        metrics, points = imagery_coverage(snapshot["frames"], sections, reporting, extraction, crs)
        imagery[provider] = {
            **metrics,
            "state": "measured",
            "retrieved_utc": snapshot["retrieved_utc"],
        }
        frames_for_map[provider] = points

    try:
        add_imagery("kartaview", kartaview_frames(cache, bbox, offline=offline))
    except (ValueError, OSError, KeyError) as error:
        imagery["kartaview"] = {"state": "unavailable", "reason": str(error)}
    if mapillary_path is None:
        imagery["mapillary"] = {"state": "pending_authorized_access"}
    else:
        try:
            add_imagery("mapillary", mapillary_export(mapillary_path, bbox))
        except (OSError, ValueError, KeyError, TypeError) as error:
            imagery["mapillary"] = {"state": "unavailable", "reason": str(error)}
    physical = network.drop_duplicates("segment_id")
    within = physical.geometry.intersection(reporting).length
    measured = []
    for i, row in enumerate(physical.to_dict("records")):
        length = float(within.iloc[i])
        if length:
            measured.append(
                {
                    **{
                        key: value if isinstance(value, str) else None for key, value in row.items()
                    },
                    "report_m": length,
                }
            )
    mapped = summarize_coverage(measured)
    mapped_lamps = sum(
        row.category == "street_lamp" and reporting.covers(row.geometry.representative_point())
        for row in base.itertuples()
    )
    infrastructure_metrics = {"state": "unavailable"}
    try:
        infrastructure, infra_meta = overture_extract(
            cache, bbox, release, offline=offline, feature_type="infrastructure"
        )
        infrastructure = infrastructure.to_crs(crs)
        points = infrastructure.geometry.representative_point()
        class_counts = Counter(infrastructure.loc[points.covered_by(reporting), "class"])
        extraction_counts = Counter(infrastructure.loc[points.covered_by(extraction), "class"])
        classes = (
            "street_lamp",
            "lighting",
            "pedestrian_crossing",
            "kerb",
            "gate",
            "bollard",
            "stop",
            "stop_position",
            "bus_stop",
            "platform",
        )
        infrastructure_metrics = {
            **infra_meta,
            "state": "measured",
            "evidence_kind": "mapped_assertion",
            "independent_of_osm": False,
            "classes_reporting": {key: class_counts[key] for key in classes},
            "classes_extraction": {key: extraction_counts[key] for key in classes},
        }
    except (OSError, KeyError, ValueError) as error:
        infrastructure_metrics["reason"] = str(error)
    spatial_sources["overture_infrastructure"] = infrastructure_metrics
    indicators = {
        "lighting_mapped_tag_pct": mapped.get("lighting", {}).get("known_pct"),
        "mapped_lamps": mapped_lamps,
        "sidewalk_mapped_tag_pct": mapped.get("sidewalk", {}).get("known_pct"),
        "dedicated_mapped_footpath_pct": mapped.get("mapped_footpath", {}).get("known_pct"),
        "verified_pedestrian_access_m": 0,
        "additional_verified_entrances": 0,
        "imagery_object_detections": None,
        "new_remotely_observed_street_conditions": 0,
        "evidence_types_used": [
            "mapped_assertion",
            "derived_proximity",
            "capture_metadata",
            "unknown",
        ],
    }
    report = {
        "query_bbox_wsen": list(bbox),
        "sources": spatial_sources,
        "places": summary,
        "imagery": imagery,
        "indicator_coverage": indicators,
    }
    as_frame(places, crs).to_parquet(root / "place_records.parquet", index=False)
    output = as_frame(entities, crs)
    output.to_parquet(root / "entities.parquet", index=False)
    field_layer = output.to_crs(WGS84)
    collection = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "geometry": mapping(row.geometry),
                "properties": {
                    "id": row.entity_id,
                    "sources": row.sources,
                    "category": row.category,
                },
            }
            for row in field_layer.itertuples()
        ],
    }
    write_json(root / "entities.geojson", collection)
    write_json(root / "coverage.json", report)
    status = " · ".join(
        f"{name}: {result['reporting_images']} reporting-area frames"
        if result["state"] == "measured"
        else f"{name}: {result['state'].replace('_', ' ')}"
        for name, result in imagery.items()
    )
    if spatial_sources["overture"]["state"] != "available":
        status += " · Overture unavailable"
    render_map(
        root / "enrichment-map.html",
        reporting,
        extraction,
        network.drop_duplicates("segment_id"),
        sections,
        entities,
        frames_for_map,
        status,
    )
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=Path("data/vesu"))
    parser.add_argument("--boundaries", type=Path)
    parser.add_argument("--release", required=True)
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--mapillary-export", type=Path)
    args = parser.parse_args()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}\.\d+", args.release):
        parser.error("Specify a pinned Overture release in YYYY-MM-DD.N format")
    report = run(
        args.data_dir,
        args.boundaries or args.data_dir / "processed/boundaries.geojson",
        args.release,
        offline=args.offline,
        mapillary_path=args.mapillary_export,
    )
    print(json.dumps(report, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
