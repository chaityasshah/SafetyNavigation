"""Export the locally replayed Stage F pair and aligned geography for the cinematic homepage."""

import json
from collections import Counter
from math import ceil
from pathlib import Path

import geopandas as gpd
import rasterio
from evaluate_stage_f import CLASSES, FIXTURE, OUT, load, read, request_for, route_key, timed
from rasterio.windows import from_bounds
from shapely import STRtree, line_interpolate_point, union_all
from shapely.geometry import LineString, Point

from safetynavigation.mapped_context import FRONTAGE_CATEGORIES, FRONTAGE_RADIUS_M, SAMPLE_M

ROOT = Path("data/vesu-expanded")
OUTPUT = Path("frontend/public/cinematic/vesu-f037.json")
PAIR_ID = "F037"
CAP = 20


def parts(geometry, kind):
    if geometry.geom_type == kind:
        if not geometry.is_empty:
            yield geometry
    elif hasattr(geometry, "geoms"):
        for part in geometry.geoms:
            yield from parts(part, kind)


def land_cover(bounds, xy):
    source = next((ROOT / "earth-engine").glob("*dynamic_world.tif"))
    with rasterio.open(source) as raster:
        assert raster.crs.to_epsg() == 32643
        assert "landcover" in raster.descriptions
        band = raster.descriptions.index("landcover") + 1
        window = from_bounds(*bounds, transform=raster.transform).round_offsets().round_lengths()
        values = raster.read(band, window=window, masked=True).filled(9).astype("uint8")
        assert values.max() <= 9
        transform = raster.window_transform(window)
        left, top = xy((transform.c, transform.f))
        right, bottom = xy(transform * (values.shape[1], values.shape[0]))
    return {
        "bounds": [left, top, right, bottom],
        "width": values.shape[1],
        "values": "".join(map(str, values.flat)),
    }


