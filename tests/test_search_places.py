"""Search-only POI scope uses explicit mapped categories and names."""

import pytest
from shapely.geometry import box

pytest.importorskip("fastapi")

from safetynavigation.api.viewport import search_key  # noqa: E402
from safetynavigation.search_places import category, osm_places  # noqa: E402


def test_search_supplement_requires_named_categorised_in_boundary_source():
    def node(identifier, name, amenity, lon=72.77):
        return {
            "type": "node",
            "id": identifier,
            "lat": 21.15,
            "lon": lon,
            "tags": {"name": name, "amenity": amenity, "name:gu": "ઉદાહરણ"},
        }

    rows = [
        node(1, "Fixture School", "school"),
        node(2, "", "school"),
        node(3, "Fixture Cemetery", "cemetery"),
        node(4, "Out-of-area School", "school", lon=73.0),
    ]
    feature, gujarati_only = list(osm_places(rows, box(72.75, 21.13, 72.8, 21.17)))
    assert gujarati_only["display"] == rows[1]["tags"]["name:gu"]
    assert gujarati_only["aliases"] == []
    assert feature["category"] == "school"
    assert feature["aliases"] == ["ઉદાહરણ"]
    assert feature["lineage"] == [{"dataset": "osm", "record_id": "node/1", "license": "ODbL-1.0"}]
    assert category({"shopping_mall"}) == "commercial_complex"
    assert category({"park"}) == "landmark"
    assert category({"education"}) is None


def test_gujarati_search_preserves_marks():
    assert search_key("સુરત") == "સુરત"
    assert search_key("શાળા") == "શાળા"


def test_nearby_brand_records_require_shared_source_identity():
    from safetynavigation.api.geography import PlaceMapFeature
    from safetynavigation.search_places import merge_shared_provider_places

    def venue(key, lon, address):
        return PlaceMapFeature(
            geometry={"type": "Point", "coordinates": [lon, 21.15]},
            properties={
                "entity_id": key,
                "name": "Fixture Coffee",
                "category": "food_drink",
                "sources": ["overture"],
                "providers": ["meta"],
                "licenses": ["CDLA-Permissive-2.0"],
                "hours_state": "unknown",
                "potential_assistance": False,
                "source_records": [key],
                "address": address,
            },
        )

    def lineage(ref):
        return [{"dataset": "Meta", "record_id": ref}]

    places = [
        venue("a", 72.77, "Mall"),
        venue("b", 72.77045, "Mall, next to main entrance"),
        venue("c", 72.77050, "Other Mall"),
        venue("d", 72.78, "Different location"),
    ]
    merged = merge_shared_provider_places(
        places, {"a": lineage("1"), "b": lineage("1"), "c": lineage("2"), "d": lineage("1")}
    )
    assert [p.properties.entity_id for p in merged] == ["a", "c", "d"]
    assert merged[0].properties.source_records == ["a", "b"]
    assert merged[0].properties.address == "Mall, next to main entrance"


def test_reviewed_property_use_keeps_the_mapped_point_and_requires_matching_identity():
    import pandas as pd
    from shapely.geometry import Point

    from safetynavigation.expanded_properties import reviewed_housing

    point = Point(72.77, 21.15)
    sources = [{"license": "CDLA-Permissive-2.0"}]
    frame = pd.DataFrame(
        [
            {
                "id": key,
                "names": {"primary": name},
                "sources": sources,
                "addresses": [{"freeform": address}],
                "operating_status": status,
                "geometry": position,
            }
            for key, name, address, status, position in [
                ("reviewed", "Fixture House", "Example Road", None, point),
                ("relocated", "Fixture House", "Other Road", None, point),
                ("replaced", "Different House", "Example Road", None, point),
                ("closed", "Fixture House", "Example Road", "closed", point),
                ("outside", "Fixture House", "Example Road", None, Point(73, 21.15)),
                ("unknown", "Fixture House", "Example Road", None, point),
            ]
        ]
    )
    evidence = "https://example.test/projects"
    reviews = [
        {
            "source_record": f"overture:{key}",
            "expected_name": "Fixture House",
            "expected_address_terms": ["Example Road"],
            "reviewed_aliases": ["Fixture Apartments"],
            "evidence_url": evidence,
        }
        for key in ("reviewed", "relocated", "replaced", "closed", "outside")
    ]
    [decision] = list(reviewed_housing(frame, box(72.75, 21.13, 72.8, 21.17), reviews))
    assert decision["source_id"] == "reviewed"
    assert decision["category"] == "residential"
    assert decision["geometry"].equals(point)
    assert decision["use_review_url"] == evidence
    assert decision["aliases"] == ["Fixture Apartments"]
    assert decision["lineage"] == sources
