"""Build a separate, offline-replayable regional walking and establishment snapshot."""

import argparse
import json
from collections import Counter
from importlib.metadata import version
from math import ceil, floor
from pathlib import Path
from time import perf_counter

import geopandas as gpd
import osmnx as ox
from pyproj import CRS
from shapely.geometry import LineString, box

from safetynavigation.enrichment_sources import (
    SourceUnavailable,
    overture_extract,
    read_json,
    sha256_file,
    utc_now,
    write_json,
)
from safetynavigation.osm_features import WGS84, element_geometry, inventory_pois, walking_graph
from safetynavigation.pilot_boundaries import study_areas
from safetynavigation.place_matching import (
    as_frame,
    deduplicate,
    make_entities,
    osm_details,
    osm_records,
    overture_records,
)

FEATURE_TAGS = {
    "highway",
    "building",
    "barrier",
    "entrance",
    "amenity",
    "shop",
    "tourism",
    "office",
    "leisure",
    "healthcare",
    "public_transport",
    "railway",
    "name",
    "name:en",
    "name:gu",
    "addr:street",
    "residential",
    "place",
    "addr:housename",
    "addr:housenumber",
    "landuse",
    "access",
    "foot",
    "lit",
}


def extent(settings):
    crs = CRS.from_user_input(settings["metric_crs"])
    if not crs.is_projected or any(axis.unit_name != "metre" for axis in crs.axis_info):
        raise ValueError("Use a projected CRS with metre units")
    if settings["supported_radius_m"] != settings["report_radius_m"]:
        raise ValueError("Reporting and supported radii must agree")
    if settings["buffer_m"] <= 0:
        raise ValueError("A positive extraction buffer is required")
    config = dict(settings, export_radius_m=settings["report_radius_m"] + settings["buffer_m"])
    reporting, extraction = study_areas(config, crs)
    west, south, east, north = gpd.GeoSeries([extraction], crs=crs).to_crs(WGS84).total_bounds
    scale = 100_000
    bbox = (
        floor(west * scale) / scale,
        floor(south * scale) / scale,
        ceil(east * scale) / scale,
        ceil(north * scale) / scale,
    )
    return reporting, extraction, bbox


def extract_elements(source, bbox):
    import osmium

    envelope = box(*bbox)
    tagged_nodes = {}
    ways = {}
    relations = []
    reader = osmium.FileProcessor(source).with_locations()
    for item in reader:
        if item.is_node():
            lon, lat = item.location.lon, item.location.lat
            if bbox[0] <= lon <= bbox[2] and bbox[1] <= lat <= bbox[3]:
                tags = dict(item.tags)
                if FEATURE_TAGS.intersection(tags):
                    tagged_nodes[item.id] = {
                        "type": "node",
                        "id": item.id,
                        "lon": lon,
                        "lat": lat,
                        "tags": tags,
                    }
        elif item.is_way():
            points = [
                (node.ref, node.lon, node.lat) for node in item.nodes if node.location.valid()
            ]
            if len(points) < 2 or len(points) != len(item.nodes):
                continue
            xs, ys = zip(*[(lon, lat) for _, lon, lat in points], strict=True)
            if max(xs) < bbox[0] or min(xs) > bbox[2] or max(ys) < bbox[1] or min(ys) > bbox[3]:
                continue
            outline = LineString(zip(xs, ys, strict=True))
            if outline.is_ring:
                outline = element_geometry(
                    {
                        "type": "way",
                        "geometry": [{"lon": lon, "lat": lat} for _, lon, lat in points],
                    }
                )
            if not envelope.intersects(outline):
                continue
            ways[item.id] = {
                "type": "way",
                "id": item.id,
                "tags": dict(item.tags),
                "nodes": [ref for ref, _, _ in points],
                "geometry": [{"lon": lon, "lat": lat} for _, lon, lat in points],
            }
        elif item.is_relation():
            tags = dict(item.tags)
            if tags.get("type") == "multipolygon" and FEATURE_TAGS.intersection(tags):
                members = [(m.ref, m.role or "outer") for m in item.members if m.type == "w"]
                if members and all(ref in ways for ref, _ in members):
                    relations.append(
                        {
                            "type": "relation",
                            "id": item.id,
                            "tags": tags,
                            "members": [
                                {
                                    "type": "way",
                                    "ref": ref,
                                    "role": role,
                                    "geometry": ways[ref]["geometry"],
                                }
                                for ref, role in members
                            ],
                        }
                    )

    referenced_ways = {m["ref"] for rel in relations for m in rel["members"]}
    selected_ways = [
        way
        for ref, way in ways.items()
        if ref in referenced_ways or FEATURE_TAGS.intersection(way["tags"])
    ]
    for way in selected_ways:
        for ref, point in zip(way["nodes"], way["geometry"], strict=True):
            tagged_nodes.setdefault(ref, {"type": "node", "id": ref, **point})
    return [*tagged_nodes.values(), *selected_ways, *relations]


