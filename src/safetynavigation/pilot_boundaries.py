"""Shared reporting and extraction boundaries for cached pilot networks."""

import geopandas as gpd
from pyproj import Transformer
from shapely import transform
from shapely.geometry import Point

from safetynavigation.osm_features import WGS84


def study_areas(config, metric_crs):
    if not 0 < config["report_radius_m"] <= config["export_radius_m"]:
        raise ValueError("Reporting radius must be positive and at most the export radius")
    location = Point(config["center_lon_lat"])
    project = Transformer.from_crs(WGS84, metric_crs, always_xy=True)
    center = transform(location, project.transform, interleaved=False)
    # Local metric approximation of the declared geodesic export area.
    scope = center.buffer(config["export_radius_m"], quad_segs=32)
    if "boundaries" in config:
        boundaries = gpd.read_file(config["boundaries"]).to_crs(metric_crs)
        pilot = boundaries.loc[boundaries["area"] == "reporting"].geometry.item()
    else:
        pilot = center.buffer(config["report_radius_m"], quad_segs=32)
    if not pilot.is_valid or not scope.covers(pilot):
        raise ValueError("Reporting boundary must be valid and inside the declared export scope")
    return pilot, scope
