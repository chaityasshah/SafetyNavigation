"""HTTP contract tests for the cached pilots and simulated network failure cases."""

# ruff: noqa: E402

import asyncio
import json
from contextlib import asynccontextmanager
from pathlib import Path
from threading import Event

import pytest

pytest.importorskip("fastapi")

import httpx
from shapely.geometry import box
from test_illumination import VERSION, diamond
from test_routing import coords, fixture_network

from safetynavigation.api.app import create_app
from safetynavigation.api.config import Settings
from safetynavigation.api.pilots import EVIDENCE_GAP, Runtime, load_runtime
from safetynavigation.api.schemas import AreaView, CompareRequest, ComparisonView, ContextView
from safetynavigation.assertions import EvidenceIndex
from safetynavigation.comparison import ComparisonEngine
from safetynavigation.route_service import AreaRouter, RoutingService

pytestmark = pytest.mark.anyio
API = "/api/v1"
COMPARE = API + "/routes/compare"
VESU = {
    "area_id": "vesu",
    "origin": [72.77378829004374, 21.14957023329841],
    "destination": [72.778987, 21.1505125],
    "scenario": "evening",
    "departure": "2026-11-29T20:00:00+05:30",
}
VIDYAVIHAR = {
    **VESU,
    "area_id": "vidyavihar",
    "origin": [72.896779, 19.074129],
    "destination": [72.9007554, 19.0808566],
}


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture(scope="module")
def pilots():
    if not all(
        Path(p).is_file()
        for p in (
            "data/vesu/processed/edges.parquet",
            "data/remote_sensing/mumbai_osm_snapshot.json",
        )
    ):
        pytest.skip("Pilot cache not present")
    loaded = load_runtime(Settings())
    assert set(loaded.service.areas) == {"vesu", "vidyavihar"}
    return loaded


@asynccontextmanager
async def connect(app):
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as client:
            yield client


@pytest.fixture
async def real_client(pilots):
    async with connect(create_app(loader=lambda _: pilots)) as client:
        yield client


def simulated_area(*, disconnected=False):
    if disconnected:
        net = fixture_network(
            {1: (0, 0), 2: (100, 0), 3: (300, 0), 4: (400, 0)}, [(1, 2, True), (3, 4, True)]
        )
        net.graph.graph["snapshot_sha256"] = VERSION
        a, b = coords(net, 0, 0), coords(net, 400, 0)
    else:
        net, req = diamond()
        a, b = req.origin, req.destination
    bounds = box(a[0] - 0.01, a[1] - 0.01, b[0] + 0.01, b[1] + 0.01)
    engine = ComparisonEngine(net, EvidenceIndex(VERSION))
    area = AreaView(
        area_id="vesu",
        name="Test fixture",
        center=a,
        available=True,
        provisional=False,
        boundary=bounds.__geo_interface__,
        supported_routing_extent="fixture",
        network_version=VERSION,
        context_layers=["boundary"],
        evidence_availability=EVIDENCE_GAP,
        limitations=[],
        attribution=[],
    )
    context = ContextView(
        area_id="vesu",
        boundary=area.boundary,
        mapped_places=None,
        poi_inventory="unavailable",
        poi_inventory_note="No inventory in fixture.",
        evidence_availability=EVIDENCE_GAP,
        attribution=[],
    )
    service = RoutingService({"vesu": AreaRouter(engine, bounds)})
    return Runtime(service, {"vesu": area}, {"vesu": context}, 0), {
        **VESU,
        "origin": a,
        "destination": b,
    }


