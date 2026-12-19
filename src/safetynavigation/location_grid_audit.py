"""Audit the expanded inventory on 500 m cells without changing routing or scoring."""

import argparse
import json
from collections import Counter
from html import escape
from pathlib import Path

import geopandas as gpd
import numpy as np
from shapely import STRtree, union_all
from shapely.geometry import Point, box, shape

from safetynavigation.api.access import mapped_records
from safetynavigation.api.config import Settings
from safetynavigation.api.pilots import load_runtime
from safetynavigation.context_design_audit import counts, sequence_measures
from safetynavigation.enrichment_sources import read_json, sha256_file
from safetynavigation.expanded_properties import recovered_housing
from safetynavigation.expansion import extent
from safetynavigation.location_inventory import RESIDENTIAL, osm_details, overture_residential
from safetynavigation.osm_features import PROJECT, UTM, element_geometry, poi_category
from safetynavigation.osm_search_refresh import search_osm_records
from safetynavigation.place_matching import overture_category
from safetynavigation.search_places import (
    alltheplaces_records,
    overture_frame,
    supplemental_category,
)

CATEGORIES = {
    "Residential societies": {"residential"},
    "Named properties": {"named_property", "building"},
    "Retail": {"shop", "convenience", "commercial_complex"},
    "Food and cafes": {"food_drink"},
    "Supermarkets and groceries": {"supermarket"},
    "Hospitals and clinics": {"hospital", "clinic"},
    "Pharmacies": {"pharmacy"},
    "Other commercial": {"other_commercial"},
    "Public landmarks": {"landmark", "public_facility", "police", "transit", "college", "school"},
    "Named streets": {"street"},
}


def label(category):
    return next((name for name, group in CATEGORIES.items() if category in group), "Other")


