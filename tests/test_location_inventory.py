"""Regression checks for mapped search attributes and placeholder addresses."""

import pytest

pytest.importorskip("fastapi")

from safetynavigation.location_inventory import candidate, osm_details  # noqa: E402


def test_osm_address_details_keep_mapped_fields_and_ignore_unit():
    name, aliases, address = osm_details(
        {
            "name": "Fixture Heights",
            "alt_name": "Fixture Towers;Fixture House",
            "addr:housenumber": "10",
            "addr:street": "Example Road",
            "addr:unit": "2A",
        }
    )
    assert name == "Fixture Heights"
    assert aliases == ["Fixture House", "Fixture Towers"]
    assert address == "10 Example Road"
    assert osm_details({"name": "Fixture Place"}) == ("Fixture Place", [], None)


def test_residential_matching_keeps_original_place_name():
    from shapely.geometry import Point

    location = candidate(
        "osm",
        "node/1",
        "Fixture Residency",
        "residential",
        [],
        None,
        Point(0, 0),
        [],
    )
    assert location["name"] == "fixture"
    assert location["display"] == "Fixture Residency"
