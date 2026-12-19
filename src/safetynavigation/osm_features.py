"""Transform OSM elements into an unsimplified pedestrian graph and POI inventory."""

import json
import re
from collections import defaultdict
from itertools import pairwise

import geopandas as gpd
import networkx as nx
from pyproj import Transformer
from shapely import transform
from shapely.geometry import GeometryCollection, LineString, Point, Polygon
from shapely.ops import polygonize, unary_union
from shapely.validation import make_valid

UTM = "EPSG:32643"
WGS84 = "EPSG:4326"
PROJECT = Transformer.from_crs(WGS84, UTM, always_xy=True).transform

DENIED = {"no", "private", "customers", "permit", "delivery"}
FOOT_ALLOWED = {"yes", "designated", "permissive", "official"}
NOT_WALKABLE = {
    "motorway",
    "motorway_link",
    "trunk",
    "trunk_link",
    "construction",
    "proposed",
    "abandoned",
    "razed",
    "disused",
    "raceway",
    "busway",
    "bus_guideway",
    "elevator",
    "platform",
}
BARRIERS = {"wall", "fence", "block", "gate", "lift_gate", "swing_gate", "chain"}
FOOD = {"cafe", "restaurant", "fast_food", "food_court", "bar", "pub", "ice_cream", "marketplace"}
HEALTH = {"pharmacy", "hospital", "clinic"}


def tags_json(tags):
    return json.dumps(tags, ensure_ascii=False, sort_keys=True)


def walkable(tags):
    if tags.get("area") == "yes" or tags.get("foot") in DENIED:
        return False
    if tags.get("highway") in NOT_WALKABLE - {"trunk", "trunk_link"}:
        return False
    if tags.get("foot") in FOOT_ALLOWED:
        return True
    return tags.get("access") not in DENIED and tags.get("highway") not in NOT_WALKABLE


def blocks_node(tags):
    if tags.get("foot") in FOOT_ALLOWED:
        return False
    return (
        tags.get("foot") in DENIED
        or tags.get("access") in DENIED
        or tags.get("locked") == "yes"
        or tags.get("barrier") in {"wall", "fence"}
    )


def directions(tags):
    direction = tags.get("oneway:foot")
    if direction in {"yes", "1", "true"}:
        return (1,)
    if direction == "-1":
        return (-1,)
    return (1, -1)


def walking_graph(elements, extraction, *, metric_crs=UTM):
    project = Transformer.from_crs(WGS84, metric_crs, always_xy=True).transform
    graph = nx.MultiDiGraph(crs=metric_crs)
    nodes = {element["id"]: element for element in elements if element["type"] == "node"}
    coords = {node_id: project(node["lon"], node["lat"]) for node_id, node in nodes.items()}
    excluded = defaultdict(int)
    physical = {}
    degenerate = 0
    next_virtual_id = -1

    for way in sorted(elements, key=lambda item: item["id"]):
        tags = way.get("tags", {})
        if way["type"] != "way" or not tags.get("highway"):
            continue
        if not walkable(tags):
            excluded[tags["highway"]] += 1
            continue
        for index, (u, v) in enumerate(pairwise(way["nodes"])):
            if u not in coords or v not in coords:
                raise ValueError(f"Walking way {way['id']} references a missing OSM node")
            line = LineString([coords[u], coords[v]])
            if not line.intersects(extraction):
                continue
            if line.length == 0:
                degenerate += 1
                continue
            segment_id = f"{way['id']}:{index}"
            ends = []
            for osm_id in (u, v):
                node_tags = nodes[osm_id].get("tags", {})
                node_id = osm_id
                if blocks_node(node_tags):
                    node_id = next_virtual_id
                    next_virtual_id -= 1
                x, y = coords[osm_id]
                graph.add_node(node_id, x=x, y=y, osm_id=osm_id, tags=tags_json(node_tags))
                ends.append(node_id)
            record = {
                "segment_id": segment_id,
                "way_id": way["id"],
                "from_osm": u,
                "to_osm": v,
                "length": line.length,
                "geometry": line,
                "highway": tags["highway"],
                "name": tags.get("name"),
                "lit": tags.get("lit"),
                "sidewalk": tags.get("sidewalk"),
                "sidewalk_left": tags.get("sidewalk:left"),
                "sidewalk_right": tags.get("sidewalk:right"),
                "sidewalk_both": tags.get("sidewalk:both"),
                "width": tags.get("width"),
                "lanes": tags.get("lanes"),
                "tags": tags_json(tags),
            }
            physical[segment_id] = record
            for direction in directions(tags):
                a, b = ends[::direction]
                geometry = line if direction == 1 else line.reverse()
                graph.add_edge(a, b, key=segment_id, **{**record, "geometry": geometry})

    return (
        graph,
        physical,
        {"excluded_ways_by_highway": dict(excluded), "degenerate_segments": degenerate},
    )


def poi_category(tags):
    amenity = tags.get("amenity")
    healthcare = tags.get("healthcare")
    if amenity in HEALTH or healthcare in HEALTH:
        return amenity if amenity in HEALTH else healthcare
    if amenity == "police":
        return "police"
    if amenity in FOOD:
        return "food_drink_market"
    if tags.get("shop") not in {None, "no", "vacant", "empty", "closed"}:
        return "shop"
    if (
        tags.get("public_transport") in {"platform", "station", "stop_position"}
        or tags.get("highway") == "bus_stop"
        or amenity == "bus_station"
        or tags.get("railway") in {"station", "halt", "tram_stop", "subway_entrance"}
    ):
        return "transit"
    if tags.get("highway") == "street_lamp":
        return "street_lamp"
    if tags.get("man_made") == "surveillance":
        return "surveillance"
    if tags.get("entrance") not in {None, "no"}:
        return "entrance"
    return None


