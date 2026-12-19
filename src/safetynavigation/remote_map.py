"""Render offline SVG layers from auditable remote-sensing inputs."""

from html import escape

import numpy as np
from rasterio.features import shapes
from shapely.geometry import shape

from safetynavigation.remote_features import LANDCOVER, transform_shape

COLORS = (
    "#4c91d1",
    "#297451",
    "#88a645",
    "#5a669e",
    "#ddaa55",
    "#b6a265",
    "#db8068",
    "#b7a7a0",
    "#eef6fa",
)


def write_map(path, title, crs, pilot, scope, cells, dynamic, footprints, segments, pois):
    left, bottom, right, top = scope.bounds
    scale = 750 / max(right - left, top - bottom)

    def xy(point):
        return ((point[0] - left) * scale + 25, (top - point[1]) * scale + 25)

    def path_data(geometry):
        if geometry.geom_type == "Polygon":
            return " ".join(path_data(ring) for ring in (geometry.exterior, *geometry.interiors))
        if geometry.geom_type in {"LineString", "LinearRing"}:
            coords = " L ".join(f"{x:.2f},{y:.2f}" for x, y in map(xy, geometry.coords))
            return f"M {coords}" + (" Z" if geometry.geom_type == "LinearRing" else "")
        if hasattr(geometry, "geoms"):
            return " ".join(path_data(piece) for piece in geometry.geoms)
        return ""

    def draw(geometry, style, title=None):
        data = path_data(geometry)
        hint = f"<title>{escape(title)}</title>" if title else ""
        return f'<path d="{data}" style="{style}" fill-rule="evenodd">{hint}</path>' if data else ""

    landcover = dynamic.bands["landcover"]
    categorical = np.where(np.isfinite(landcover), landcover, -1).astype("int16")
    dynamic_svg = []
    for geometry, value in shapes(categorical, transform=dynamic.affine):
        code = int(value)
        projected = transform_shape(shape(geometry), dynamic.crs, crs).intersection(scope)
        color = COLORS[code] if code >= 0 else "#cad1da"
        label = LANDCOVER[code] if code >= 0 else "No valid classification"
        dynamic_svg.append(draw(projected, f"fill:{color};stroke:none", label))

    grid_svg = []
    for geometry, row in zip(cells.cells, cells.records, strict=True):
        rad = row["avg_rad"]
        if rad is None:
            color = "#8c97a6"
        else:
            intensity = np.clip(rad / 75, 0, 1)
            color = f"rgb(255,{int(230 - 140 * intensity)},{int(160 - 125 * intensity)})"
        grid_svg.append(
            draw(
                geometry,
                f"fill:{color};fill-opacity:.55;stroke:#374759;stroke-width:1",
                f"{row['cell_id']} · avg_rad {rad} · cf_cvg {row['cf_cvg']}",
            )
        )

    building_svg = [
        draw(geom.intersection(scope), "fill:#435364;stroke:none") for geom in footprints.geometry
    ]
    road_svg = (
        [draw(line, "fill:none;stroke:#142b49;stroke-width:1.3") for line in segments.geometry]
        if segments is not None
        else []
    )
    poi_svg = []
    if pois is not None:
        for row in pois.itertuples():
            x, y = xy(row.geometry.representative_point().coords[0])
            label = escape(f"{row.category} · Overture mapped place · entrance unverified")
            poi_svg.append(
                f'<circle cx="{x:.1f}" cy="{y:.1f}" r="2.1" fill="#8644aa">'
                f"<title>{label}</title></circle>"
            )
    layers = [
        ("landcover", "Dynamic World land cover", dynamic_svg, True),
        ("buildings", "Historical building footprints", building_svg, True),
        ("viirs", "VIIRS native pixels", grid_svg, False),
        ("roads", "Mapped walking network", road_svg, True),
        ("pois", "Overture-sourced places", poi_svg, True),
    ]
    controls = " ".join(
        f'<label><input type="checkbox" data-layer="{key}" {"checked" if visible else ""}>'
        f"{label}</label>"
        for key, label, lines, visible in layers
        if lines
    )
    groups = "".join(
        f'<g id="{key}" style="display:{"inline" if visible else "none"}">'
        + "\n".join(lines)
        + "</g>"
        for key, _, lines, visible in layers
        if lines
    )
    boundary = draw(scope, "fill:none;stroke:#243a55;stroke-width:2;stroke-dasharray:6 5")
    boundary += draw(pilot, "fill:none;stroke:#161e30;stroke-width:2")
    legend = " · ".join(
        f'<span style="background:{color};padding:2px 4px">{name.replace("_", " ")}</span>'
        for color, name in zip(COLORS, LANDCOVER, strict=True)
    )
    path.write_text(
        '<!doctype html><html lang="en"><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        "<title>Remote-sensing context audit</title><style>"
        "body{margin:20px;color:#1d2a39;font:16px system-ui}"
        "main{max-width:900px;margin:auto}svg{width:100%;background:#eef2f6}"
        "g[hidden]{display:none}label{display:inline-block;margin:4px 12px 4px 0}"
        "</style><main>"
        f"<h1>{escape(title)} remote-sensing context</h1>"
        "<p>Solid line marks the reporting area. Dashed line marks the approximate export scope. "
        "Enable VIIRS to see the native cells. Grey denotes missing data. "
        "Map layers describe environmental context and mapped assertions.</p>"
        f'<p>{controls}</p><svg viewBox="0 0 800 800" role="img" aria-label="Offline context map">'
        + groups
        + boundary
        + f"</svg><p>{legend}</p>"
        "<p>© OpenStreetMap contributors (ODbL) · "
        "Overture Maps Foundation and upstream providers · "
        "VIIRS Earth Observation Group, Colorado School of Mines (public domain) · "
        "This dataset is produced for the Dynamic World Project by Google in partnership with "
        "National Geographic Society and the World Resources Institute (CC BY 4.0). "
        "Contains modified Copernicus Sentinel data. · "
        "Google Research Open Buildings (CC BY 4.0).</p>"
        '<script>for(const toggle of document.querySelectorAll("[data-layer]"))'
        '{toggle.addEventListener("change",()=>document.getElementById(toggle.dataset.layer)'
        '.style.display=toggle.checked?"inline":"none");}</script></main></html>',
        encoding="utf-8",
    )
