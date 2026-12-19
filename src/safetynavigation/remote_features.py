"""Native-grid raster and vector context metrics. Outputs are environmental proxies."""

from dataclasses import dataclass
from math import ceil, floor

import geopandas as gpd
import numpy as np
import rasterio
from pyproj import CRS, Transformer
from rasterio.features import geometry_mask
from rasterio.transform import array_bounds
from rasterio.warp import Resampling, calculate_default_transform, reproject
from rasterio.windows import Window, from_bounds
from rasterio.windows import transform as window_transform
from shapely import STRtree, transform, union_all
from shapely.geometry import box

WGS84 = "EPSG:4326"
BANDS = {
    "viirs": ("avg_rad", "cf_cvg"),
    "dynamic_world": ("landcover", "built", "trees", "grass", "bare", "observation_count"),
}
LANDCOVER = (
    "water",
    "trees",
    "grass",
    "flooded_vegetation",
    "crops",
    "shrub_and_scrub",
    "built",
    "bare",
    "snow_and_ice",
)


def transform_shape(shape, source, target):
    if CRS.from_user_input(source) == CRS.from_user_input(target):
        return shape
    operation = Transformer.from_crs(source, target, always_xy=True)
    return transform(shape, operation.transform, interleaved=False)


def check_file(path):
    if not path.is_file():
        raise FileNotFoundError(f"Missing remote-sensing input: {path}")


def value_stats(values, *, mean=True):
    if not len(values):
        return {"min": None, "max": None, "mean": None}
    return {
        "min": float(values.min()),
        "max": float(values.max()),
        "mean": float(values.mean(dtype="float64")) if mean else None,
    }


def area_fraction(container, scope):
    return min(1.0, container.intersection(scope).area / scope.area) if scope.area else 0.0


@dataclass
class RasterGrid:
    kind: str
    crs: CRS
    affine: object
    bands: dict
    metadata: dict

    @property
    def shape(self):
        return next(iter(self.bands.values())).shape

    @property
    def bounds(self):
        return array_bounds(*self.shape, self.affine)

    def reproject_band(self, name, target_crs, *, resolution=None):
        """Explicit nearest-neighbour raster alignment for supported non-VIIRS layers."""
        if self.kind == "viirs":
            raise ValueError("VIIRS analytical values must stay on their native grid")
        projected, width, height = calculate_default_transform(
            self.crs, target_crs, self.shape[1], self.shape[0], *self.bounds, resolution=resolution
        )
        result = np.full((height, width), np.nan, dtype="float32")
        reproject(
            self.bands[name],
            result,
            src_transform=self.affine,
            src_crs=self.crs,
            src_nodata=np.nan,
            dst_transform=projected,
            dst_crs=target_crs,
            dst_nodata=np.nan,
            resampling=Resampling.nearest,
        )
        return result, projected


