"""Write a local, metadata-only imagery coverage map without external assets."""

from html import escape

from safetynavigation.imagery_coverage import linear_parts

PALETTE = ("#714a97", "#9c4233", "#9a6515", "#47746d", "#617a30", "#286cb0", "#a2436b", "#143952")


def write_map(
    path,
    title,
    pilot,
    extraction,
    lines,
    frames,
    all_detail,
    recent_detail,
    routes,
    reference,
    *,
    extraction_lines,
):
    left, bottom, right, top = extraction.bounds
    scale = 750 / max(right - left, top - bottom)

    def xy(x, y):
        return (x - left) * scale + 25, (top - y) * scale + 25

    def line_tag(shape, color, width, label="", dash=None):
        points = " ".join(f"{x:.1f},{y:.1f}" for x, y in (xy(*p) for p in shape.coords))
        style = f"stroke:{color};stroke-width:{width}" + (
            f";stroke-dasharray:{dash}" if dash else ""
        )
        return (
            f'<polyline points="{points}" fill="none" style="{style}">'
            f"<title>{escape(label)}</title></polyline>"
        )

    road_shapes = []
    recent_shapes = []
    for (segment, geom), full, recent in zip(lines, all_detail, recent_detail, strict=True):
        label = f"{segment} · {full['covered_m']:.1f} m near any frame at 20 m"
        base = "#8895a4" if full["nearby_frames"] else "#ad694c"
        road_shapes.extend(line_tag(part, base, 1.3, label) for part in linear_parts(geom))
        if recent["nearby_frames"]:
            recent_shapes.extend(
                line_tag(part, "#006963", 2.1, segment) for part in linear_parts(geom)
            )
    years = sorted({frame.captured_at.year for frame in frames if frame.captured_at})
    colors = {year: PALETTE[i % len(PALETTE)] for i, year in enumerate(years)}
    points = []
    for frame in frames:
        x, y = xy(frame.point.x, frame.point.y)
        year = frame.captured_at.year if frame.captured_at else "unknown"
        color = colors.get(year, "#354357")
        points.append(
            f'<circle cx="{x:.1f}" cy="{y:.1f}" r="2.3" fill="{color}">'
            f"<title>Capture year {year}</title></circle>"
        )
    alternatives = []
    for route in routes:
        kind = route["kind"]
        alternatives.append(
            line_tag(
                route["geometry"],
                "#1764a0" if kind == "shortest" else "#813978",
                3,
                f"{route['pair_id']} {kind}",
                dash=None if kind == "shortest" else "6 3",
            )
        )
    context_shapes = [
        line_tag(part, "#c2cad1", 0.8, "Extraction walking context")
        for _, geom in extraction_lines
        for part in linear_parts(geom)
    ]
    layer_values = (
        ("extraction", "Extraction walking context", context_shapes, True),
        ("walk", "Walking network and historical gaps", road_shapes, True),
        ("recent", "Segments near captures from preceding 12 months", recent_shapes, True),
        ("frames", "Extraction-area captures by year", points, True),
        ("routes", "Archived route pairs", alternatives, False),
    )
    controls = " ".join(
        f'<label><input type="checkbox" data-layer="{key}" {"checked" if show else ""}>'
        f"{label}</label>"
        for key, label, _, show in layer_values
    )
    svg = [
        '<svg viewBox="0 0 800 800" role="img" aria-label="Mapillary coverage proxy map">',
        line_tag(extraction.exterior, "#203457", 2, "1 km extraction boundary", "6 4"),
        line_tag(pilot.exterior, "#203457", 2, "700 m reporting boundary"),
        *[
            f'<g id="{key}" style="display:{"inline" if show else "none"}">'
            + "\n".join(shapes)
            + "</g>"
            for key, _, shapes, show in layer_values
        ],
        "</svg>",
    ]
    legend = " · ".join(
        f'<span style="color:{color}">● {year}</span>' for year, color in colors.items()
    )
    path.write_text(
        '<!doctype html><html lang="en"><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        "<title>Street imagery coverage</title><style>"
        "body{margin:24px;font:16px system-ui;color:#213247}"
        "main{max-width:900px;margin:auto}svg{width:100%;background:#f6f8fb}"
        "label{display:inline-block;margin:4px 10px 4px 0}</style><main>"
        f"<h1>{escape(title)} imagery coverage</h1>"
        f"<p>Reference date {reference.isoformat()}. Dashed boundary is the extraction area. "
        "Solid boundary is the reporting area. Positions describe capture metadata only.</p>"
        "<p>Orange segments have no reporting-area frame within 20 m. Green segments have a "
        "frame within 20 m from the preceding 12 months. The highlighted segment can extend "
        "beyond the frame buffer. Blue lines show baselines. Dashed lines show alternatives.</p>"
        f"<p>{controls}</p><p>{legend}</p>"
        + "\n".join(svg)
        + '<p><a href="https://www.openstreetmap.org/copyright">© OpenStreetMap contributors</a> · '
        '<a href="https://www.mapillary.com/">Mapillary capture metadata</a></p>'
        '<script>for(const c of document.querySelectorAll("[data-layer]"))'
        '{c.addEventListener("change",()=>document.getElementById(c.dataset.layer)'
        '.style.display=c.checked?"inline":"none");}</script></main></html>',
        encoding="utf-8",
    )
