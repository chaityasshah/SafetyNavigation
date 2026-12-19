"""Offline environment checks with a generic geometry fixture."""

from importlib import import_module

import geopandas as gpd
import pytest
from shapely.geometry import Point


@pytest.mark.parametrize(
    "module_name",
    ["safetynavigation", "osmnx", "geopandas", "shapely", "pyproj", "networkx", "pyarrow"],
)
def test_required_module_imports(module_name):
    assert import_module(module_name).__name__ == module_name


def test_geoparquet_round_trip(tmp_path):
    fixture = gpd.GeoDataFrame(geometry=[Point(0, 0)], crs="EPSG:4326")
    projected = fixture.to_crs("EPSG:3857")
    path = tmp_path / "fixture.parquet"
    projected.to_parquet(path)

    restored = gpd.read_parquet(path)
    assert restored.crs == projected.crs
    assert restored.geometry.equals(projected.geometry)