async def test_health_areas_boundaries_context_policy_and_openapi(real_client):
    client = real_client
    data = (await client.get(API + "/health")).json()
    assert data["status"] == "ready" and data["startup_seconds"] > 0
    areas = (await client.get(API + "/areas")).json()
    assert [a["area_id"] for a in areas] == ["vesu", "vidyavihar"]
    for summary in areas:
        area = summary["area_id"]
        info = (await client.get(f"{API}/areas/{area}")).json()
        context = (await client.get(f"{API}/areas/{area}/context")).json()
        assert info["boundary"] == context["boundary"]
        assert context["boundary"]["type"] == "Polygon" and info["network_version"]
        assert context["poi_inventory"] == "partial"
        assert context["mapped_places"]["type"] == "FeatureCollection"
        assert all(
            row["properties"]["source"] == "OpenStreetMap"
            for row in context["mapped_places"]["features"]
        )
        assert info["provisional"] == (area == "vidyavihar")
    policy = (await client.get(API + "/policies")).json()
    assert policy["candidate_limit"] == 24 and policy["search_strategy"] == "hybrid"
    assert policy["max_detour_pct"] == 30
    assert (await client.get("/docs")).status_code == 200
    spec = (await client.get("/openapi.json")).json()
    assert COMPARE in spec["paths"] and "ComparisonView" in spec["components"]["schemas"]


@pytest.mark.parametrize(("sample", "length"), [(VESU, 1054.59), (VIDYAVIHAR, 943.55)])
async def test_real_route_matches_direct_service(real_client, pilots, sample, length):
    result = await real_client.post(COMPARE, json=sample)
    assert result.status_code == 200, result.text
    assert result.headers["cache-control"] == "no-store"
    data = result.json()
    payload = CompareRequest.model_validate(sample)
    request = pilots.service.request(
        payload.origin, payload.destination, payload.effective_departure()
    )
    direct = pilots.service.compare(payload.area_id, request).payload()
    expected = ComparisonView.model_validate({**direct, "area_id": payload.area_id})
    assert data == expected.model_dump(mode="json")
    baseline = data["routes"][0]
    assert baseline["distance_m"] == pytest.approx(length, abs=0.02)
    assert data["state"] == direct["state"] and data["reasons"] == list(direct["reasons"])
    for public, routed in zip(data["routes"], direct["routes"], strict=True):
        assert (
            public["route_id"] == routed["route_id"]
            and public["distance_m"] == routed["distance_m"]
        )
        assert public["illumination"]["bounds"] == list(routed["illumination"]["bounds"]) == [0, 1]
        assert public["illumination"]["score"] is None
        assert public["missing_critical_indicators"] == ["lighting"]
    assert baseline["geometry"]["type"] == "LineString"
    assert data["origin"]["original"] == sample["origin"]
    for endpoint in ("origin", "destination"):
        assert data[endpoint]["snapped"] == list(direct[endpoint]["snapped"])
        assert 0 <= data[endpoint]["snap_distance_m"] <= 60
    assert data["illumination_winner"] is None
    assert data["search_stop"] == "candidate_limit"
    assert "heuristic_candidate_discovery" in data["reasons"]
    assert all(
        s not in result.text
        for s in ("AppData", "source_ref", "captured_at", "source_path", "segment_id", "token")
    )
    json.dumps(data, allow_nan=False)


async def test_preferences_detour_and_time_modes(real_client):
    route = {**VESU, "preference": "main_road"}
    evening = (await real_client.post(COMPARE, json=route)).json()
    late = (
        await real_client.post(
            COMPARE,
            json={**route, "scenario": "late_night", "departure": "2026-11-30T00:30:00+05:30"},
        )
    ).json()
    assert evening["state"] == late["state"] and late["scenario"] == "late_night"
    assert evening["preference_route"] == late["preference_route"]
    preferred = next(r for r in evening["routes"] if r["route_id"] == evening["preference_route"])
    assert preferred["main_road_share"] > evening["routes"][0]["main_road_share"]
    shortest = (await real_client.post(COMPARE, json={**route, "max_detour_pct": 0})).json()
    assert len(shortest["routes"]) == 1
    undated = (await real_client.post(COMPARE, json={**route, "departure": None})).json()
    assert "T20:00:00+05:30" in undated["departure"]
    fewest = (await real_client.post(COMPARE, json={**route, "preference": "fewest_turns"})).json()
    assert fewest["preference_route"] == fewest["routes"][0]["route_id"]