def replication_timestamp(pbf):
    import osmium

    reader = osmium.io.Reader(pbf)
    try:
        return reader.header().get("osmosis_replication_timestamp") or None
    finally:
        reader.close()


def osm_input(root, config, bbox, pbf):
    path = root / "osm-elements.json"
    checksum = sha256_file(pbf) if pbf else None
    if checksum is not None and checksum != config["osm_sha256"]:
        raise ValueError("Regional PBF checksum does not match the pinned configuration")
    if path.exists():
        data = read_json(path)
        if (
            data["bbox"] != list(bbox)
            or data["source"] != config["osm_url"]
            or config["osm_sha256"] != data["pbf_sha256"]
        ):
            raise ValueError("OSM extract belongs to a different source or geographical envelope")
        return data
    if pbf is None:
        raise ValueError("Pass the verified regional PBF for the first extraction")
    data = {
        "source": config["osm_url"],
        "bbox": bbox,
        "pbf_sha256": checksum,
        "reader_version": version("osmium"),
        "replication_timestamp_utc": replication_timestamp(pbf),
        "extracted_utc": utc_now(),
        "elements": extract_elements(pbf, bbox),
    }
    write_json(path, data)
    return data


def property_layer(elements, metric_crs, extraction):
    rows = []
    for row in elements:
        tags = row.get("tags", {})
        name, _, full_address = osm_details(tags)
        address = tags.get("addr:housenumber") or tags.get("addr:housename")
        named_property = name and (
            tags.get("building") or tags.get("landuse") == "residential" or tags.get("residential")
        )
        if not (address or named_property):
            continue
        geometry = element_geometry(row)
        if not geometry.is_empty:
            rows.append(
                {
                    "osm_key": f"{row['type']}/{row['id']}",
                    "name": name,
                    "address": full_address,
                    "house_number": tags.get("addr:housenumber"),
                    "street": tags.get("addr:street"),
                    "building": tags.get("building"),
                    "landuse": tags.get("landuse"),
                    "geometry": geometry,
                }
            )
    if not rows:
        return gpd.GeoDataFrame({"geometry": []}, crs=metric_crs)
    properties = gpd.GeoDataFrame(rows, crs=WGS84).to_crs(metric_crs)
    return properties.loc[properties.geometry.intersects(extraction)]


