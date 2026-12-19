"""Verify the geography shipped to the cinematic homepage."""

import json
from pathlib import Path

from shapely import union_all
from shapely.geometry import LineString, Polygon

SNAPSHOT = Path("frontend/public/cinematic/vesu-f037.json")


def test_cinematic_routes_use_the_displayed_network_and_share_endpoints():
    city = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    assert city["pair"] == "F037" and city["projection"] == "EPSG:32643"
    assert [route["id"] for route in city["routes"]] == [
        "walk-e813b3eaea9c63d2",
        "walk-0fb7da93527b46f5",
    ]
    graph = union_all([LineString(line) for _, line in city["roads"]])
    roofs = union_all([Polygon(outline, holes) for outline, *holes in city["buildings"]])
    shortest, alternative = city["routes"]
    assert shortest["coordinates"][0] == alternative["coordinates"][0]
    assert shortest["coordinates"][-1] == alternative["coordinates"][-1]
    assert abs(alternative["length"] - shortest["length"] - 173.9622) < 0.001
    assert abs(alternative["venueShare"] - shortest["venueShare"] - 9.1103) < 0.001
    assert abs(alternative["mainRoad"] - shortest["mainRoad"] - 63.8280) < 0.001
    for route in city["routes"]:
        path = LineString(route["coordinates"])
        assert abs(path.length - route["length"]) < 0.1
        assert path.difference(graph.buffer(0.035)).is_empty
        assert not path.buffer(1.7).intersects(roofs)