@pytest.mark.parametrize(
    ("changes", "status", "code"),
    [
        ({"origin": [190, 21]}, 422, "invalid_coordinates"),
        ({"origin": ["72.7", 21]}, 422, "invalid_coordinates"),
        ({"destination": [1, 91]}, 422, "invalid_coordinates"),
        ({"area_id": "unknown"}, 404, "unsupported_area"),
        ({"origin": [0, 0]}, 422, "origin_outside_supported_area"),
        ({"destination": [0, 0]}, 422, "destination_outside_supported_area"),
        ({"max_detour_pct": 31}, 422, "invalid_routing_parameters"),
        ({"max_detour_pct": True}, 422, "invalid_routing_parameters"),
        ({"preference": "illumination"}, 422, "invalid_routing_parameters"),
        ({"scenario": "late_night"}, 422, "invalid_request"),
        ({"departure": "2026-11-29T20:00:00"}, 422, "invalid_request"),
        ({"private_field": "mock-location"}, 422, "invalid_request"),
    ],
)
async def test_invalid_input_is_sanitized(real_client, changes, status, code):
    response = await real_client.post(COMPARE, json={**VESU, **changes})
    assert response.status_code == status
    assert response.json()["error"]["code"] == code
    assert "mock-location" not in response.text and "private_field" not in response.text


async def test_content_limits_malformed_input_and_cors(real_client):
    client = real_client
    assert (await client.post(COMPARE, content="bad")).status_code == 415

    async def stream():
        yield b" " * 3000
        yield b" " * 3000

    assert (
        await client.post(COMPARE, content=stream(), headers={"Content-Type": "application/json"})
    ).status_code == 413
    malformed = await client.post(
        COMPARE, content="{sensitive", headers={"Content-Type": "application/json"}
    )
    assert malformed.status_code == 422 and "sensitive" not in malformed.text
    headers = {"Origin": "http://localhost:5173", "Access-Control-Request-Method": "POST"}
    assert (await client.options(COMPARE, headers=headers)).headers[
        "access-control-allow-origin"
    ] == "http://localhost:5173"
    headers["Origin"] = "https://unapproved.example"
    assert (
        "access-control-allow-origin"
        not in (await client.options(COMPARE, headers=headers)).headers
    )


async def test_no_route_snap_zero_and_unavailable_inventory():
    runtime, sample = simulated_area(disconnected=True)
    async with connect(create_app(loader=lambda _: runtime)) as client:
        response = await client.post(COMPARE, json=sample)
        assert response.status_code == 200
        assert response.json()["state"] == "no_feasible_mapped_route"
        assert response.json()["reasons"] == ["disconnected"]
        near_gap = list(sample["origin"])
        near_gap[1] += 0.003
        bad = await client.post(COMPARE, json={**sample, "destination": near_gap})
        assert bad.status_code == 422 and bad.json()["error"]["code"] == "destination_snap_failed"
        same = await client.post(COMPARE, json={**sample, "destination": sample["origin"]})
        assert same.json()["state"] == "already_at_destination"
        assert same.json()["routes"][0]["geometry"]["type"] == "Point"
        assert same.json()["routes"][0]["mapped_places"] is None
        assert (await client.get(API + "/areas/vesu/context")).json()[
            "poi_inventory"
        ] == "unavailable"


@pytest.mark.parametrize("flag,expected", [(None, True), ("1", True), ("0", False)])
async def test_production_app_enables_expanded_by_default(monkeypatch, flag, expected):
    if flag is None:
        monkeypatch.delenv("SAFETYNAV_EXPANDED", raising=False)
    else:
        monkeypatch.setenv("SAFETYNAV_EXPANDED", flag)
    runtime, _ = simulated_area()
    observed = []

    def loader(options):
        observed.append(options.include_expanded)
        return runtime

    async with connect(create_app(loader=loader)):
        assert observed == [expected]


