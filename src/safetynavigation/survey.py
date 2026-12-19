"""Export connected candidate survey sections and public-landmark route examples."""

import argparse
import json
from collections import defaultdict
from dataclasses import replace
from hashlib import sha256
from html import escape
from math import ceil
from pathlib import Path

import geopandas as gpd
from shapely import transform
from shapely.geometry import LineString, Point, mapping

from safetynavigation.routing import EPSILON, NOTICE, WalkingNetwork


def uncovered_intervals(start, end, covered):
    lo, hi = sorted((start, end))
    remainder = [(lo, hi)]
    for lower, upper in covered:
        remaining = []
        for left, right in remainder:
            if right <= lower or left >= upper:
                remaining.append((left, right))
            else:
                if left < lower:
                    remaining.append((left, lower))
                if right > upper:
                    remaining.append((upper, right))
        remainder = remaining
    if start > end:
        remainder = [(upper, lower) for lower, upper in reversed(remainder)]
    return [(left, right) for left, right in remainder if abs(right - left) > EPSILON]


def unique_trails(network, uses, covered):
    """Keep remaining pieces in walk order, breaking only at a gap between them."""
    trail = []
    for use in uses:
        for start, end in uncovered_intervals(use.start_m, use.end_m, covered[use.segment_id]):
            piece = replace(use, start_m=start, end_m=end)
            if trail:
                last = network.geometry_for(trail[-1]).coords[-1]
                first = network.geometry_for(piece).coords[0]
                if Point(last).distance(Point(first)) > EPSILON:
                    yield trail
                    trail = []
            trail.append(piece)
        covered[use.segment_id].append(tuple(sorted((use.start_m, use.end_m))))
    if trail:
        yield trail


def section_groups(trail, target_m):
    total = sum(use.length_m for use in trail)
    allocated = 0.0
    count = max(1, ceil(total / target_m))
    group = []
    size = total / count
    for use in trail:
        start = use.start_m
        sign = 1 if start < use.end_m else -1
        while allocated + abs(use.end_m - start) > size + EPSILON:
            end = start + sign * (size - allocated)
            if abs(end - start) > EPSILON:
                group.append(replace(use, start_m=start, end_m=end))
            if group:
                yield group
            group = []
            allocated = 0.0
            start = end
        if abs(use.end_m - start) > EPSILON:
            group.append(replace(use, start_m=start))
            allocated += abs(use.end_m - start)
    if group:
        yield group


def section_feature(network, index, pair_id, branch, group):
    coordinates = list(network.geometry_for(group[0]).coords)
    lengths = defaultdict(float)
    links = []
    for position, use in enumerate(group):
        if position:
            coordinates.extend(list(network.geometry_for(use).coords)[1:])
        lengths[network.graph[use.u][use.v][use.key]["highway"]] += use.length_m
        links.append(
            {
                "segment_id": use.segment_id,
                "way_id": use.way_id,
                "start_m": use.start_m,
                "end_m": use.end_m,
            }
        )
    geometry = LineString(coordinates)
    wgs84 = transform(geometry, network.unproject, interleaved=False)
    props = {
        "section_id": f"S{index:02}",
        "pair": pair_id,
        "branch": branch,
        "length_m": round(sum(lengths.values()), 3),
        "start_lon_lat": wgs84.coords[0],
        "end_lon_lat": wgs84.coords[-1],
        "road_class_metres": {key: round(length, 2) for key, length in sorted(lengths.items())},
        "links": links,
    }
    return {"type": "Feature", "geometry": mapping(wgs84), "properties": props}, geometry


