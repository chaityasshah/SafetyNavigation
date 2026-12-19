"""Describe available contextual inputs without ranking any routes."""

import argparse
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit

import geopandas as gpd
import numpy as np
import pandas as pd
from shapely import STRtree
from shapely.geometry import shape

from safetynavigation.enrichment_sources import read_json, sha256_file, write_json
from safetynavigation.expanded_environment import validate_grid
from safetynavigation.expansion import extent
from safetynavigation.remote_features import NativeCells, transform_shape
from safetynavigation.stage_c_benchmark import PAIRS, request

MAIN = {"trunk", "primary", "secondary", "tertiary"}
OPEN_FACING = {"shop", "supermarket", "convenience", "food_drink"}
ASSISTANCE = {"clinic", "hospital", "pharmacy", "police", "public_facility", "transit"}
NEARBY_M = 35
SAMPLE_M = 10


def quantiles(values):
    values = pd.Series(values)
    finite = values.dropna()
    return {
        "n": len(finite),
        "missing": int(values.isna().sum()),
        **{
            label: round(float(finite.quantile(q)), 4) if len(finite) else None
            for label, q in (("p05", 0.05), ("median", 0.50), ("p95", 0.95))
        },
    }


def counts(tree, shapes):
    indices = tree.query(shapes, predicate="dwithin", distance=NEARBY_M)
    return np.bincount(indices[0], minlength=len(shapes))


def sequence_measures(line, tree):
    ends = np.r_[np.arange(0, line.length, SAMPLE_M), line.length]
    widths = np.diff(ends)
    points = [line.interpolate(m) for m in ends[:-1] + widths / 2]
    supported = counts(tree, points) > 0
    gap = longest = 0.0
    for width, present in zip(widths, supported, strict=True):
        gap = 0.0 if present else gap + width
        longest = max(longest, gap)
    return float(sum(widths[supported]) / line.length), float(longest)


def correlation(frame):
    # Rank first to avoid imposing a Gaussian model on counts and proportions.
    values = frame.rank().corr().round(4)
    return {
        key: {k: float(v) if pd.notna(v) else None for k, v in row.items()}
        for key, row in values.to_dict(orient="index").items()
    }