async def test_unavailable_network_and_internal_error_are_sanitized(tmp_path):
    async with connect(create_app(Settings(root=tmp_path))) as client:
        assert (await client.get(API + "/health")).status_code == 503
        result = await client.post(COMPARE, json=VESU)
        assert result.status_code == 503 and result.json()["error"]["code"] == "network_unavailable"
        assert str(tmp_path) not in result.text
    runtime, sample = simulated_area()

    def broken(*_):
        raise RuntimeError("private path and credentials")

    runtime.service.compare = broken
    async with connect(create_app(loader=lambda _: runtime)) as client:
        result = await client.post(COMPARE, json=sample)
        assert result.status_code == 500 and result.json()["error"]["code"] == "internal_error"
        assert "credentials" not in result.text


async def test_concurrent_route_results_do_not_mix(real_client):
    samples = [
        VESU,
        {**VIDYAVIHAR, "scenario": "late_night", "departure": "2026-11-29T23:00:00+05:30"},
    ]
    first, second = await asyncio.gather(*(real_client.post(COMPARE, json=s) for s in samples))
    assert first.status_code == second.status_code == 200
    for response, sample in zip((first, second), samples, strict=True):
        data = response.json()
        assert (
            data["area_id"] == sample["area_id"] and data["origin"]["original"] == sample["origin"]
        )
        assert data["scenario"] == sample["scenario"]
    assert first.json()["network_version"] != second.json()["network_version"]


async def test_busy_limit_preserves_health_responsiveness():
    runtime, sample = simulated_area()
    entered, release = Event(), Event()
    compare = runtime.service.compare

    def slow(*args):
        entered.set()
        assert release.wait(10)
        return compare(*args)

    runtime.service.compare = slow
    async with connect(
        create_app(Settings(max_concurrent_comparisons=1), loader=lambda _: runtime)
    ) as client:
        first = asyncio.create_task(client.post(COMPARE, json=sample))
        try:
            assert await asyncio.to_thread(entered.wait, 5)
            busy = await client.post(COMPARE, json=sample)
            assert busy.status_code == 503 and busy.json()["error"]["code"] == "service_busy"
            assert busy.headers["retry-after"] == "1"
            assert (await client.get(API + "/health")).json()["status"] == "degraded"
        finally:
            release.set()
            assert (await first).status_code == 200


async def test_one_pending_comparison_can_wait_without_admitting_an_overflow():
    runtime, sample = simulated_area()
    entered, release = Event(), Event()
    compare = runtime.service.compare

    def slow(*args):
        entered.set()
        assert release.wait(10)
        return compare(*args)

    runtime.service.compare = slow
    settings = Settings(max_concurrent_comparisons=1, max_pending_comparisons=1)
    app = create_app(settings, loader=lambda _: runtime)
    async with connect(app) as client:
        first = asyncio.create_task(client.post(COMPARE, json=sample))
        pending = None
        try:
            assert await asyncio.to_thread(entered.wait, 5)
            pending = asyncio.create_task(client.post(COMPARE, json=sample))
            async with asyncio.timeout(5):
                while app.state.comparison_admitted < 2:
                    await asyncio.sleep(0.01)
            assert not pending.done()
            assert (await client.post(COMPARE, json=sample)).status_code == 503
            assert (await client.get(API + "/health")).status_code == 200
        finally:
            release.set()
            assert (await first).status_code == 200
            if pending:
                assert (await pending).status_code == 200


