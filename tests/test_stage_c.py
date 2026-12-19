"""Verification of the Stage C data contract and bounded expanded HTTP responses."""

# ruff: noqa: E402

import json
from pathlib import Path

import pytest

pytest.importorskip("rasterio")
pytest.importorskip("fastapi")

from fastapi.testclient import TestClient

from safetynavigation.api.app import create_app
from safetynavigation.api.config import Settings
from safetynavigation.api.viewport import viewport_box
from safetynavigation.enrichment_sources import read_json
from safetynavigation.expanded_environment import provenance, validate_grid
from safetynavigation.expansion import extent

ROOT = Path("data/vesu-expanded")
API = "/api/v1/areas/vesu-expanded"
BBOX = "72.771,21.145,72.778,21.152"


def test_viewport_rejects_unordered_unbounded_and_nonfinite_values():
    for bounds in ((0, 1, -1, 2), (0, 0, 19, 1), (0, float("nan"), 1, 2)):
        with pytest.raises(ValueError):
            viewport_box(bounds)


def test_export_receipt_matches_native_grids_and_mask():
    receipt_path = ROOT / "earth-engine/vesu_jash_r5000_x6000_receipt.csv"
    if not receipt_path.is_file():
        pytest.skip("Expanded environmental inputs unavailable")
    config = read_json(Path("config/vesu_expanded.json"))
    receipt, first, last = provenance(receipt_path, config)
    assert first < last
    with pytest.raises(ValueError, match="approved configuration"):
        provenance(receipt_path, {**config, "center_lon_lat": [72.8, 21.1]})
    _, area, _ = extent(config)
    viirs = validate_grid(
        receipt_path.with_name("vesu_jash_r5000_x6000_viirs.tif"),
        "viirs",
        receipt,
        area,
        config["metric_crs"],
    )
    assert viirs.metadata["declared_nodata"] == [-9999, -9999]
    assert viirs.metadata["bands"]["avg_rad"]["undeclared_nonfinite_pixels"] == 8


@pytest.fixture(scope="module")
def client():
    if not (ROOT / "environment-manifest.json").exists():
        pytest.skip("Expanded processed assets unavailable")
    with TestClient(create_app(Settings(include_expanded=True))) as instance:
        yield instance


def test_expanded_viewport_and_environmental_layers(client):
    context = client.get(API + "/context").json()
    assert context["mapped_places"] is None
    assert client.get(API + "/map").status_code == 422
    view = client.get(API + "/viewport", params={"bbox": BBOX, "zoom": 17, "context": True}).json()
    assert 0 < len(view["map"]["streets"]["features"]) <= 5200
    assert 0 < len(view["map"]["buildings"]["features"]) <= 1400
    assert 0 < len(view["places"]["features"]) <= 1200
    assert 0 < len(view["segment_context"]["features"]) <= 2500
    assert client.get(API + "/viewport", params={"bbox": BBOX, "zoom": 4}).status_code == 422
    assert set(client.get(API + "/layers").json()["rasters"]) == {
        "viirs",
        "landcover",
        "built",
        "trees",
    }
    assert client.get(API + "/layers/viirs.png").content.startswith(b"\x89PNG")


def test_expanded_search_and_illumination_abstention(client):
    search = client.post(API + "/place-search", json={"query": "Reliance Market"})
    assert search.status_code == 200 and search.headers["cache-control"] == "no-store"
    assert 1 <= len(search.json()["features"]) <= 12
    result = client.post(
        "/api/v1/routes/compare",
        json={
            "area_id": "vesu-expanded",
            "origin": [72.7740321, 21.1489896],
            "destination": [72.7708014, 21.1455575],
            "scenario": "late_night",
            "max_detour_pct": 0,
        },
    )
    assert result.status_code == 200, json.dumps(result.json())
    assert result.json()["routes"][0]["distance_m"] == pytest.approx(713.54, abs=0.02)
    assert result.json()["routes"][0]["illumination"]["score"] is None


@pytest.mark.parametrize(
    ("query", "name"),
    [
        ("Jash res", "Jash Residency"),
        ("Shivalik Heights", "Shivalik Heights"),
        ("Shivlaik Heights", "Shivalik Heights"),
        ("Fiona Apt", "Fiona Apartment"),
        ("Shubh Enclave", "Shubh Enclave"),
        ("Jolly Residency", "Jolly Residency"),
    ],
)
def test_expanded_residential_search(client, query, name):
    response = client.post(API + "/place-search", json={"query": query})
    assert response.status_code == 200
    result = response.json()["features"][0]
    assert result["properties"]["name"] == name
    assert result["properties"]["category"] in {"named_property", "residential"}
    assert result["properties"]["source_records"] and result["properties"]["map_visible"]


def test_society_search_is_independent_of_visible_map_and_does_not_substitute_another_society(
    client,
):
    opposite = client.get(
        API + "/viewport", params={"bbox": "72.733,21.134,72.744,21.142", "zoom": 17}
    )
    assert opposite.status_code == 200
    assert not any(
        item["properties"]["name"] == "Shivalik Heights"
        for item in opposite.json()["places"]["features"]
    )
    nearby = "72.775,21.151,72.783,21.157"

    def names(zoom):
        payload = client.get(API + "/viewport", params={"bbox": nearby, "zoom": zoom}).json()
        return {item["properties"]["name"] for item in payload["places"]["features"]}

    assert "Shivalik Heights" not in names(13)
    assert "Shivalik Heights" in names(15)
    assert "Shivalik Heights" in names(17)
    result = client.post(API + "/place-search", json={"query": "Neelkanth Vihar"})
    assert result.json()["features"] == []


def test_searchable_society_does_not_establish_a_verified_entrance(client):
    result = client.post(API + "/place-search", json={"query": "Jash Residency"}).json()[
        "features"
    ][0]
    access = client.get(
        API + "/place-access",
        params={
            "place_id": result["properties"]["entity_id"],
        },
    ).json()
    assert access["source_records"] == result["properties"]["source_records"]
    assert access["preferred"] is None


def test_reviewed_star_galaxy_is_searchable_using_the_existing_source_point(client):
    source_id = "overture:a9a389d5-0844-486b-a529-9992490eebfe"
    for query in ("Star Galaxy", "Raghuvir Star Galaxy"):
        response = client.post(API + "/place-search", json={"query": query})
        assert response.status_code == 200
        place = response.json()["features"][0]
        assert place["properties"]["name"] == "Star Galaxy"
        assert place["properties"]["category"] == "residential"
        assert source_id in place["properties"]["source_records"]
        assert "Raghuvir Star Galaxy" in place["properties"]["aliases"]
        assert place["properties"]["use_review_url"].startswith("https://")
        assert place["geometry"]["coordinates"] == pytest.approx([72.76595409, 21.1348936])