def write_map(path, survey_id, sections, lines, landmarks, context):
    min_x, min_y, max_x, max_y = sections.total_bounds
    scale = 720 / max(max_x - min_x, max_y - min_y)
    offset_x = (800 - (max_x - min_x) * scale) / 2
    offset_y = (800 - (max_y - min_y) * scale) / 2

    def xy(point):
        x, y = point
        return (x - min_x) * scale + offset_x, (max_y - y) * scale + offset_y

    def polyline(line):
        return " ".join(f"{x:.2f},{y:.2f}" for x, y in map(xy, line.coords))

    palette = ("#115789", "#be4700", "#09745b", "#823995", "#34512d")
    colors = {name: palette[i] for i, name in enumerate(dict.fromkeys(sections["branch"]))}
    svg = ['<svg viewBox="0 0 800 800" width="800" height="800" aria-label="Candidate survey map">']
    for geometry in context:
        for line in geometry.geoms if geometry.geom_type == "MultiLineString" else [geometry]:
            if line.geom_type == "LineString":
                svg.append(f'<polyline points="{polyline(line)}" stroke="#ccd2d9" fill="none"/>')
    for row, line in zip(sections.itertuples(), lines, strict=True):
        color = colors[row.branch]
        start_x, start_y = xy(line.coords[0])
        mid_x, mid_y = xy(line.interpolate(0.5, normalized=True).coords[0])
        svg.append(
            f'<polyline points="{polyline(line)}" stroke="{color}" stroke-width="3" '
            f'fill="none"><title>{row.section_id} · {row.length_m:.1f} m</title></polyline>'
        )
        svg.append(f'<circle cx="{start_x:.1f}" cy="{start_y:.1f}" r="3" fill="{color}"/>')
        svg.append(f'<text x="{mid_x:.1f}" y="{mid_y - 4:.1f}">{row.section_id}</text>')
    for name, point in landmarks.values():
        x, y = xy(point.coords[0])
        svg.append(
            f'<circle cx="{x:.1f}" cy="{y:.1f}" r="5" fill="#151d27"><title>{escape(name)}'
            "</title></circle>"
        )
    svg.append('<text x="755" y="28">↑ N</text></svg>')
    rows = []
    for row in sections.itertuples():
        start = ", ".join(f"{v:.6f}" for v in row.start_lon_lat)
        end = ", ".join(f"{v:.6f}" for v in row.end_lon_lat)
        ways = ", ".join(str(value) for value in sorted({link["way_id"] for link in row.links}))
        rows.append(
            f"<tr><th>{row.section_id}</th><td>{escape(row.branch)}</td>"
            f"<td>{row.length_m:.1f}</td><td>{start}</td><td>{end}</td><td>{ways}</td></tr>"
        )
    legend = " · ".join(
        f'<span style="color:{color}">{escape(name)}</span>' for name, color in colors.items()
    )
    path.write_text(
        '<!doctype html><html lang="en"><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        "<title>Vesu candidate survey sections</title><style>body{font:16px system-ui;margin:24px}"
        "main{max-width:980px;margin:auto}svg{width:100%;height:auto;display:block;background:#f7f8fa}"
        "svg text{font: bold 11px system-ui;paint-order:stroke;stroke:white;stroke-width:3px}"
        "table{border-collapse:collapse}"
        "th,td{padding:6px;border-bottom:1px solid #ddd;text-align:left}"
        "</style><main><h1>Vesu candidate survey sections</h1>"
        f"<p>Survey ID <code>{survey_id}</code></p><p>{NOTICE} Section start points are marked.</p>"
        f"<p>{legend}</p>" + "\n".join(svg) + "<p>Landmark markers show the mapped network snap. "
        '<a href="https://www.openstreetmap.org/copyright">© OpenStreetMap contributors</a></p>'
        "<table><thead><tr><th>Section</th><th>Corridor</th><th>Metres</th>"
        "<th>Start lon, lat</th><th>End lon, lat</th><th>OSM ways</th></tr></thead><tbody>"
        + "\n".join(rows)
        + "</tbody></table></main></html>",
        encoding="utf-8",
    )