def load_raster(path, kind, expected_grid=None):
    check_file(path)
    with rasterio.open(path) as src:
        if (
            not src.crs
            or src.count != len(BANDS[kind])
            or set(src.descriptions) != set(BANDS[kind])
        ):
            raise ValueError(f"{path.name}: missing CRS or unexpected bands {src.descriptions}")
        affine = src.transform
        if affine.b != 0 or affine.d != 0 or affine.a <= 0 or affine.e >= 0:
            raise ValueError(f"{path.name}: expected a north-up raster")
        crs = CRS.from_user_input(src.crs)
        if expected_grid and (
            crs != CRS.from_user_input(expected_grid["crs"])
            or not np.allclose(src.res, expected_grid["resolution"], rtol=0, atol=1e-9)
        ):
            raise ValueError(f"{path.name}: CRS/resolution differs from the declared export grid")
        bands = {}
        summaries = {}
        for index, name in enumerate(src.descriptions, start=1):
            source = src.read(index, masked=True).astype("float32")
            declared_mask = np.ma.getmaskarray(source)
            nonfinite = ~np.isfinite(source.data)
            array = source.filled(np.nan)
            array[nonfinite] = np.nan
            valid = array[np.isfinite(array)]
            if name == "landcover" and np.any((valid < 0) | (valid > 8) | (valid % 1 != 0)):
                raise ValueError(f"{path.name}: unexpected classification code")
            if name in {"built", "trees", "grass", "bare"} and np.any((valid < 0) | (valid > 1)):
                raise ValueError(f"{path.name}: probability outside [0, 1]")
            if name in {"cf_cvg", "observation_count"} and np.any((valid < 0) | (valid % 1 != 0)):
                raise ValueError(f"{path.name}: unexpected observation count")
            summaries[name] = {
                "valid_pixels": int(valid.size),
                "missing_pixels": int(array.size - valid.size),
                "gdal_masked_pixels": int(declared_mask.sum()),
                "undeclared_nonfinite_pixels": int((nonfinite & ~declared_mask).sum()),
                **value_stats(valid, mean=name != "landcover"),
            }
            if name == "landcover":
                summaries[name]["pixels_by_class"] = landcover_counts(valid)
            bands[name] = array
        metadata = {
            "width": src.width,
            "height": src.height,
            "crs": crs.to_string(),
            "resolution_xy": list(src.res),
            "bounds_native": list(src.bounds),
            "affine": list(affine)[:6],
            "band_descriptions": list(src.descriptions),
            "declared_nodata": [
                value if value is None or np.isfinite(value) else "NaN" for value in src.nodatavals
            ],
            "dtype": list(src.dtypes),
            "bands": summaries,
        }
        # Exclude value-only pixels that do not have an observation to support them.
        counts = bands["cf_cvg" if kind == "viirs" else "observation_count"]
        unsupported = ~np.isfinite(counts) | (counts <= 0)
        for name, array in bands.items():
            if name not in {"cf_cvg", "observation_count"}:
                summaries[name]["finite_but_unsupported_pixels"] = int(
                    (np.isfinite(array) & unsupported).sum()
                )
                array[unsupported] = np.nan
        return RasterGrid(kind, crs, affine, bands, metadata)


def landcover_counts(values):
    codes = np.bincount(values.astype("int32"), minlength=len(LANDCOVER))
    return {name: int(count) for name, count in zip(LANDCOVER, codes, strict=True)}


def zonal_stats(grid, geometry, geometry_crs):
    """Pixel-center statistics on the original grid, including off-raster centers as missing."""
    zone = transform_shape(geometry, geometry_crs, grid.crs)
    floating = from_bounds(*zone.bounds, transform=grid.affine)
    x, y = floor(floating.col_off), floor(floating.row_off)
    right = ceil(floating.col_off + floating.width)
    bottom = ceil(floating.row_off + floating.height)
    cols, rows = right - x, bottom - y
    if cols * rows > 2_000_000:
        raise ValueError("Zone is too large for the local raster audit")
    selected = geometry_mask(
        [zone], (rows, cols), window_transform(Window(x, y, cols, rows), grid.affine), invert=True
    )
    sample_y, sample_x = np.where(selected)
    sample_x += x
    sample_y += y
    valid_index = (
        (sample_x >= 0) & (sample_x < grid.shape[1]) & (sample_y >= 0) & (sample_y < grid.shape[0])
    )
    ry, rx = sample_y[valid_index], sample_x[valid_index]
    stats = {"pixel_centres": len(sample_y)}
    total = len(sample_y)
    for name, array in grid.bands.items():
        values = array[ry, rx]
        values = values[np.isfinite(values)]
        stats[f"{name}_valid_pct"] = 100 * len(values) / total if total else None
        stats[f"{name}_mean"] = float(values.mean(dtype="float64")) if len(values) else None
        if name == "landcover":
            stats.pop("landcover_mean")
            counts = landcover_counts(values)
            stats["landcover_counts"] = counts
            stats["landcover_share"] = {
                key: count / len(values) if len(values) else None for key, count in counts.items()
            }
    return stats