def _way_geometry(coords):
    if len(coords) >= 4 and coords[0] == coords[-1]:
        return make_valid(Polygon(coords))
    return LineString(coords) if len(coords) >= 2 else GeometryCollection()


def element_geometry(element):
    if element["type"] == "node":
        return Point(element["lon"], element["lat"])
    if element["type"] == "way":
        return _way_geometry(
            [
                (point["lon"], point["lat"])
                for point in element.get("geometry", [])
                if point is not None
            ]
        )

    rings = defaultdict(list)
    points = []
    for member in element.get("members", []):
        coords = [
            (point["lon"], point["lat"])
            for point in member.get("geometry", [])
            if point is not None
        ]
        if len(coords) >= 2:
            rings[member["role"]].append(LineString(coords))
        elif member["type"] == "node" and "lon" in member and "lat" in member:
            points.append(Point(member["lon"], member["lat"]))
    outer = unary_union(list(polygonize(rings["outer"])))
    if not outer.is_empty:
        return outer.difference(unary_union(list(polygonize(rings["inner"]))))
    return GeometryCollection([*points, *(line for lines in rings.values() for line in lines)])


POI_COLUMNS = [
    "osm_type",
    "osm_id",
    "name",
    "category",
    "opening_hours",
    "hours_conflict",
    "osm_sources",
    "tags",
    "geometry",
]


def inventory_pois(elements, extraction, *, metric_crs=UTM):
    project = Transformer.from_crs(WGS84, metric_crs, always_xy=True).transform
    groups = defaultdict(list)
    unlocated = defaultdict(int)
    order = {"relation": 0, "way": 1, "node": 2}
    for element in sorted(elements, key=lambda item: (order[item["type"]], item["id"])):
        tags = element.get("tags", {})
        category = poi_category(tags)
        if category is None:
            continue
        geometry = transform(element_geometry(element), project, interleaved=False)
        if geometry.is_empty:
            unlocated[category] += 1
            continue
        if not extraction.covers(geometry.representative_point()):
            continue
        name = tags.get("name")
        hours = tags.get("opening_hours", "").strip() or None
        normalized = " ".join(name.casefold().split()) if name else ""
        key = (category, normalized)
        match = None
        if normalized:
            match = next(
                (
                    row
                    for row in groups[key]
                    if (
                        row["geometry"].equals(geometry)
                        or (geometry.geom_type == "Point" and row["geometry"].covers(geometry))
                    )
                ),
                None,
            )
        reference = f"{element['type']}/{element['id']}"
        if match is not None:
            match["osm_sources"].append(reference)
            if hours and match["opening_hours"] and hours != match["opening_hours"]:
                match["hours_conflict"] = True
            match["opening_hours"] = match["opening_hours"] or hours
            continue
        groups[key].append(
            {
                "osm_type": element["type"],
                "osm_id": element["id"],
                "name": name,
                "category": category,
                "opening_hours": hours,
                "hours_conflict": False,
                "osm_sources": [reference],
                "tags": tags_json(tags),
                "geometry": geometry,
            }
        )
    rows = [row for group in groups.values() for row in group]
    return gpd.GeoDataFrame(rows, columns=POI_COLUMNS, geometry="geometry", crs=metric_crs), dict(
        unlocated
    )


YES = {"yes", "both", "left", "right", "separate"}
NO = {"no", "none"}


def binary_status(value, positive, negative):
    if value is None or not value.strip():
        return "missing"
    if value.strip().lower() in positive:
        return "positive"
    if value.strip().lower() in negative:
        return "negative"
    return "other"


def sidewalk_status(row):
    statuses = [
        binary_status(row[key], YES, NO)
        for key in ("sidewalk", "sidewalk_left", "sidewalk_right", "sidewalk_both")
    ]
    if "positive" in statuses:
        return "positive"
    if statuses[0] == "negative" or statuses[3] == "negative" or statuses[1:3] == ["negative"] * 2:
        return "negative"
    if "other" in statuses or "negative" in statuses:
        return "other"
    return "missing"


def numeric_status(value, pattern):
    if value is None or not value.strip():
        return "missing"
    return (
        "positive"
        if re.fullmatch(pattern, value.strip())
        and float(value.strip().removesuffix("m").strip()) > 0
        else "other"
    )


def indicator_statuses(row):
    return {
        "lighting": binary_status(row["lit"], {"yes"}, {"no"}),
        "sidewalk": sidewalk_status(row),
        "mapped_footpath": "positive"
        if row["highway"] in {"footway", "pedestrian", "path", "steps"}
        else "missing",
        "road_class": "positive" if row["highway"] else "missing",
        "road_width": numeric_status(row["width"], r"\d+(?:\.\d+)?(?:\s*m)?"),
        "lanes": numeric_status(row["lanes"], r"\d+"),
    }


def summarize_coverage(segments):
    result = defaultdict(lambda: dict.fromkeys(("positive", "negative", "missing", "other"), 0.0))
    total = 0.0
    for row in segments:
        metres = row["report_m"]
        total += metres
        for indicator, status in indicator_statuses(row).items():
            result[indicator][status] += metres
    return {
        indicator: {
            "metres": {key: round(value, 2) for key, value in sizes.items()},
            "known_pct": round(100 * (sizes["positive"] + sizes["negative"]) / total, 2),
        }
        for indicator, sizes in result.items()
    }
