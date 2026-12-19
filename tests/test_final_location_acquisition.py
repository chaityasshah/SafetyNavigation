"""Regression coverage for bounded source acquisition."""

import io
from pathlib import Path

import pytest
from shapely.geometry import box

pytest.importorskip("fastapi")

from safetynavigation.alltheplaces_extract import RangeReader  # noqa: E402
from safetynavigation.expansion import property_layer  # noqa: E402
from safetynavigation.foursquare_export_audit import export_rows  # noqa: E402
from safetynavigation.osm_features import PROJECT  # noqa: E402
from safetynavigation.osm_search_refresh import refresh_delta  # noqa: E402
from safetynavigation.search_places import osm_search_category  # noqa: E402


def test_search_refresh_uses_only_named_changes_from_the_same_pbf():
    meta = {"source": "fixture", "bbox": [72.7, 21.1, 72.8, 21.2], "pbf_sha256": "same"}
    point = {"type": "node", "id": 1, "lon": 72.77, "lat": 21.15}
    named = {
        **point,
        "tags": {"building": "apartments", "name:gu": "\u0a89\u0aa6\u0abe\u0ab9\u0ab0\u0aa3"},
    }
    old = {**meta, "elements": [point]}
    new = {**meta, "elements": [named, {**point, "id": 2}]}
    assert refresh_delta(old, new) == [named]
    with pytest.raises(ValueError, match="different source"):
        refresh_delta(old, {**new, "pbf_sha256": "different"})
    x, y = PROJECT(72.77, 21.15)
    properties = property_layer([named], "EPSG:32643", box(x - 100, y - 100, x + 100, y + 100))
    assert list(properties.name) == [named["tags"]["name:gu"]]


def test_search_eligibility_recovers_food_and_keeps_offices_out_of_public_facing_categories():
    assert osm_search_category({"amenity": "restaurant"}) == "food_drink"
    assert osm_search_category({"office": "insurance"}) == "other_commercial"
    assert osm_search_category({"shop": "vacant"}) is None


def test_bounded_foursquare_export_is_clipped_and_invalid_coordinates_fail(tmp_path: Path):
    path = tmp_path / "fixture.csv"
    h = "fsq_place_id,name,longitude,latitude,category_labels,date_closed\n"
    x, y = PROJECT(72.77, 21.15)
    area = box(x - 100, y - 100, x + 100, y + 100)
    path.write_text(h + "id1,Fixture,72.77,21.15,Cafe,\nid2,Outside,72.80,21.15,Cafe,\n")
    assert [row[0]["fsq_place_id"] for row in export_rows(path, area)] == ["id1"]
    path.write_text(h + "id1,Fixture,NaN,21.15,Cafe,\n")
    with pytest.raises(ValueError, match="Invalid Foursquare coordinate"):
        list(export_rows(path, area))


def test_range_reader_does_not_read_a_full_archive_response(monkeypatch):
    class Response(io.BytesIO):
        status = 200
        headers = {}

        def read(self, _size=-1):
            raise AssertionError("A full response must be closed before reading")

    monkeypatch.setattr("safetynavigation.alltheplaces_extract.urlopen", lambda *a, **k: Response())
    with RangeReader("https://example.test/archive", 100) as reader:
        with pytest.raises(ValueError, match="did not honour"):
            reader.read(15)
        assert reader.bytes_read == 0
