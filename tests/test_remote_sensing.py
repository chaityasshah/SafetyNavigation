"""Synthetic raster, geometry and manifest fixtures. None describe the pilots."""

import json

import geopandas as gpd
import numpy as np
import pytest
from shapely.geometry import LineString, box

rasterio = pytest.importorskip("rasterio")

from rasterio.transform import from_origin  # noqa: E402

from safetynavigation.remote_features import (  # noqa: E402
    BANDS,
    Footprints,
    NativeCells,
    load_raster,
    zonal_stats,
)
from safetynavigation.remote_sensing import run  # noqa: E402

CRS = "EPSG:3857"


def raster(path, bands, values, *, mask=None, transform=None):
    arrays = np.asarray(values, dtype="float32")
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        width=arrays.shape[2],
        height=arrays.shape[1],
        count=arrays.shape[0],
        dtype="float32",
        crs=CRS,
        transform=transform or from_origin(0, 20, 10, 10),
    ) as output:
        output.write(arrays)
        output.descriptions = bands
        if mask is not None:
            output.write_mask(np.asarray(mask, dtype="uint8"))
    return path


def dynamic(path, *, transform=None):
    return raster(
        path,
        BANDS["dynamic_world"],
        [
            [[6, 1], [6, 6]],
            [[0.6, 0.2], [0.8, 0.9]],
            [[0.1, 0.4], [0.2, 0.2]],
            [[0.1, 0.1], [0.1, 0.1]],
            [[0.1, 0.1], [0.1, 0.1]],
            [[5, 5], [5, 0]],
        ],
        transform=transform,
    )


def buildings(path, *, geometry=None):
    frame = gpd.GeoDataFrame(
        {"confidence": [0.8], "area_in_meters": [16]},
        geometry=[geometry if geometry is not None else box(3, 3, 7, 7)],
        crs=CRS,
    )
    frame.to_file(path, driver="GeoJSON")
    return path


def test_validate_geo_metadata_and_nonfinite_and_gdal_mask(tmp_path):
    path = raster(
        tmp_path / "fixture.tif",
        BANDS["viirs"],
        [[[0, np.nan], [30, 80]], [[2, 2], [0, 4]]],
        mask=[[255, 255], [255, 0]],
    )
    grid = load_raster(path, "viirs", {"crs": CRS, "resolution": [10, 10]})
    band = grid.metadata["bands"]["avg_rad"]
    assert band["gdal_masked_pixels"] == band["undeclared_nonfinite_pixels"] == 1
    assert band["finite_but_unsupported_pixels"] == 1 and grid.bands["avg_rad"][0, 0] == 0
    assert np.isfinite(grid.bands["avg_rad"]).sum() == 1
    with pytest.raises(ValueError, match="resolution"):
        load_raster(path, "viirs", {"crs": CRS, "resolution": [5, 5]})
    with pytest.raises(ValueError, match="unexpected bands"):
        load_raster(path, "dynamic_world")
    with pytest.raises(FileNotFoundError, match="Missing remote"):
        load_raster(tmp_path / "absent.tif", "viirs")


def test_native_cells_length_weights_and_boundary_ties(tmp_path):
    file = raster(
        tmp_path / "fixture.tif", BANDS["viirs"], [[[10, 30], [50, 60]], [[1, 0], [2, 3]]]
    )
    grid = load_raster(file, "viirs")
    cells = NativeCells(grid, CRS)
    horizontal = cells.measure(LineString([(5, 15), (15, 15)]))
    assert [item["length_m"] for item in horizontal["cells"]] == [5, 5]
    assert horizontal["avg_rad_length_weighted"] == 10
    assert horizontal["avg_rad_valid_pct"] == 50
    assert horizontal["cf_cvg_valid_pct"] == 100
    vertical = cells.measure(LineString([(10, 0), (10, 20)]))
    assert sum(item["length_m"] for item in vertical["cells"]) == 20
    with pytest.raises(ValueError, match="native grid"):
        grid.reproject_band("avg_rad", "EPSG:32643")


def test_zonal_statistics_count_off_grid_and_unsupported_pixels(tmp_path):
    grid = load_raster(dynamic(tmp_path / "fixture.tif"), "dynamic_world")
    result = zonal_stats(grid, box(-10, 0, 20, 20), CRS)
    assert result["pixel_centres"] == 6
    assert result["landcover_valid_pct"] == 50
    assert result["landcover_counts"]["built"] == 2
    assert result["landcover_share"]["trees"] == pytest.approx(1 / 3)
    assert result["built_mean"] == pytest.approx((0.6 + 0.2 + 0.8) / 3)
    aligned, affine = grid.reproject_band("landcover", CRS, resolution=5)
    assert aligned.shape == (4, 4) and affine.a == 5
    assert np.isnan(aligned).sum() == 4


def test_footprint_join_density_area_and_validity(tmp_path):
    path = buildings(tmp_path / "fixture.geojson")
    footprint = Footprints(path, CRS, box(0, 0, 20, 20))
    report = footprint.measure(box(0, 0, 10, 10))
    assert report["count"] == 1
    assert report["area_fraction"] == pytest.approx(0.16)
    assert report["footprints_per_hectare"] == 100
    assert footprint.measure(box(-10, 0, 10, 10))["export_area_pct"] == 50
    assert footprint.measure(box(-20, 0, -10, 10))["count"] is None
    assert footprint.nearest_distance(LineString([(3, 9), (7, 9)])) == 2
    assert footprint.nearest_distance(LineString([(1, 19), (2, 19)])) is None
    invalid = buildings(tmp_path / "invalid.geojson", geometry=LineString([(0, 0), (1, 1)]))
    with pytest.raises(ValueError, match="non-polygon"):
        Footprints(invalid, CRS, box(0, 0, 20, 20))


def test_offline_reports_and_provenance_reproduce(tmp_path):
    viirs = raster(
        tmp_path / "viirs.tif",
        BANDS["viirs"],
        [[[10, 20], [30, 40]], [[1, 1], [1, 1]]],
        transform=from_origin(-10, 10, 10, 10),
    )
    dw = dynamic(tmp_path / "dw.tif", transform=from_origin(-10, 10, 10, 10))
    footprint = buildings(tmp_path / "buildings.geojson")
    source = {"dataset": "synthetic-fixture", "license": "fixture"}
    config = tmp_path / "config.json"
    config.write_text(
        json.dumps(
            {
                "metric_crs": CRS,
                "buffers_m": [25, 50],
                "sources": {key: source for key in ("viirs", "dynamic_world", "buildings")},
                "areas": {
                    "fixture": {
                        "name": "Synthetic fixture",
                        "center_lon_lat": [0, 0],
                        "report_radius_m": 5,
                        "export_radius_m": 9,
                        "viirs": viirs.name,
                        "dynamic_world": dw.name,
                        "buildings": footprint.name,
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    out = tmp_path / "reports"
    summary = run(config, tmp_path, out)
    first = (out / "fixture" / "report.json").read_bytes()
    run(config, tmp_path, out)
    assert first == (out / "fixture" / "report.json").read_bytes()
    assert summary["areas"]["fixture"]["network_state"] == "not_configured"
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["datasets_by_area"]["fixture"]["viirs"]["source"] == source
    assert len(manifest["datasets_by_area"]["fixture"]["viirs"]["sha256"]) == 64