class NativeCells:
    """Intersect street geometry with the original VIIRS cell polygons."""

    def __init__(self, grid, metric_crs):
        self.cells = []
        self.records = []
        for row, col in np.ndindex(grid.shape):
            left, top = grid.affine @ (col, row)
            right, bottom = grid.affine @ (col + 1, row + 1)
            cell = transform_shape(box(left, bottom, right, top), grid.crs, metric_crs)
            self.cells.append(cell)
            values = {name: float(array[row, col]) for name, array in grid.bands.items()}
            self.records.append(
                {
                    "cell_id": f"r{row}c{col}",
                    **{key: value if np.isfinite(value) else None for key, value in values.items()},
                }
            )
        self.index = STRtree(self.cells)

    def measure(self, line):
        remaining = line
        values = []
        distance = line.length
        for i in sorted(self.index.query(line, predicate="intersects")):
            portion = remaining.intersection(self.cells[i]).length
            if portion > 0:
                values.append({**self.records[i], "length_m": portion})
                remaining = remaining.difference(self.cells[i])
        stats = {"cells": values, "outside_native_grid_m": remaining.length}
        for name in ("avg_rad", "cf_cvg"):
            included = [record for record in values if record[name] is not None]
            metres = sum(record["length_m"] for record in included)
            stats[f"{name}_valid_pct"] = min(100, 100 * metres / distance) if distance else None
            stats[f"{name}_length_weighted"] = (
                sum(record["length_m"] * record[name] for record in included) / metres
                if metres
                else None
            )
        return stats


class Footprints:
    def __init__(self, path, metric_crs, export_scope):
        check_file(path)
        frame = gpd.read_file(path)
        if not frame.crs or "confidence" not in frame or "area_in_meters" not in frame:
            raise ValueError(f"{path.name}: missing footprint CRS, confidence or area schema")
        if (
            frame.geometry.isna().any()
            or frame.geometry.is_empty.any()
            or (~frame.geometry.is_valid).any()
            or not frame.geom_type.isin(["Polygon", "MultiPolygon"]).all()
        ):
            raise ValueError(f"{path.name}: empty, invalid or non-polygon footprints")
        confidence = np.asarray(frame.confidence, dtype="float64")
        source_areas = np.asarray(frame.area_in_meters, dtype="float64")
        # Earth Engine serializes the float32 encoding of its inclusive 0.65 cutoff.
        if not np.isfinite(confidence).all() or np.any(
            (confidence < float(np.float32(0.65))) | (confidence > 1)
        ):
            raise ValueError(f"{path.name}: unexpected detection confidence")
        if not np.isfinite(source_areas).all() or np.any(source_areas <= 0):
            raise ValueError(f"{path.name}: invalid reported building areas")

        self.scope = export_scope
        self.frame = frame.to_crs(metric_crs)
        self.shapes = list(self.frame.geometry)
        self.index = STRtree(self.shapes)
        self.metadata = {
            "features": len(frame),
            "valid_geometries": int(frame.geometry.is_valid.sum()),
            "geometry_counts": {
                key: int(value) for key, value in frame.geom_type.value_counts().items()
            },
            "crs": CRS.from_user_input(frame.crs).to_string(),
            "bounds_wgs84": list(frame.to_crs(WGS84).total_bounds),
            "source_area_m2": value_stats(source_areas),
            "confidence": {
                **value_stats(confidence),
                "median": float(np.median(confidence)) if len(confidence) else None,
                "distribution": {
                    "0.65_to_below_0.70": int((confidence < 0.70).sum()),
                    "0.70_to_below_0.75": int(((confidence >= 0.70) & (confidence < 0.75)).sum()),
                    "0.75_and_above": int((confidence >= 0.75).sum()),
                },
            },
        }

    def measure(self, zone):
        supported = zone.intersection(self.scope)
        area = supported.area
        if not area:
            return {
                "export_area_pct": 0.0,
                "count": None,
                "footprints_per_hectare": None,
                "area_fraction": None,
            }
        matches = self.index.query(supported, predicate="intersects")
        portions = [
            part for i in matches if (part := supported.intersection(self.shapes[i])).area > 0
        ]
        return {
            "export_area_pct": min(100.0, 100 * area / zone.area),
            "count": len(portions),
            "footprints_per_hectare": len(portions) * 10000 / area,
            "area_fraction": union_all(portions).area / area,
        }

    def nearest_distance(self, line):
        if not self.scope.covers(line) or not self.shapes:
            return None
        _, distances = self.index.query_nearest(line, return_distance=True)
        distance = float(distances.min())
        return distance if distance <= line.distance(self.scope.boundary) else None
