"""Build and report the Vesu walking-network and map-evidence audit."""

import argparse
import json
from collections import Counter
from itertools import combinations
from pathlib import Path

import geopandas as gpd
import networkx as nx
import osmnx as ox
from pyproj import Transformer
from shapely import STRtree, line_merge, transform
from shapely.geometry import Point, box

from safetynavigation.audit_map import write_map
from safetynavigation.osm_features import (
    PROJECT,
    UTM,
    WGS84,
    element_geometry,
    indicator_statuses,
    inventory_pois,
    summarize_coverage,
    walking_graph,
)
from safetynavigation.osm_snapshot import load_snapshot

ESTABLISHMENTS = {"shop", "food_drink_market", "pharmacy", "hospital", "clinic"}
POI_CATEGORIES = sorted(
    ESTABLISHMENTS | {"police", "transit", "street_lamp", "surveillance", "entrance"}
)
UNPROJECT = Transformer.from_crs(UTM, WGS84, always_xy=True).transform


def study_geometry(config):
    lon, lat = config["center_lon_lat"]
    radius = config["report_radius_m"]
    buffer = config["buffer_m"]
    if not (-180 <= lon <= 180 and -90 <= lat <= 90 and radius > 0 and buffer > 0):
        raise ValueError("Invalid study center, reporting radius or buffer")
    center = Point(PROJECT(lon, lat))
    pilot = center.buffer(radius, quad_segs=32)
    extraction = center.buffer(radius + buffer, quad_segs=32)
    downloaded = box(*config["download_bbox_lon_lat"])
    if not downloaded.covers(gpd.GeoSeries([extraction], crs=UTM).to_crs(WGS84).iloc[0]):
        raise ValueError("Buffered extraction area extends outside the download bbox")
    return center, pilot, extraction


def pilot_segments(physical, pilot):
    for row in physical.values():
        geometry = row["geometry"].intersection(pilot)
        if geometry.length:
            yield {
                **row,
                "geometry": geometry,
                "report_m": geometry.length,
                "lighting_status": indicator_statuses(row)["lighting"],
            }


def study_pois(pois, pilot):
    return pois.loc[pois.geometry.representative_point().covered_by(pilot)].copy()


def nearby_landmarks(elements, center):
    items = []
    for element in elements:
        name = element.get("tags", {}).get("name", "")
        if "platina" not in name.casefold() and name.casefold() != "reliance market":
            continue
        geometry = transform(element_geometry(element), PROJECT, interleaved=False)
        if not geometry.is_empty:
            point = geometry.representative_point()
            items.append(
                {
                    "name": name,
                    "osm_ref": f"{element['type']}/{element['id']}",
                    "distance_to_mapped_geometry_m": round(geometry.distance(center), 1),
                    "representative_lon_lat": UNPROJECT(point.x, point.y),
                }
            )
    return items


def connectivity(graph, pilot, physical):
    simple = ox.convert.to_digraph(graph, weight="length")
    components = sorted((len(c) for c in nx.weakly_connected_components(graph)), reverse=True)
    strong = max(nx.strongly_connected_components(simple), key=len)
    interior = [
        node
        for node in sorted(strong)
        if pilot.covers(Point(graph.nodes[node]["x"], graph.nodes[node]["y"]))
    ]
    junctions = [
        node
        for node in interior
        if len(set(simple.predecessors(node)) | set(simple.successors(node))) >= 3
    ]
    # Sample junctions near the four quadrants around the pilot center.
    a, b, c, d = pilot.bounds
    pairs = []
    if len(junctions) >= 4:
        anchors = [
            min(
                junctions,
                key=lambda node: (
                    (graph.nodes[node]["x"] - x) ** 2 + (graph.nodes[node]["y"] - y) ** 2
                ),
            )
            for x in (a + (c - a) * 0.25, a + (c - a) * 0.75)
            for y in (b + (d - b) * 0.25, b + (d - b) * 0.75)
        ]
        for source, target in combinations(dict.fromkeys(anchors), 2):
            example = example_alternative(simple, source, target, pilot)
            pairs.append(example)

    report_ids = set(physical)
    report_edges = [(u, v, edge) for u, v, edge in graph.edges(keys=True) if edge in report_ids]
    report_nodes = {node for u, v, _ in report_edges for node in (u, v)}
    # Multiple graph endpoints may refer to the same OSM barrier node.
    tagged_nodes = {data["osm_id"]: json.loads(data["tags"]) for _, data in graph.nodes(data=True)}
    conditional = [json.loads(row["tags"]) for row in physical.values()]
    geometries = [record["geometry"] for record in physical.values()]
    crossings = STRtree(geometries).query(geometries, predicate="crosses")
    return {
        "extraction_nodes": graph.number_of_nodes(),
        "extraction_directed_edges": graph.number_of_edges(),
        "report_touching_nodes": len(report_nodes),
        "report_interior_nodes": sum(
            pilot.covers(Point(graph.nodes[node]["x"], graph.nodes[node]["y"]))
            for node in report_nodes
        ),
        "report_directed_edges": len(report_edges),
        "weak_component_sizes": components,
        "largest_strong_component_nodes": len(strong),
        "mapped_barrier_nodes": sum("barrier" in tags for tags in tagged_nodes.values()),
        "split_barrier_endpoints": sum(node < 0 for node in graph),
        "mapped_crossing_nodes": sum(
            tags.get("highway") == "crossing" or "crossing" in tags
            for tags in tagged_nodes.values()
        ),
        "conditional_access_segments": sum(
            "foot:conditional" in tags or "access:conditional" in tags for tags in conditional
        ),
        "crossing_segment_pairs_without_shared_endpoint": int(sum(crossings[0] < crossings[1])),
        "example_pairs": pairs,
    }


