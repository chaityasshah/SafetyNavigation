"""Use synthetic geometries and mocked providers to exercise enrichment mechanics."""

import geopandas as gpd
import pytest
from shapely.geometry import LineString, Point, box

from safetynavigation.enrichment import imagery_coverage, load_boundaries, mapillary_export
from safetynavigation.enrichment_sources import (
    SourceUnavailable,
    kartaview_frames,
    overture_extract,
    sha256_file,
    write_json,
)
from safetynavigation.place_matching import deduplicate, make_entities, overture_category

CRS = "EPSG:32643"
BOUNDS = (75, 8.9, 75.02, 9)


def test_configurable_polygons_and_invalid_nesting(tmp_path):
    path = tmp_path / "areas.geojson"
    data = gpd.GeoDataFrame(
        {"area": ["reporting", "buffered_extraction"]},
        geometry=[box(75.005, 8.92, 75.015, 8.98), box(*BOUNDS)],
        crs="EPSG:4326",
    )
    data.to_file(path)
    reporting, extraction, bbox = load_boundaries(path, CRS)
    assert extraction.covers(reporting)
    assert bbox == pytest.approx(BOUNDS, abs=2e-7)
    data = data.set_geometry(list(reversed(data.geometry)))
    data.to_file(path)
    with pytest.raises(ValueError, match="contained"):
        load_boundaries(path, CRS)


def test_kartaview_verified_empty_and_offline_replay(tmp_path):
    def empty(url):
        assert "nwLat=9" in url and "itemsPerPage=150" in url
        return {"status": {"apiCode": 600}, "result": {"data": [], "hasMoreData": False}}

    snap = kartaview_frames(tmp_path, BOUNDS, offline=False, fetch=empty)
    assert snap["complete"] and snap["frames"] == []
    assert kartaview_frames(tmp_path, BOUNDS, offline=True) == snap
    with pytest.raises(SourceUnavailable, match="extent mismatch"):
        kartaview_frames(tmp_path, (74, 8, 75, 9), offline=True)


def test_missing_and_partial_sources_are_unavailable_not_zero(tmp_path):
    with pytest.raises(SourceUnavailable, match="No complete cached KartaView"):
        kartaview_frames(tmp_path, BOUNDS, offline=True)
    with pytest.raises(SourceUnavailable, match="No complete cached Overture"):
        overture_extract(tmp_path, BOUNDS, "fixture", offline=True)
    partial = {"status": {"apiCode": 600}, "result": {"data": [], "hasMoreData": True}}
    with pytest.raises(SourceUnavailable, match="further pages"):
        kartaview_frames(tmp_path, BOUNDS, offline=False, fetch=lambda url: partial)
    assert not (tmp_path / "kartaview.json").exists()


def test_overture_cache_is_bound_to_release_extent_and_payload(tmp_path):
    cache = tmp_path / "places-fixture.parquet"
    gpd.GeoDataFrame({"id": ["fixture"]}, geometry=[Point(75, 9)], crs="EPSG:4326").to_parquet(
        cache
    )
    meta = {"bbox": list(BOUNDS), "release": "fixture", "sha256": sha256_file(cache)}
    write_json(cache.with_suffix(".json"), meta)
    layer, restored = overture_extract(tmp_path, BOUNDS, "fixture", offline=True)
    assert layer.id.tolist() == ["fixture"] and restored == meta
    cache.write_bytes(b"broken")
    with pytest.raises(SourceUnavailable, match="checksum"):
        overture_extract(tmp_path, BOUNDS, "fixture", offline=True)


def record(key, source, x, *, name="Fixture Shop", provider="fsq", upstream="up", **kwargs):
    return {
        "source": source,
        "source_id": key,
        "name": name,
        "category": "shop",
        "lineage": [{"dataset": provider, "record_id": upstream}],
        "opening_hours": None,
        "hours_conflict": False,
        "operating_status": None,
        "geometry": Point(x, 0),
        **kwargs,
    }


def test_matches_nearby_name_not_transitive_and_preserves_upstream_lineage():
    records = [
        record("a", "osm", 0, provider="osm", upstream="node/a"),
        record("b", "overture", 20, provider="fsq", upstream="id1"),
        record("c", "overture", 55, provider="foursquare", upstream="id1"),
        record("d", "overture", 3, name="Other Shop", upstream="id2"),
    ]
    groups, ambiguous = deduplicate(records)
    assert [[row["source_id"] for row in group] for group in groups] == [["a", "b"], ["c"], ["d"]]
    assert ambiguous == 1
    assert groups[0][1]["lineage"][0]["record_id"] == "id1"


def test_shared_provider_is_not_independent_and_status_is_not_hours():
    groups, _ = deduplicate(
        [
            record("a", "overture", 10, operating_status="open"),
            record("b", "other", 11, provider="foursquare", operating_status="permanently_closed"),
        ]
    )
    roads = gpd.GeoDataFrame(
        {"segment_id": ["s"]}, geometry=[LineString([(0, 1), (100, 1)])], crs=CRS
    )
    [entity] = make_entities(groups, box(-1, -1, 101, 10), roads)
    assert entity["upstream_providers"] == ["foursquare"]
    assert entity["hours_state"] == "unknown"
    assert entity["operating_assertions"] == ["open", "permanently_closed"]
    assert entity["conflicts"] == ["operating_status"]
    assert entity["nearest_segment_id"] == "s" and entity["segment_distance_m"] == 1
    assert entity["access_state"] == "unknown"


def test_taxonomy_uses_amenity_family_and_specific_categories():
    assert overture_category("pharmacy_and_drug_store", {}) == "pharmacy"
    assert overture_category("shopping", {"primary": "convenience_store"}) == "convenience"
    assert overture_category("gas_station", {}) == "fuel"
    assert overture_category("professional_service", {}) is None


def test_imagery_union_does_not_double_count_and_unknown_capture_is_preserved():
    point = gpd.GeoSeries([Point(500_000, 1_000_000)], crs=CRS).to_crs("EPSG:4326").iloc[0]
    sections = gpd.GeoDataFrame(
        {"section_id": ["A", "B"]},
        geometry=[
            LineString([(499_950, 1_000_000), (500_000, 1_000_000)]),
            LineString([(500_000, 1_000_000), (500_050, 1_000_000)]),
        ],
        crs=CRS,
    )
    bounds = box(499_900, 999_900, 500_100, 1_000_100)
    frames = [{"longitude": point.x, "latitude": point.y, "captured_at": None}] * 2
    report, _ = imagery_coverage(frames, sections, bounds, bounds, CRS)
    assert report["sections_with_nearby_frames"] == 2
    assert report["section_metres_near_frames"] == pytest.approx(40, abs=0.01)
    assert report["section_metres_total"] == 100 and report["first_capture"] is None


def test_mapillary_export_requires_complete_bounded_result(tmp_path):
    path = tmp_path / "authorized-fixture.json"
    write_json(path, {"complete": False, "bbox": list(BOUNDS), "frames": []})
    with pytest.raises(SourceUnavailable, match="complete coverage"):
        mapillary_export(path, BOUNDS)
    write_json(path, {"complete": True, "bbox": list(BOUNDS), "frames": []})
    assert mapillary_export(path, BOUNDS)["frames"] == []