def build_survey(data_dir, config):
    processed = data_dir / "processed"
    network = WalkingNetwork.load(processed)
    pois = gpd.read_parquet(processed / "pois.parquet")
    boundaries = gpd.read_file(processed / "boundaries.geojson").to_crs(pois.crs)
    pilot = boundaries.loc[boundaries["area"] == "reporting"].geometry.iloc[0]
    landmarks = {}
    sections = []
    lines = []
    examples = []
    surveyed = defaultdict(list)
    for pair in config["pairs"]:
        coords = []
        labels = []
        for osm_id in (pair["origin_osm_id"], pair["destination_osm_id"]):
            poi = pois.loc[(pois["osm_id"] == osm_id) & pois["in_reporting_area"]].iloc[0]
            point = poi.geometry.representative_point()
            coords.append(network.unproject(point.x, point.y))
            labels.append(poi["name"])
        comparison = network.compare(
            *coords,
            alternatives=1,
            detour_limit=config["detour_limit"],
            candidate_limit=config["candidate_limit"],
        )
        if len(comparison.routes) != 2 or not all(
            pilot.buffer(0.01).covers(route.geometry) for route in comparison.routes
        ):
            raise ValueError(f"{pair['id']} needs two distinct routes inside the reporting polygon")
        for osm_id, label, snap in zip(
            (pair["origin_osm_id"], pair["destination_osm_id"]),
            labels,
            (comparison.origin, comparison.destination),
            strict=True,
        ):
            landmarks[osm_id] = (label, snap.point)
        exported = network.geojson(comparison)
        for index, (route, demo) in enumerate(
            zip(comparison.routes, exported["features"], strict=True)
        ):
            branch = f"{pair['id']}-{'A' if index == 0 else 'B'}"
            demo["properties"].update(
                {
                    "pair": pair["id"],
                    "corridor": branch,
                    "origin": labels[0],
                    "destination": labels[1],
                    "snap_distances_m": exported["snap_distances_m"],
                }
            )
            examples.append(demo)
            for trail in unique_trails(network, route.uses, surveyed):
                for group in section_groups(trail, config["section_max_m"]):
                    feature, line = section_feature(
                        network, len(sections) + 1, pair["id"], branch, group
                    )
                    sections.append(feature)
                    lines.append(line)

    snapshot = json.loads((data_dir / "manifest.json").read_text(encoding="utf-8"))[
        "response_sha256"
    ]
    fingerprint = json.dumps([snapshot, sections], sort_keys=True, allow_nan=False)
    survey_id = "vesu-" + sha256(fingerprint.encode()).hexdigest()[:12]
    out = data_dir / "survey"
    out.mkdir(parents=True, exist_ok=True)
    for filename, features in (("sections.geojson", sections), ("examples.geojson", examples)):
        payload = {
            "type": "FeatureCollection",
            "survey_id": survey_id,
            "snapshot_sha256": snapshot,
            "notice": NOTICE,
            "features": features,
        }
        (out / filename).write_text(
            json.dumps(payload, indent=2, allow_nan=False) + "\n", encoding="utf-8"
        )
    table = gpd.GeoDataFrame(
        [section["properties"] for section in sections], geometry=lines, crs=pois.crs
    )
    context = gpd.read_parquet(processed / "pilot_segments.parquet")
    write_map(out / "survey-map.html", survey_id, table, lines, landmarks, context.geometry)
    summary = {
        "survey_id": survey_id,
        "sections": len(sections),
        "surveyed_length_m": round(float(table.length_m.sum()), 1),
        "section_length_range_m": [float(table.length_m.min()), float(table.length_m.max())],
        "corridor_lengths_m": table.groupby("branch").length_m.sum().round(1).to_dict(),
    }
    (out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=Path("data/vesu"))
    parser.add_argument("--config", type=Path, default=Path("config/vesu_survey.json"))
    args = parser.parse_args()
    config = json.loads(args.config.read_text(encoding="utf-8"))
    print(json.dumps(build_survey(args.data_dir, config), indent=2))


if __name__ == "__main__":
    main()