@pytest.mark.parametrize(("sample", "count"), [(VESU, 2), (VIDYAVIHAR, 1)])
async def test_automatic_options_and_local_map(real_client, sample, count):
    response = await real_client.post(
        COMPARE, json={**sample, "automatic_options": True, "max_detour_pct": 20}
    )
    assert response.status_code == 200
    comparison = response.json()
    routes, roles = comparison["routes"], comparison["option_labels"]
    assert len(routes) == len(roles) == count
    assert roles[routes[0]["route_id"]] == ["fastest", "fewest_turns"]
    assert all(route["illumination"]["score"] is None for route in routes)
    assert comparison["illumination_winner"] is None
    if count == 2:
        assert roles[routes[1]["route_id"]] == ["main_road"]
        assert routes[1]["main_road_share"] > routes[0]["main_road_share"]
        assert 0 < routes[1]["detour_pct"] <= 20
    map_response = await real_client.get(f"{API}/areas/{sample['area_id']}/map")
    assert map_response.status_code == 200
    layer = map_response.json()
    assert len(layer["streets"]["features"]) > 100
    assert layer["streets"]["features"][0]["geometry"]["type"] == "LineString"
    assert "highway" in layer["streets"]["features"][0]["properties"]
    assert any("name" in item["properties"] for item in layer["streets"]["features"])
    if layer["buildings"] is not None:
        assert all(row["properties"] == {} for row in layer["buildings"]["features"])


@pytest.mark.parametrize("area_id", ["vesu", "vidyavihar"])
async def test_places_are_bounded_and_with_public_provenance(real_client, area_id):
    from shapely.geometry import shape

    base = f"{API}/areas/{area_id}"
    boundary = shape((await real_client.get(base)).json()["boundary"])
    response = await real_client.get(base + "/places")
    assert response.status_code == 200
    items = response.json()["features"]
    assert items and len({item["properties"]["entity_id"] for item in items}) == len(items)
    assert all(boundary.covers(shape(item["geometry"])) for item in items)
    assert all(item["properties"]["licenses"] for item in items)
    if area_id == "vidyavihar":
        assert any(item["properties"]["category"] == "transit" for item in items)
        assert (await real_client.get(base + "/layers")).status_code == 200
    if area_id == "vesu":
        imagery = await real_client.get(base + "/segments/imagery")
        assert imagery.status_code == 404
        assert imagery.json()["error"]["code"] == "layer_unavailable"


async def test_reliance_approach_uses_locally_reported_road_without_claiming_an_entrance(
    real_client, monkeypatch
):
    from safetynavigation.api.access import RoadApproachReview

    base_path = f"{API}/areas/vesu"
    entity = "be0537c5b42040fede44"
    inventory = (await real_client.get(base_path + "/places")).json()
    if entity not in {row["properties"]["entity_id"] for row in inventory["features"]}:
        pytest.skip("Phase 8 searchable Vesu inventory is not present")
    params = {"place_id": entity}
    monkeypatch.setattr("safetynavigation.api.routes.read_reviews", lambda *_: ())
    original_access = (await real_client.get(base_path + "/place-access", params=params)).json()
    assert original_access["preferred"] is None
    assert original_access["approximate_snap_m"] == pytest.approx(59.71, abs=0.02)
    original = {
        **VESU,
        "destination": [72.77033653, 21.14566020],
        "scenario": "late_night",
        "departure": "2026-11-29T23:00:00+05:30",
        "max_detour_pct": 30,
    }
    review = RoadApproachReview(
        place_id=entity,
        source_records=original_access["source_records"],
        original_position=tuple(original["origin"]),
        way_id=311369907,
        verification_status="road_locally_reported",
        reviewed_on="2026-11-30",
        reason="Local review identified the southern road; exact entrance not known.",
        provenance="Public market local knowledge reported in project review.",
    )
    monkeypatch.setattr("safetynavigation.api.routes.read_reviews", lambda *_: (review,))
    resolved = (await real_client.get(base_path + "/place-access", params=params)).json()[
        "preferred"
    ]
    assert resolved["source"] == "reported_road" and resolved["reference"] == "osm:way/311369907"
    before = (await real_client.post(COMPARE, json=original)).json()
    adjusted = {**original, "origin": resolved["position"]}
    after = (await real_client.post(COMPARE, json=adjusted)).json()
    assert before["routes"][0]["distance_m"] == pytest.approx(1027.45, abs=0.1)
    assert 690 < after["routes"][0]["distance_m"] < 750
    assert after["origin"]["snap_distance_m"] < 0.1