def build(config_path, root, pbf, *, online=False):
    start = perf_counter()
    config = read_json(config_path)
    reporting, extraction, bbox = extent(config)
    crs = config["metric_crs"]
    root.mkdir(parents=True, exist_ok=True)
    data = osm_input(root, config, bbox, pbf)
    elements = data["elements"]
    graph, _, excluded = walking_graph(elements, extraction, metric_crs=crs)
    if not graph.number_of_edges():
        raise ValueError("The expanded walking graph is empty")
    nodes, edges = ox.convert.graph_to_gdfs(graph)
    pois, unlocated = inventory_pois(elements, extraction, metric_crs=crs)
    processed = root / "processed"
    processed.mkdir(exist_ok=True)
    boundaries = gpd.GeoDataFrame(
        {"area": ["reporting", "buffered_extraction"]},
        geometry=[reporting, extraction],
        crs=crs,
    )
    boundaries.to_crs(WGS84).to_file(processed / "boundaries.geojson", driver="GeoJSON")
    for label, frame in (("nodes", nodes), ("edges", edges), ("pois", pois)):
        frame.to_parquet(processed / f"{label}.parquet")
    properties = property_layer(elements, crs, extraction)
    properties.to_parquet(processed / "osm-named-properties-and-addresses.parquet", index=False)
    records = osm_records(pois, data["extracted_utc"])
    source_status = {}
    for kind in ("place", "building", "address"):
        try:
            source, metadata = overture_extract(
                root / "overture",
                bbox,
                config["overture_release"],
                offline=not online,
                feature_type=kind,
            )
        except (SourceUnavailable, OSError, KeyError, ValueError) as error:
            source_status[kind] = {"status": "unavailable", "detail": str(error)}
            continue
        source = source.to_crs(crs)
        included = source.geometry.intersects(extraction)
        source = source.loc[included]
        source_status[kind] = {**metadata, "status": "available", "rows_in_extraction": len(source)}
        if kind == "place":
            records.extend(overture_records(source, metadata["retrieved_utc"]))
        else:
            source.to_parquet(processed / f"overture-{kind}.parquet", index=False)
    groups, ambiguous = deduplicate(records)
    entities = make_entities(groups, reporting, edges)
    as_frame(records, crs).to_parquet(processed / "place-records.parquet", index=False)
    as_frame(entities, crs).to_parquet(processed / "entities.parquet", index=False)
    counts = Counter()
    for element in elements:
        tags = element.get("tags", {})
        for key in (
            "building",
            "barrier",
            "entrance",
            "lit",
            "sidewalk",
            "opening_hours",
            "access",
        ):
            if key in tags:
                counts[key] += 1
        if "addr:housenumber" in tags:
            counts["numbered_address"] += 1
    result = {
        "schema_version": 1,
        "configuration": config,
        "bbox": bbox,
        "osm_source": {
            "replication_timestamp_utc": config["osm_replication_timestamp_utc"],
            **{key: value for key, value in data.items() if key != "elements"},
        },
        "osm_elements": dict(Counter(row["type"] for row in elements)),
        "osm_tag_counts_in_envelope": dict(counts),
        "osm_pois_without_usable_geometry": unlocated,
        "network_exclusions": excluded,
        "reporting_area_km2": reporting.area / 1e6,
        "extraction_area_km2": extraction.area / 1e6,
        "network_nodes": len(nodes),
        "osm_named_properties_and_addresses": len(properties),
        "cross_source_coordinate_disagreements_over_20_m": sum(
            any(
                other["source"] != group[0]["source"]
                and other["geometry"]
                .representative_point()
                .distance(group[0]["geometry"].representative_point())
                > 20
                for other in group[1:]
            )
            for group in groups
        ),
        "directed_edges": len(edges),
        "physical_segments": int(edges["segment_id"].nunique()),
        "poi_records": dict(Counter(row["source"] for row in records)),
        "deduplicated_entities": len(entities),
        "entities_in_reporting_area": sum(row["in_reporting_area"] for row in entities),
        "ambiguous_poi_merges": ambiguous,
        "overture": source_status,
        "output_files": {
            path.name: {"bytes": path.stat().st_size, "sha256": sha256_file(path)}
            for path in sorted(processed.iterdir())
            if path.is_file()
        },
        "build_seconds": round(perf_counter() - start, 2),
    }
    write_json(root / "manifest.json", result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=Path("config/vesu_expanded.json"))
    parser.add_argument("--output", type=Path, default=Path("data/vesu-expanded"))
    parser.add_argument("--pbf", type=Path)
    parser.add_argument("--online", action="store_true")
    args = parser.parse_args()
    print(json.dumps(build(args.config, args.output, args.pbf, online=args.online), indent=2))


if __name__ == "__main__":
    main()
