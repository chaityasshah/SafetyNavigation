"""Render the pilot map as self-contained HTML with no remote tiles or scripts."""

from html import escape

from shapely.geometry import LineString

POI_COLORS = {
    "shop": "#ffa86b",
    "food_drink_market": "#ffe08a",
    "pharmacy": "#d5a9ff",
    "hospital": "#ff95b1",
    "clinic": "#ff95b1",
    "police": "#97c5ff",
    "transit": "#86df9c",
    "street_lamp": "#ffffff",
    "entrance": "#8993a8",
    "surveillance": "#f6d1ff",
}
LIGHT_COLORS = {
    "positive": "#68e5e1",
    "negative": "#ef936b",
    "missing": "#76839b",
    "other": "#dfb0fa",
}
CORRIDOR_COLORS = ("#ff84b4", "#bcec91", "#f7d687", "#9dc7ff")


def write_map(path, pilot, segments, pois, corridors, metadata):
    min_x, _, _, max_y = pilot.bounds

    def coordinates(x, y):
        return f"{(x - min_x) * 0.53 + 20:.2f},{(max_y - y) * 0.53 + 20:.2f}"

    def lines(geometry):
        if geometry.geom_type == "LineString":
            yield " ".join(coordinates(x, y) for x, y in geometry.coords)
        elif hasattr(geometry, "geoms"):
            for piece in geometry.geoms:
                yield from lines(piece)

    def legend(items):
        return " · ".join(
            f'<span style="color:{color}">●</span> {escape(label)}' for label, color in items
        )

    svg = [
        '<svg viewBox="0 0 782 782" role="img" aria-label="Vesu OpenStreetMap coverage audit">',
        f'<polyline points="{next(lines(LineString(pilot.exterior.coords)))}" '
        'fill="#1c2536" stroke="#e3e9f2" stroke-width="2"/>',
    ]
    for row in segments.itertuples():
        color = LIGHT_COLORS[row.lighting_status]
        for points in lines(row.geometry):
            svg.append(
                f'<polyline points="{points}" fill="none" stroke="{color}" '
                f'stroke-width="2"><title>Way {row.way_id} · '
                f"lighting {row.lighting_status}</title></polyline>"
            )
    corridor_labels = []
    for color, row in zip(CORRIDOR_COLORS, corridors.itertuples()):
        corridor_labels.append((row.candidate, color))
        for points in lines(row.geometry):
            svg.append(
                f'<polyline points="{points}" fill="none" stroke="{color}" '
                f'stroke-width="6" stroke-opacity=".72" stroke-dasharray="6 4">'
                f"<title>{escape(row.candidate)}</title></polyline>"
            )
    for row in pois.itertuples():
        point = row.geometry.representative_point()
        x, y = coordinates(point.x, point.y).split(",")
        name = row.name if isinstance(row.name, str) and row.name else row.category
        label = f"{name} · {row.osm_type}/{row.osm_id}"
        svg.append(
            f'<circle cx="{x}" cy="{y}" r="4" fill="{POI_COLORS[row.category]}" '
            f'stroke="#111926"><title>{escape(label)}</title></circle>'
        )
    svg.extend(
        [
            '<path d="M26 747h106" stroke="#fff" stroke-width="2"/>'
            '<text x="26" y="765" fill="#fff" font-size="13">200 m</text>',
            '<text x="745" y="38" fill="#fff" font-size="17">↑ N</text>',
            "</svg>",
        ]
    )
    timestamp = escape(metadata["osm_base_utc"])
    path.write_text(
        '<!doctype html><html lang="en"><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        "<title>Vesu walking-network audit</title><style>"
        "body{background:#141a26;color:#edf1f8;font:16px system-ui;margin:24px}"
        "main{max-width:810px;margin:auto}svg{display:block;width:100%;height:auto}"
        "a{color:#9dc7ff}p{line-height:1.55}</style>"
        "<main><h1>Vesu walking-network audit</h1>"
        "<p>Reporting boundary and mapped conditions. Coloured dashed lines are "
        "candidate field corridors. Mapped features have not been field-verified.</p>"
        f"<p>Lighting · {legend(LIGHT_COLORS.items())}</p>"
        f"<p>Corridors · {legend(corridor_labels)}</p>"
        f"<p>Points of interest · {legend(POI_COLORS.items())}</p>"
        + "\n".join(svg)
        + f'<p>OSM snapshot {timestamp} · <a href="https://www.openstreetmap.org/copyright">'
        "© OpenStreetMap contributors (ODbL)</a></p></main></html>",
        encoding="utf-8",
    )
