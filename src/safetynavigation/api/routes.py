"""Versioned HTTP endpoints and routing-service adapter."""

import logging
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import Field
from starlette.concurrency import run_in_threadpool
from starlette.responses import FileResponse

from safetynavigation.api.access import (
    AccessRecords,
    PlaceAccess,
    build_access,
    fallback_issue,
    mapped_records,
    read_reviews,
)
from safetynavigation.api.errors import APIError
from safetynavigation.api.geography import (
    MapLayers,
    PlaceMap,
    RasterId,
    SegmentCollection,
    SegmentLayerId,
    map_layer_list,
    place_inventory,
    search_inventory,
    segment_layer,
    web_directory,
)
from safetynavigation.api.pilots import PILOTS, Runtime
from safetynavigation.api.schemas import (
    AreaId,
    AreaSummary,
    AreaView,
    CompareRequest,
    ComparisonView,
    ContextView,
    ErrorResponse,
    HealthView,
    MapView,
    PolicyView,
    PublicModel,
)
from safetynavigation.api.viewport import EXPANDED, ViewportView, viewport_box
from safetynavigation.assertions import LOCAL, Policy
from safetynavigation.route_service import LocationError, RoutingService

LOG = logging.getLogger(__name__)
POLICY = Policy()
router = APIRouter(prefix="/api/v1")
ERRORS = {code: {"model": ErrorResponse} for code in (404, 413, 415, 422, 500, 503)}


def runtime(request: Request) -> Runtime:
    return request.app.state.runtime


PilotRuntime = Annotated[Runtime, Depends(runtime)]


def describe(area_id, loaded):
    if area_id not in PILOTS and area_id != EXPANDED:
        raise APIError(404, "unsupported_area", "This pilot area is unsupported.")
    if area_id not in loaded.areas:
        raise APIError(503, "network_unavailable", "The pilot snapshot is unavailable.")
    return loaded.areas[area_id]


@router.get("/health", response_model=HealthView, responses={503: {"model": HealthView}})
async def health(response: Response, loaded: PilotRuntime):
    ready = list(loaded.service.areas)
    pending = [area for area in set(PILOTS) | set(loaded.areas) if area not in ready]
    state = "ready" if not pending else "degraded" if ready else "unavailable"
    if not ready:
        response.status_code = 503
    return HealthView(
        status=state,
        ready_areas=ready,
        unavailable_areas=pending,
        startup_seconds=loaded.startup_seconds,
    )


@router.get("/areas", response_model=list[AreaSummary])
async def area_list(loaded: PilotRuntime):
    return list(loaded.areas.values())


@router.get(
    "/areas/{area_id}",
    response_model=AreaView,
    responses={code: ERRORS[code] for code in (404, 422, 503)},
)
async def area_detail(area_id: AreaId, loaded: PilotRuntime):
    return describe(area_id, loaded)


@router.get(
    "/areas/{area_id}/context",
    response_model=ContextView,
    responses={code: ERRORS[code] for code in (404, 422, 503)},
)
async def area_context(area_id: AreaId, loaded: PilotRuntime):
    if not describe(area_id, loaded).available:
        raise APIError(503, "network_unavailable", "The pilot snapshot is unavailable.")
    return loaded.contexts[area_id]


@router.get(
    "/areas/{area_id}/map",
    response_model=MapView,
    responses={code: ERRORS[code] for code in (404, 422, 503)},
)
async def area_map(area_id: AreaId, loaded: PilotRuntime):
    if area_id == EXPANDED:
        raise APIError(422, "viewport_required", "Use the bounded viewport for the expanded pilot.")
    if not describe(area_id, loaded).available or area_id not in loaded.maps:
        raise APIError(503, "network_unavailable", "The local street map is unavailable.")
    return loaded.maps[area_id]


def require_context(area_id, loaded):
    area = describe(area_id, loaded)
    if not area.available:
        raise APIError(503, "network_unavailable", "The pilot snapshot is unavailable.")
    return area


@router.get("/areas/{area_id}/places", response_model=PlaceMap)
def area_places(area_id: AreaId, loaded: PilotRuntime):
    require_context(area_id, loaded)
    if area_id == EXPANDED:
        raise APIError(422, "viewport_required", "Use the viewport or place search for this pilot.")
    context = loaded.contexts[area_id]
    return search_inventory(loaded.root, area_id) or place_inventory(
        loaded.root, area_id, context.boundary, context.mapped_places
    )


@router.get("/areas/{area_id}/place-access", response_model=PlaceAccess)
def area_place_access(
    area_id: AreaId,
    loaded: PilotRuntime,
    place_id: Annotated[str, Query(min_length=1, max_length=180)],
):
    if area_id == EXPANDED:
        place = expanded(loaded, area_id).by_id.get(place_id)
    else:
        inventory = area_places(area_id, loaded)
        place = next(
            (feature for feature in inventory.features if feature.properties.entity_id == place_id),
            None,
        )
    if place is None:
        raise APIError(404, "unknown_place", "This mapped place is unavailable in the pilot.")
    router_area = loaded.service.areas[area_id]
    records = mapped_records(loaded.root, area_id)
    result = build_access(
        place,
        router_area,
        records,
        read_reviews(loaded.root, "vesu" if area_id == EXPANDED else area_id),
    )
    if area_id == EXPANDED:
        # Cached mapped evidence applies only to the convenience snap from a place marker.
        issue = (
            "multiple_options"
            if result.options and result.preferred is None
            else fallback_issue(router_area.engine.network, place.geometry.coordinates, records)
            if isinstance(records, AccessRecords)
            else "no_unique_snap"
        )
        return result.model_copy(update={"fallback_issue": issue})
    return result