def run(root, base):
    local = urlsplit(base)
    if local.scheme != "http" or local.hostname not in {"127.0.0.1", "localhost"}:
        raise ValueError("Use a loopback Stage C preview")
    cfg = read_json(root / "manifest.json")["configuration"]
    crs = cfg["metric_crs"]
    reporting, extraction, _ = extent(cfg)
    product = root / "processed"
    environment = read_json(root / "environment-manifest.json")
    if environment["network_sha256"] != sha256_file(product / "edges.parquet"):
        raise ValueError("Environmental data and graph snapshot do not match")
    edges = gpd.read_parquet(
        product / "edges.parquet", columns=["segment_id", "geometry", "highway"]
    )
    edges = edges.drop_duplicates("segment_id")
    edges = edges.loc[edges.geometry.interpolate(0.5, normalized=True).covered_by(reporting)]
    environment_features = pd.read_parquet(
        product / "environment-segments.parquet",
        columns=[
            "segment_id",
            "viirs_avg_rad_length_weighted",
            "dw_built_mean_25m",
            "dw_trees_mean_25m",
            "building_area_fraction_25m",
        ],
    )
    edges = edges.merge(environment_features, on="segment_id", validate="one_to_one")

    entities = gpd.read_parquet(product / "entities.parquet")
    businesses = entities.loc[entities.category.isin(OPEN_FACING)]
    help_sites = entities.loc[entities.category.isin(ASSISTANCE)]
    business_tree = STRtree(list(businesses.geometry))
    help_tree = STRtree(list(help_sites.geometry))
    main_tree = STRtree(list(edges.loc[edges.highway.isin(MAIN)].geometry))
    midpoint = list(edges.geometry.interpolate(0.5, normalized=True))
    ids, distance = main_tree.query_nearest(midpoint, all_matches=False, return_distance=True)
    closest = np.full(len(edges), np.nan)
    closest[ids[0]] = distance
    edge_stats = pd.DataFrame(
        {
            "mapped_main_road": edges.highway.isin(MAIN),
            "main_road_nearness_100m": np.maximum(0, 1 - closest / 100),
            "mapped_establishments_35m": counts(business_tree, list(edges.geometry)),
            "mapped_assistance_35m": counts(help_tree, list(edges.geometry)),
            "viirs_native_radiance": edges.viirs_avg_rad_length_weighted,
            "built_probability": edges.dw_built_mean_25m,
            "tree_probability": edges.dw_trees_mean_25m,
            "built_footprint_share": edges.building_area_fraction_25m,
        }
    )

    viirs_path = root / "earth-engine" / environment["inputs"]["viirs"]["file"]
    viirs = NativeCells(
        validate_grid(viirs_path, "viirs", environment["receipt"], extraction, crs), crs
    )
    routes = []
    for i, (origin, destination) in enumerate(PAIRS, 1):
        status, result = request(
            base,
            "/api/v1/routes/compare",
            {
                "area_id": "vesu-expanded",
                "origin": origin,
                "destination": destination,
                "scenario": "late_night",
                "departure": "2026-11-30T23:00:00+05:30",
                "max_detour_pct": 30,
                "automatic_options": True,
            },
        )
        if status["status"] != 200:
            raise ValueError(f"Public benchmark pair {i} unavailable")
        for route in result["routes"]:
            line = transform_shape(shape(route["geometry"]), "EPSG:4326", crs)
            covered, gap = sequence_measures(line, business_tree)
            routes.append(
                {
                    "pair": i,
                    "distance_m": round(route["distance_m"], 2),
                    "main_road_share": route["main_road_share"],
                    "turns": route["turns"],
                    "mapped_businesses_per_km": round(
                        len(business_tree.query(line, predicate="dwithin", distance=NEARBY_M))
                        * 1000
                        / line.length,
                        3,
                    ),
                    "mapped_establishment_coverage": round(covered, 4),
                    "longest_gap_without_mapped_establishment_m": round(gap, 2),
                    "mapped_potential_assistance_within_35m": len(
                        help_tree.query(line, predicate="dwithin", distance=NEARBY_M)
                    ),
                    "viirs_native_radiance": viirs.measure(line)["avg_rad_length_weighted"],
                    "verified_illumination_score": route["illumination"]["score"],
                }
            )

    inside = entities.loc[entities.in_reporting_area]
    higher_built = edge_stats["built_probability"] >= edge_stats["built_probability"].median()
    return {
        "reporting_physical_segments": len(edges),
        "segment_distributions": {
            name: quantiles(edge_stats[name].astype(float)) for name in edge_stats
        },
        "segment_spearman": correlation(edge_stats),
        "mapped_schedules_by_business_state": dict(
            Counter(inside.loc[inside.category.isin(OPEN_FACING), "hours_state"])
        ),
        "assistance_counts": dict(
            Counter(inside.loc[inside.category.isin(ASSISTANCE), "category"])
        ),
        "share_with_nearby_business_below_or_above_median_built": [
            float((edge_stats.loc[mask, "mapped_establishments_35m"] > 0).mean())
            for mask in (~higher_built, higher_built)
        ],
        "public_routes": routes,
        "route_spearman": correlation(
            pd.DataFrame(routes).drop(columns=["pair", "verified_illumination_score"])
        ),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("data/vesu-expanded"))
    parser.add_argument("--base", default="http://127.0.0.1:8010")
    parser.add_argument("--output", type=Path, default=Path("outputs/stage-d-context-audit.json"))
    args = parser.parse_args()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    write_json(args.output, run(args.root, args.base))
