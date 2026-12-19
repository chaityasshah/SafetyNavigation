"""Illustrative fixtures for display-only raster conversion."""

import warnings

import numpy as np
import pytest

rasterio = pytest.importorskip("rasterio")

from rasterio.errors import NotGeoreferencedWarning  # noqa: E402
from rasterio.io import MemoryFile  # noqa: E402
from rasterio.transform import from_origin  # noqa: E402
from rasterio.warp import transform_bounds  # noqa: E402

from safetynavigation.web_overlays import RADIANCE, colorize, image_png, rgb  # noqa: E402


def test_radiance_bins_and_mask_are_preserved():
    numbers = np.asarray([[13.5, 40.1, 70.0], [0.0, np.nan, 35.0]], dtype="float32")
    valid = np.asarray([[True, True, True], [False, True, True]])
    rgba = colorize(numbers, valid, RADIANCE, (20, 35, 45, 60))
    assert rgba[:3, 0, 0].tolist() == list(rgb(RADIANCE[0]))
    assert rgba[:3, 0, 1].tolist() == list(rgb(RADIANCE[2]))
    assert rgba[:3, 0, 2].tolist() == list(rgb(RADIANCE[-1]))
    assert rgba[3].tolist() == [[255, 255, 255], [0, 0, 255]]


def test_projected_png_corners_match_transformed_source_bounds():
    with MemoryFile() as file:
        with file.open(
            driver="GTiff",
            width=10,
            height=12,
            count=1,
            dtype="uint8",
            transform=from_origin(274000, 2105000, 10, 10),
            crs="EPSG:32643",
        ) as dataset:
            rgba = np.zeros((4, 12, 10), dtype=np.uint8)
            rgba[:, 2:9, 2:8] = np.array([50, 90, 110, 255])[:, None, None]
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", NotGeoreferencedWarning)
                data, corners = image_png(dataset, rgba)
            west, south, east, north = transform_bounds(dataset.crs, "EPSG:4326", *dataset.bounds)
    assert corners[0] == pytest.approx([west, north], abs=1e-7)
    assert corners[2] == pytest.approx([east, south], abs=1e-7)
    with warnings.catch_warnings(), MemoryFile(data) as file:
        warnings.simplefilter("ignore", NotGeoreferencedWarning)
        with file.open() as png:
            assert png.driver == "PNG" and png.count == 4
            alpha = png.read(4)
            assert set(np.unique(alpha)) == {0, 255}