def export():
    runtime, router, network = load()
    fixture = read(FIXTURE)
    archive = read(OUT / "evaluation.json")
    pair = next(row for row in fixture["pairs"] if row["id"] == PAIR_ID)
    reference = next(row for row in archive["rows"] if (row["id"], row["cap"]) == (PAIR_ID, CAP))
    body, search, *_ = timed(runtime, router, request_for(runtime, pair["positions"], CAP))
    keys = [route_key(route, fixture["graph_sha256"]) for route in search.routes]
    assert keys == reference["route_ids"] and list(body.option_labels) == reference["shown"]
    assert body.illumination_winner is None and body.context_status == "offered"
    alternative = next(
        row for row in body.routes if "contextual" in body.option_labels[row.route_id]
    )
    results = [body.routes[0], alternative]
    chosen = [search.routes[keys.index(row.route_id)] for row in results]
    first, second = [route.geometry for route in chosen]
    assert first.coords[0] == second.coords[0] and first.coords[-1] == second.coords[-1]
    assert all(
        abs(route.length_m - row.distance_m) < 1e-5
        for route, row in zip(chosen, results, strict=True)
    )
    core = union_all([first, second])
    centre = core.envelope.centroid
    region = core.envelope.buffer(390, cap_style="square").envelope
    protected = core.buffer(1.8)

    def xy(coords):
        return [round(coords[0] - centre.x, 2), round(centre.y - coords[1], 2)]

    def line(geometry):
        return [xy(point) for point in geometry.coords]

    segments = {}
    junctions = Counter()
    for u, v, edge in network.graph.edges(data=True):
        segment = edge["segment_id"]
        geometry = network.lines[segment]
        if segment in segments or not geometry.intersects(region):
            continue
        highway = edge.get("highway", "")
        tier = (
            2
            if highway in CLASSES
            else int(highway in {"residential", "unclassified", "living_street", "service"})
        )
        segments[segment] = (tier, geometry)
        junctions.update((u, v))
    roads = [
        [tier, line(part)]
        for tier, geometry in segments.values()
        for part in parts(geometry.intersection(region), "LineString")
    ]
    nodes = [
        xy((network.graph.nodes[n]["x"], network.graph.nodes[n]["y"]))
        for n, count in junctions.items()
        if count >= 2
        and region.covers(Point(network.graph.nodes[n]["x"], network.graph.nodes[n]["y"]))
    ]

    # Every route coordinate must be supported by the actual displayed graph.
    graph_geometry = union_all([row[1] for row in segments.values()])
    assert all(
        route.geometry.difference(graph_geometry.buffer(0.02)).length < 0.02 for route in chosen
    )

    polygons = gpd.read_parquet(ROOT / "processed/environment-buildings.parquet").to_crs(32643)
    nearby = polygons.geometry.iloc[polygons.sindex.query(region, predicate="intersects")]
    buildings = []
    omitted = 0
    for geometry in nearby:
        if geometry.intersects(protected):
            omitted += 1
            continue
        for polygon in parts(geometry.intersection(region), "Polygon"):
            if polygon.area < 24:
                continue
            simplified = polygon.simplify(0.35, preserve_topology=True)
            if simplified.intersects(protected):
                simplified = polygon
            buildings.append(
                [line(simplified.exterior), *[line(ring) for ring in simplified.interiors]]
            )

    inventory = [
        (p.properties.category, Point(network.project(*p.geometry.coordinates)))
        for p in runtime.expanded_map.places
        if p.properties.name
        and p.properties.category in FRONTAGE_CATEGORIES
        and region.covers(Point(network.project(*p.geometry.coordinates)))
    ]
    points = STRtree([point for _, point in inventory])
    masks = [0] * len(inventory)
    route_records = []
    for index, (route, row) in enumerate(zip(chosen, results, strict=True)):
        arterial = []
        for use in route.uses:
            section = network.geometry_for(use)
            if network.graph.edges[use.u, use.v, use.key].get("highway") in CLASSES:
                arterial.append(line(section))
            positions = [
                start + min(SAMPLE_M, section.length - start) / 2
                for offset in range(ceil(section.length / SAMPLE_M))
                if (start := offset * SAMPLE_M) < section.length
            ]
            samples = line_interpolate_point(section, positions)
            for i in points.query(samples, predicate="dwithin", distance=FRONTAGE_RADIUS_M)[1]:
                masks[i] |= 1 << index
        route_records.append(
            {
                "id": row.route_id,
                "length": round(row.distance_m, 4),
                "mainRoad": round(row.main_road_share * 100, 4),
                "venueShare": round(row.mapped_context.establishment_share * 100, 4),
                "coordinates": line(route.geometry),
                "arterial": arterial,
            }
        )
    assert LineString(route_records[0]["coordinates"]).length > 0
    result = {
        "pair": PAIR_ID,
        "detourCap": CAP,
        "projection": "EPSG:32643",
        "origin": [centre.x, centre.y],
        "bounds": [
            *xy((region.bounds[0], region.bounds[3])),
            *xy((region.bounds[2], region.bounds[1])),
        ],
        "roads": roads,
        "nodes": nodes,
        "buildings": buildings,
        "venues": [
            [xy(point.coords[0]), mask] for (_, point), mask in zip(inventory, masks, strict=True)
        ],
        "environment": land_cover(region.bounds, xy),
        "routes": route_records,
        "conflictingFootprints": omitted,
        "physicalOverlap": reference["physical_overlap"],
        "geometricOverlap": reference["geometric_overlap"],
        "graphSnapshot": fixture["graph_sha256"],
    }
    OUTPUT.write_text(json.dumps(result, separators=(",", ":")) + "\n", encoding="utf-8")
    print(OUTPUT, OUTPUT.stat().st_size)
    print(
        "Roads, nodes, buildings, establishments, omitted =",
        len(roads),
        len(nodes),
        len(buildings),
        len(inventory),
        omitted,
    )
    print("Establishment sample flags:", Counter(masks))
    print(
        "Routes:",
        [(row["id"], row["length"], row["mainRoad"], row["venueShare"]) for row in route_records],
    )
    print(
        "Bounds:",
        result["bounds"],
        "origin/destination:",
        route_records[0]["coordinates"][0],
        route_records[0]["coordinates"][-1],
    )


if __name__ == "__main__":
    export()