def expanded(loaded, area_id):
    require_context(area_id, loaded)
    if area_id != EXPANDED or loaded.expanded_map is None:
        raise APIError(
            404, "viewport_unavailable", "The expanded map is unavailable for this pilot."
        )
    return loaded.expanded_map


@router.get("/areas/{area_id}/viewport", response_model=ViewportView)
def area_viewport(
    area_id: AreaId,
    loaded: PilotRuntime,
    bbox: Annotated[str, Query(max_length=110)],
    zoom: Annotated[int, Query(ge=10, le=20)],
    buildings: bool = True,
    context: bool = False,
):
    try:
        window = viewport_box(tuple(map(float, bbox.split(","))))
    except ValueError:
        raise APIError(422, "invalid_viewport", "Use a local, ordered map viewport.") from None
    area = require_context(area_id, loaded)
    if context and not map_layer_list(loaded.root, area_id, area.network_version).segment_context:
        raise APIError(404, "layer_unavailable", "The requested segment context is unavailable.")
    return expanded(loaded, area_id).view(window, zoom, buildings, context)


class PlaceQuery(PublicModel):
    query: Annotated[str, Field(min_length=2, max_length=100)]


@router.post("/areas/{area_id}/place-search", response_model=PlaceMap)
def area_place_search(
    area_id: AreaId, payload: PlaceQuery, response: Response, loaded: PilotRuntime
):
    response.headers["Cache-Control"] = "no-store"
    return expanded(loaded, area_id).search(payload.query)


@router.get("/areas/{area_id}/layers", response_model=MapLayers)
def area_layers(area_id: AreaId, loaded: PilotRuntime):
    area = require_context(area_id, loaded)
    return map_layer_list(loaded.root, area_id, area.network_version)


@router.get("/areas/{area_id}/layers/{layer}.png", response_class=FileResponse)
def area_raster(area_id: AreaId, layer: RasterId, loaded: PilotRuntime):
    area = require_context(area_id, loaded)
    layers = map_layer_list(loaded.root, area_id, area.network_version)
    if loaded.root is None or layer not in layers.rasters:
        raise APIError(404, "layer_unavailable", "The requested raster layer is unavailable.")
    return FileResponse(
        web_directory(loaded.root, area_id) / f"{layer}.png",
        media_type="image/png",
        headers={"Cache-Control": "no-cache"},
    )


@router.get("/areas/{area_id}/segments/{layer}", response_model=SegmentCollection)
def area_segments(area_id: AreaId, layer: SegmentLayerId, loaded: PilotRuntime):
    area = require_context(area_id, loaded)
    result = segment_layer(loaded.root, area_id, layer, area.network_version)
    if result is None:
        raise APIError(404, "layer_unavailable", "The requested segment layer is unavailable.")
    return result


@router.get("/policies", response_model=PolicyView)
async def policies():
    defaults = RoutingService.request((0, 0), (0, 0), datetime(2026, 1, 1, 20, tzinfo=LOCAL))
    return PolicyView(
        illumination=POLICY,
        timezone=LOCAL.key,
        scenarios={"evening": "18:00–22:00", "late_night": "22:00–02:00"},
        preferences=["distance", "main_road", "fewest_turns"],
        max_detour_pct=30,
        max_snap_m=defaults.max_snap_m,
        candidate_limit=defaults.candidate_limit,
        search_strategy=defaults.search_strategy,
        nearby_overlap_tolerance_m=defaults.nearby_m,
        max_overlap=defaults.max_overlap,
        walking_kmh=defaults.walk_kmh,
        notes="Mapped preferences describe route geometry. Illumination gates are experimental.",
    )


def compare_sync(loaded, payload):
    query = loaded.service.request(
        payload.origin,
        payload.destination,
        payload.effective_departure(),
        preference=payload.preference,
        automatic_options=payload.automatic_options,
        contextual_options=payload.automatic_options and payload.area_id == EXPANDED,
        detour_limit=payload.max_detour_pct / 100,
        search_strategy="penalty" if payload.area_id == EXPANDED else "hybrid",
    )
    result = loaded.service.compare(payload.area_id, query, POLICY)
    if result.search_stop == "snap_failed":
        reason = (
            "origin_snap_failed"
            if "origin_snap_failed" in result.reasons
            else ("destination_snap_failed")
        )
        raise APIError(422, reason, "The endpoint could not be snapped to a unique nearby walk.")
    return ComparisonView.model_validate({**result.payload(), "area_id": payload.area_id})


@router.post("/routes/compare", response_model=ComparisonView, responses=ERRORS)
async def compare(payload: CompareRequest, request: Request, loaded: PilotRuntime):
    if not describe(payload.area_id, loaded).available:
        raise APIError(503, "network_unavailable", "The pilot snapshot is unavailable.")
    state = request.app.state
    if state.comparison_admitted >= state.comparison_capacity:
        raise APIError(503, "service_busy", "Comparison slots are busy. Try again.", retry=True)
    state.comparison_admitted += 1
    try:
        async with state.comparison_slots:
            return await run_in_threadpool(compare_sync, loaded, payload)
    except LocationError as exc:
        raise APIError(422, exc.code, "Select an endpoint within the pilot boundary.") from None
    except APIError:
        raise
    except Exception as exc:
        LOG.error("Route comparison failed (%s)", type(exc).__name__)
        raise APIError(
            500, "internal_error", "The route comparison could not be completed."
        ) from None
    finally:
        state.comparison_admitted -= 1