def example_alternative(graph, source, target, pilot, *, include_paths=False):
    routes = nx.shortest_simple_paths(graph, source, target, weight="length")

    def distances(nodes):
        return {frozenset((u, v)): graph[u][v]["length"] for u, v in zip(nodes, nodes[1:])}

    baseline_nodes = next(routes)
    baseline = distances(baseline_nodes)
    shortest = sum(baseline.values())
    result = {
        "from_osm_node": source,
        "to_osm_node": target,
        "shortest_m": round(shortest, 1),
        "shortest_uses_buffer": any(
            not pilot.covers(graph[u][v]["geometry"])
            for u, v in zip(baseline_nodes, baseline_nodes[1:])
        ),
        "distinct_alternative": None,
    }
    if include_paths:
        result["paths"] = {"shortest": baseline_nodes}
    for _, candidate in zip(range(24), routes):
        alternative = distances(candidate)
        length = sum(alternative.values())
        if length > 1.5 * shortest:
            break
        shared = baseline.keys() & alternative.keys()
        overlap = sum(baseline[key] for key in shared) / min(length, shortest)
        if overlap <= 0.70:
            if include_paths:
                result["paths"]["alternative"] = candidate
            result["distinct_alternative"] = {
                "length_m": round(length, 1),
                "overlap_pct": round(100 * overlap, 1),
                "uses_buffer": any(
                    not pilot.covers(graph[u][v]["geometry"])
                    for u, v in zip(candidate, candidate[1:])
                ),
            }
            break
    return result


def choose_corridors(segments, pois):
    group = segments["name"].fillna(segments["way_id"].astype(str))
    venues = pois[pois["category"].isin(ESTABLISHMENTS)].geometry.representative_point()
    candidates = []
    for _, parts in segments.groupby(group, sort=True):
        metres = parts["report_m"].sum()
        if metres < 120:
            continue
        geometry = parts.geometry.union_all()
        nearby = int((venues.distance(geometry) <= 35).sum())
        names = parts["name"].dropna()
        name = names.iloc[0] if len(names) else None
        ways = sorted(int(value) for value in parts["way_id"].unique())
        classes = sorted(parts["highway"].unique())
        candidates.append(
            {
                "name": name,
                "osm_ways": ways,
                "report_m": round(metres, 1),
                "road_classes": classes,
                "mapped_establishments_within_35m": nearby,
                "geometry": geometry,
            }
        )

    remaining = candidates.copy()
    picked = []
    for label, eligible, sort_key in (
        (
            "Commercial frontage candidate",
            lambda c: c["mapped_establishments_within_35m"] > 0,
            lambda c: (-c["mapped_establishments_within_35m"], -c["report_m"]),
        ),
        (
            "Residential candidate",
            lambda c: "residential" in c["road_classes"],
            lambda c: -c["report_m"],
        ),
        (
            "Low mapped frontage candidate",
            lambda c: (
                bool({"residential", "service"} & set(c["road_classes"]))
                and not c["mapped_establishments_within_35m"]
            ),
            lambda c: -c["report_m"],
        ),
        (
            "Main-road crossing candidate",
            lambda c: bool({"primary", "secondary", "tertiary"} & set(c["road_classes"])),
            lambda c: -c["report_m"],
        ),
    ):
        possible = [value for value in remaining if eligible(value)]
        if possible:
            selected = min(possible, key=sort_key)
            remaining.remove(selected)
            merged = line_merge(selected["geometry"])
            longest = (
                max(merged.geoms, key=lambda line: line.length)
                if hasattr(merged, "geoms")
                else merged
            )
            anchor = longest.interpolate(0.5, normalized=True)
            if label == "Commercial frontage candidate":
                nearby_venues = venues[venues.distance(longest) <= 35]
                if len(nearby_venues):
                    anchor = longest.interpolate(
                        longest.project(min(nearby_venues, key=anchor.distance))
                    )
            section = selected["geometry"].intersection(anchor.buffer(150))
            nearby = int((venues.distance(section) <= 35).sum())
            picked.append(
                {
                    "candidate": label,
                    **selected,
                    "geometry": section,
                    "report_m": round(section.length, 1),
                    "mapped_establishments_within_35m": nearby,
                    "anchor_lon_lat": UNPROJECT(anchor.x, anchor.y),
                }
            )
    columns = [
        "candidate",
        "name",
        "osm_ways",
        "report_m",
        "road_classes",
        "mapped_establishments_within_35m",
        "anchor_lon_lat",
        "geometry",
    ]
    return gpd.GeoDataFrame(picked, columns=columns, geometry="geometry", crs=UTM)