def cell_index(point, center):
    return (int((point.x - center.x) // 500), int((point.y - center.y) // 500))


def raw_counts(root, reporting, boundary, center):
    rows = []
    core = root / "data/vesu-expanded"
    places = overture_frame(core, boundary)
    named_property = {
        row["source_id"]: row["category"]
        for row in [*recovered_housing(places, reporting), *overture_residential(places, reporting)]
    }
    for record in places.itertuples():
        taxonomy = record.taxonomy if isinstance(record.taxonomy, dict) else {}
        hierarchy = taxonomy.get("hierarchy")
        tax = {**taxonomy, "hierarchy": list(hierarchy) if hierarchy is not None else []}
        names = record.names if isinstance(record.names, dict) else {}
        basic = record.basic_category if isinstance(record.basic_category, str) else None
        category = supplemental_category({basic, tax.get("primary")}) or overture_category(
            basic, tax
        )
        rows.append(
            (
                "overture_places",
                record.geometry,
                named_property.get(str(record.id), category),
                bool(names.get("primary")),
            )
        )
    for item in search_osm_records(root, mapped_records(root, "vesu-expanded")).values():
        tags = item.get("tags", {})
        name, _, _ = osm_details(tags)
        category = supplemental_category(
            {tags.get(key) for key in ("amenity", "shop", "leisure", "tourism", "healthcare")}
        ) or poi_category(tags)
        if not category:
            if tags.get("landuse") == "residential" or tags.get("building") in RESIDENTIAL:
                category = "residential"
            elif tags.get("building"):
                category = "building"
            elif tags.get("highway") and name:
                category = "street"
        if not category and not name:
            continue
        geom = element_geometry(item)
        if not geom.is_empty:
            point = geom.representative_point()
            rows.append(("osm_features", Point(*PROJECT(point.x, point.y)), category, bool(name)))
    buildings = gpd.read_parquet(core / "processed/overture-building.parquet").to_crs(UTM)
    for item in buildings.itertuples():
        names = item.names if isinstance(item.names, dict) else {}
        rows.append(
            (
                "overture_buildings",
                item.geometry.representative_point(),
                "residential" if item.subtype == "residential" else "building",
                bool(names.get("primary")),
            )
        )
    for venue in alltheplaces_records(core, boundary):
        rows.append(("alltheplaces", venue["geometry"], venue["category"], True))
    tally = Counter()
    common_tally = Counter()
    common = gpd.read_file(root / "data/vesu/processed/boundaries.geojson").to_crs(UTM)
    old = common.loc[common["area"] == "reporting"].geometry.iloc[0]
    for source, location, category, named in rows:
        if reporting.covers(location):
            x, y = cell_index(location, center)
            tally[x, y, source, label(category), named] += 1
            if old.covers(location):
                common_tally[source, label(category), named] += 1
    return tally, {"|".join(map(str, key)): total for key, total in common_tally.items()}


def measure_development(grid, buildings_path, raster_path):
    import rasterio
    from rasterio.features import rasterize

    with rasterio.open(raster_path) as source:
        values = source.read(source.descriptions.index("built") + 1, masked=True)
        ids = rasterize(
            [(cell, i) for i, cell in enumerate(grid, 1)],
            out_shape=values.shape,
            transform=source.transform,
            dtype="uint16",
        )
    footprints = list(gpd.read_parquet(buildings_path, columns=["geometry"]).to_crs(UTM).geometry)
    index = STRtree(footprints)
    result = []
    for i, cell in enumerate(grid, 1):
        use = ids == i
        pixels = values[use].compressed()
        pieces = [
            footprints[j].intersection(cell) for j in index.query(cell, predicate="intersects")
        ]
        footprint_area = union_all(pieces).area
        result.append(
            {
                "built_mean": float(pixels.mean()) if pixels.size else None,
                "built_valid_pixels": int(pixels.size),
                "grid_pixels": int(use.sum()),
                "footprint_area_m2": round(footprint_area, 2),
            }
        )
    return result


def draw_svg(path, cells):
    content = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="960" height="1160" viewBox="0 0 960 1160">',
        '<rect width="960" height="1160" fill="#101923"/>',
        '<g font-family="sans-serif" fill="#ecf4fa">',
        '<text x="28" y="37" font-size="24">Vesu location inventory by 500 m cell</text>',
        '<text x="28" y="61" font-size="14">Named searchable records per cell.</text>',
    ]
    for i, title in enumerate(CATEGORIES):
        x, y = 27 + (i % 4) * 234, 95 + (i // 4) * 250
        peak = max(1, max(c["searchable"].get(title, 0) for c in cells))
        content.append(f'<text x="{x}" y="{y}" font-size="14">{escape(title)} (max {peak})</text>')
        for c in cells:
            gx, gy = c["cell"]
            n = c["searchable"].get(title, 0)
            alpha = (n / peak) ** 0.45
            color = (
                "#243341"
                if not n
                else f"rgb({40 + int(35 * alpha)},{73 + int(132 * alpha)},{96 + int(133 * alpha)})"
            )
            xx, yy = x + 10 * (gx + 10), y + 29 + 10 * (9 - gy)
            content.append(f'<rect x="{xx}" y="{yy}" width="9" height="9" fill="{color}"></rect>')
        content.append(f'<path d="M{x + 100} {y + 29}V{y + 229}" stroke="#8599ab" opacity=".6"/>')
    for i, (title, field) in enumerate(
        (
            ("Dynamic World built probability", "built_mean"),
            ("Building footprint area per cell", "footprint_area_m2"),
        )
    ):
        x, y = 495 + i * 234, 595
        peak = 1 if i == 0 else max(c[field] for c in cells)
        content.append(f'<text x="{x}" y="{y}" font-size="13">{title}</text>')
        for c in cells:
            gx, gy = c["cell"]
            if (value := c[field]) is None:
                continue
            alpha = (value / peak) ** 0.65
            xx, yy = x + 10 * (gx + 10), y + 29 + 10 * (9 - gy)
            color = f"rgb({50 + int(180 * alpha)},{63 + int(102 * alpha)},{68 + int(48 * alpha)})"
            content.append(f'<rect x="{xx}" y="{yy}" width="9" height="9" fill="{color}"></rect>')
        content.append(f'<path d="M{x + 100} {y + 29}V{y + 229}" stroke="#8599ab" opacity=".6"/>')
    content.append(
        '<text x="28" y="925" font-size="13">Dark cells contain zero mapped records.</text>'
    )
    content.append('<text x="28" y="948" font-size="13">Satellite context.</text></g></svg>')
    path.write_text("\n".join(content), encoding="utf-8")


def contextual_review(index, core, reporting, path):
    """Generate a candidate contextual GeoParquet separate from the current Stage D inputs."""
    edges = gpd.read_parquet(core / "processed/edges.parquet", columns=["segment_id", "geometry"])
    edges = edges.drop_duplicates("segment_id")
    edges = edges.loc[edges.geometry.interpolate(0.5, normalized=True).covered_by(reporting)].copy()
    business = {"shop", "food_drink", "supermarket", "commercial_complex", "convenience"}
    assistance = {"clinic", "hospital", "pharmacy", "police"}

    def tree(categories):
        return STRtree(
            [
                Point(*PROJECT(*p.geometry.coordinates))
                for p in index.places
                if p.properties.name and p.properties.category in categories
            ]
        )

    venues, help_sites = tree(business), tree(assistance)
    edges["mapped_establishments_35m"] = counts(venues, list(edges.geometry))
    nearest, distances = help_sites.query_nearest(
        list(edges.geometry), all_matches=False, return_distance=True
    )
    assistance_distances = np.full(len(edges), np.nan)
    assistance_distances[nearest[0]] = distances
    edges["mapped_assistance_straight_line_m"] = assistance_distances
    shares, gaps = zip(*(sequence_measures(line, venues) for line in edges.geometry), strict=True)
    edges["fraction_with_mapped_establishment_35m"] = shares
    edges["longest_sampled_gap_m"] = gaps
    edges.drop(columns="geometry").to_parquet(path, index=False)
    return {
        "segments": len(edges),
        "covered_segments": int((edges.mapped_establishments_35m > 0).sum()),
        "graph_sha256": sha256_file(core / "processed/edges.parquet"),
    }


def run(root, baseline, out):
    core = root / "data/vesu-expanded"
    config = read_json(core / "manifest.json")["configuration"]
    reporting, _, _ = extent(config)
    center = Point(*PROJECT(*config["center_lon_lat"]))
    runtime = load_runtime(Settings(root=root, include_expanded=True))
    index = runtime.expanded_map
    boundary = shape(runtime.contexts["vesu-expanded"].boundary.model_dump())
    baseline_rows = json.loads(baseline.read_text(encoding="utf-8"))
    raw, common_raw = raw_counts(root, reporting, boundary, center)
    search = Counter()
    for p in baseline_rows:
        props = p["properties"]
        if props["name"]:
            xy = cell_index(Point(*PROJECT(*p["geometry"]["coordinates"])), center)
            search[xy, "before", label(props["category"])] += 1
    display_ids = {p.properties.entity_id for p in index.visible}
    for p in index.places:
        props = p.properties
        if props.name:
            xy = cell_index(Point(*PROJECT(*p.geometry.coordinates)), center)
            search[xy, "searchable", label(props.category)] += 1
            if props.entity_id in display_ids:
                search[xy, "renderable", label(props.category)] += 1
    for key, parquet in (
        ("processed_venue_records", "place-records"),
        ("processed_venue_entities", "entities"),
        ("processed_osm_properties", "osm-named-properties-and-addresses"),
    ):
        frame = gpd.read_parquet(core / f"processed/{parquet}.parquet").to_crs(UTM)
        for row in frame.itertuples():
            p = row.geometry.representative_point()
            if reporting.covers(p):
                search[cell_index(p, center), key, label(getattr(row, "category", None))] += 1
    cell_shapes, cells = [], []
    keys = (
        "before",
        "searchable",
        "renderable",
        "processed_venue_records",
        "processed_venue_entities",
        "processed_osm_properties",
    )
    for i in range(-10, 10):
        for j in range(-10, 10):
            x, y = center.x + i * 500, center.y + j * 500
            region = reporting.intersection(box(x, y, x + 500, y + 500))
            if region.area <= 0:
                continue
            cell_shapes.append(region)
            cells.append(
                {
                    "cell": [i, j],
                    "area_m2": region.area,
                    "raw": {
                        "|".join(map(str, (kind, category, named))): n
                        for (rx, ry, kind, category, named), n in raw.items()
                        if (rx, ry) == (i, j)
                    },
                    **{
                        key: {
                            cat: n
                            for (xy, stage, cat), n in search.items()
                            if xy == (i, j) and stage == key
                        }
                        for key in keys
                    },
                }
            )
    develop = measure_development(
        cell_shapes,
        core / "processed/environment-buildings.parquet",
        next((core / "earth-engine").glob("*dynamic_world.tif")),
    )
    for cell, values in zip(cells, develop, strict=True):
        cell.update(values)
    summary = {}
    for half in ("west", "east"):
        subset = [cell for cell in cells if (cell["cell"][0] < 0) == (half == "west")]
        sum_by = {}
        for stage in (*keys, "raw"):
            counter = Counter()
            for cell in subset:
                counter.update(cell[stage])
            sum_by[stage] = dict(counter)
        pixels = sum(c["built_valid_pixels"] for c in subset)
        summary[half] = {
            **sum_by,
            "area_km2": round(sum(c["area_m2"] for c in subset) / 1e6, 3),
            "mean_built": sum((c["built_mean"] or 0) * c["built_valid_pixels"] for c in subset)
            / pixels
            if pixels
            else None,
            "footprint_km2": round(sum(c["footprint_area_m2"] for c in subset) / 1e6, 3),
        }
    draw_svg(out / "coverage-500m.svg", cells)
    context = contextual_review(index, core, reporting, out / "context-location-review.parquet")
    (out / "coverage-500m.json").write_text(
        json.dumps(
            {
                "summary": summary,
                "common_footprint_raw": common_raw,
                "context": context,
                "cells": cells,
            },
            indent=2,
        ),
        encoding="utf-8",
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    run(args.root, args.baseline, args.out)


if __name__ == "__main__":
    main()