@pytest.mark.parametrize("area", ["vesu", "vesu-expanded", "vidyavihar", "unsupported"])
async def test_search_body_limits_all_areas(pilots, area):
    async with connect(create_app(loader=lambda _: pilots)) as client:
        path = f"{API}/areas/{area}/place-search"
        oversized = await client.post(path, json={"query": "x" * 4096})
        assert oversized.status_code == 413
        assert oversized.headers["cache-control"] == "no-store"
        wrong_type = await client.post(path, content="not-json")
        assert wrong_type.status_code == 415
        assert wrong_type.headers["cache-control"] == "no-store"


async def test_release_static_scope_and_privacy(tmp_path, pilots):
    from safetynavigation.api.production import create_production_app

    (tmp_path / "assets").mkdir()
    (tmp_path / "cinematic").mkdir()
    (tmp_path / "index.html").write_text("<html>release</html>", encoding="utf-8")
    (tmp_path / "assets" / "app.js").write_text("void 0", encoding="utf-8")
    (tmp_path / "private.json").write_text('{"secret": false}', encoding="utf-8")

    with pytest.raises(RuntimeError, match="expanded Vesu"):
        async with connect(create_production_app(tmp_path, loader=lambda _: pilots)):
            pass
    application = create_production_app(
        tmp_path, settings=Settings(include_expanded=False), loader=lambda _: pilots
    )
    async with connect(application) as client:
        for path in ("/", "/map", "/map/?area=vesu"):
            response = await client.get(path)
            assert response.status_code == 200 and "release" in response.text
            assert response.headers["cache-control"] == "no-cache"
            assert response.headers["referrer-policy"] == "no-referrer"
            assert response.headers["x-content-type-options"] == "nosniff"
            assert "frame-ancestors 'none'" in response.headers["content-security-policy"]
        assert (await client.get("/assets/app.js")).status_code == 200
        for path in ("/docs", "/redoc", "/private.json", "/.git/config", "/data/x", "/outputs/x"):
            assert (await client.get(path)).status_code == 404
        assert (await client.get(API + "/health")).status_code == 200
        for action in ("place-access", "viewport"):
            response = await client.get(f"{API}/areas/vesu/{action}")
            assert response.headers["cache-control"] == "no-store"


async def test_public_release_requires_matching_data_offer(tmp_path, pilots):
    from hashlib import sha256

    from safetynavigation.api.production import PUBLIC_PROFILE, create_production_app

    dist, runtime, release = (tmp_path / name for name in ("dist", "runtime", "release"))
    (dist / "assets").mkdir(parents=True)
    (dist / "cinematic").mkdir()
    (dist / "index.html").write_text("<html>planner</html>", encoding="utf-8")
    runtime.mkdir()
    release.mkdir()
    data = {"profile": PUBLIC_PROFILE, "files": {}, "bytes": 0}
    manifest = runtime / "release-manifest.json"
    manifest.write_text(json.dumps(data), encoding="utf-8")
    payloads = {"index.html": b"<html>data offer</html>", "safetynavigation-data.zip": b"fixture"}
    for name, content in payloads.items():
        (release / name).write_bytes(content)
    notice = {
        "profile": PUBLIC_PROFILE,
        "runtime_manifest_sha256": sha256(manifest.read_bytes()).hexdigest(),
        "files": {
            name: {"bytes": len(content), "sha256": sha256(content).hexdigest()}
            for name, content in payloads.items()
        },
    }
    (release / "release.json").write_text(json.dumps(notice), encoding="utf-8")
    options = Settings(root=runtime, include_expanded=False)
    app = create_production_app(
        dist, settings=options, loader=lambda _: pilots, release_dir=release
    )
    async with connect(app) as client:
        assert "data offer" in (await client.get("/data/")).text
        assert (await client.get("/data/safetynavigation-data.zip")).content == b"fixture"
    (release / "private.txt").write_text("private", encoding="utf-8")
    with pytest.raises(RuntimeError, match="release verification"):
        async with connect(app):
            pass
    with pytest.raises(RuntimeError, match="matching data offer"):
        async with connect(create_production_app(dist, settings=options, loader=lambda _: pilots)):
            pass