def run_audit(elements, metadata, config, data_dir):
    center, pilot, extraction = study_geometry(config)
    graph, physical, topology = walking_graph(elements, extraction)
    rows = list(pilot_segments(physical, pilot))
    if not rows:
        raise ValueError("Snapshot contains no eligible walking segments inside the pilot")
    segments = gpd.GeoDataFrame(rows, geometry="geometry", crs=UTM)
    pois, unlocated = inventory_pois(elements, extraction)
    pilot_pois = study_pois(pois, pilot)
    pois["in_reporting_area"] = pois.index.isin(pilot_pois.index)
    nodes, edges = ox.convert.graph_to_gdfs(graph)
    corridors = choose_corridors(segments, pilot_pois)
    boundaries = gpd.GeoDataFrame(
        {"area": ["reporting", "buffered_extraction"]}, geometry=[pilot, extraction], crs=UTM
    )
    establishments = pilot_pois[pilot_pois.category.isin(ESTABLISHMENTS)]
    hours_known = int(establishments.opening_hours.notna().sum())
    hours_conflicts = int(establishments.hours_conflict.sum())
    counts = Counter(pilot_pois.category)
    quadrant_counts = {key: dict.fromkeys(POI_CATEGORIES, 0) for key in ("NE", "NW", "SE", "SW")}
    for poi in pilot_pois.itertuples():
        location = poi.geometry.representative_point()
        vertical = "N" if location.y >= center.y else "S"
        horizontal = "E" if location.x >= center.x else "W"
        quadrant_counts[vertical + horizontal][poi.category] += 1
    corridor_attributes = corridors.drop(columns="geometry").astype(object)
    corridor_attributes = corridor_attributes.where(corridor_attributes.notna(), None)
    report = {
        "provenance": metadata,
        "study": {
            **config,
            "metric_crs": UTM,
            "report_bounds_lon_lat": list(boundaries.iloc[[0]].to_crs(WGS84).total_bounds),
            "extraction_bounds_lon_lat": list(boundaries.iloc[[1]].to_crs(WGS84).total_bounds),
        },
        "landmarks": nearby_landmarks(elements, center),
        "network": {
            "extraction_physical_segments": len(physical),
            "extraction_unclipped_segment_m": round(
                sum(row["length"] for row in physical.values()), 2
            ),
            "report_physical_segments": len(rows),
            "report_physical_m": round(float(segments.report_m.sum()), 2),
            **topology,
            **connectivity(graph, pilot, {row["segment_id"]: row for row in rows}),
        },
        "coverage": summarize_coverage(rows),
        "poi_counts_reporting": {key: counts[key] for key in POI_CATEGORIES},
        "poi_counts_extraction": dict(Counter(pois.category)),
        "poi_counts_by_quadrant": quadrant_counts,
        "road_class_metres_reporting": segments.groupby("highway")["report_m"]
        .sum()
        .round(2)
        .to_dict(),
        "poi_geometries_unavailable": unlocated,
        "opening_hours": {
            "establishments": len(establishments),
            "tagged": hours_known,
            "conflicts": hours_conflicts,
            "tagged_pct": round(100 * hours_known / len(establishments), 2)
            if len(establishments)
            else None,
        },
        "corridors": corridor_attributes.to_dict("records"),
    }
    processed = data_dir / "processed"
    report_dir = data_dir / "reports"
    processed.mkdir(parents=True, exist_ok=True)
    report_dir.mkdir(parents=True, exist_ok=True)
    nodes.to_parquet(processed / "nodes.parquet")
    edges.to_parquet(processed / "edges.parquet")
    segments.to_parquet(processed / "pilot_segments.parquet", index=False)
    pois.to_parquet(processed / "pois.parquet", index=False)
    boundaries.to_crs(WGS84).to_file(processed / "boundaries.geojson", driver="GeoJSON")
    corridors.to_crs(WGS84).to_file(processed / "corridors.geojson", driver="GeoJSON")
    (data_dir / "manifest.json").write_text(
        json.dumps(
            {**metadata, "study": report["study"], "osmnx_version": ox.__version__}, indent=2
        )
        + "\n",
        encoding="utf-8",
    )
    (report_dir / "coverage.json").write_text(
        json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    write_map(report_dir / "audit-map.html", pilot, segments, pilot_pois, corridors, metadata)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=Path("data/vesu"))
    parser.add_argument("--offline", action="store_true")
    args = parser.parse_args()
    query = Path("config/vesu.overpassql").read_text(encoding="utf-8")
    config = json.loads(Path("config/vesu.json").read_text(encoding="utf-8"))
    elements, metadata = load_snapshot(
        query, args.data_dir / "raw" / "snapshot.json", offline=args.offline
    )
    run_audit(elements, metadata, config, args.data_dir)
    print(f"Audit written to {args.data_dir / 'reports'}")


if __name__ == "__main__":
    main()
