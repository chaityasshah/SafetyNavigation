"""Check expansion geometry and retention of access features in invented fixtures."""

from pathlib import Path

import pytest

from safetynavigation.enrichment_sources import read_json
from safetynavigation.expansion import extent, extract_elements


def test_approved_radius_and_outward_rounded_download_bounds():
    config = read_json(Path("config/vesu_expanded.json"))
    reporting, extraction, bbox = extent(config)
    assert extraction.covers(reporting)
    assert reporting.area / 1e6 == pytest.approx(78.54, abs=0.05)
    assert extraction.area / 1e6 == pytest.approx(113.10, abs=0.05)
    assert bbox == (72.71195, 21.09142, 72.82745, 21.19978)
    with pytest.raises(ValueError, match="positive extraction buffer"):
        extent({**config, "buffer_m": 0})


def test_complete_crossing_way_and_entrance_tags(tmp_path):
    pytest.importorskip("osmium")
    fixture = tmp_path / "fixture.osm"
    fixture.write_text(
        """<osm version="0.6" generator="fixture">
        <node id="1" lat="1.0" lon="0.8"/>
        <node id="2" lat="1.0" lon="1.2"/>
        <node id="3" lat="1.0" lon="1.0">
          <tag k="entrance" v="main"/><tag k="foot" v="no"/>
        </node>
        <way id="4"><nd ref="1"/><nd ref="2"/><tag k="highway" v="footway"/></way>
        </osm>""",
        encoding="utf-8",
    )
    rows = {
        (row["type"], row["id"]): row for row in extract_elements(fixture, (0.9, 0.9, 1.1, 1.1))
    }
    assert rows["way", 4]["nodes"] == [1, 2]
    assert ("node", 1) in rows and ("node", 2) in rows
    assert rows["node", 3]["tags"] == {"entrance": "main", "foot": "no"}
