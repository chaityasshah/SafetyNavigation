"""Public request and response models. Keep provider internals outside this contract."""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    computed_field,
    field_validator,
    model_validator,
)

from safetynavigation.assertions import LOCAL, Policy, scenario

Scenario = Literal["evening", "late_night"]
Preference = Literal["distance", "main_road", "fewest_turns"]
Longitude = Annotated[float, Field(strict=True, ge=-180, le=180)]
Latitude = Annotated[float, Field(strict=True, ge=-90, le=90)]
Position = tuple[Longitude, Latitude]
AreaId = Annotated[
    str, StringConstraints(strict=True, min_length=1, max_length=32, pattern=r"^[a-z][a-z0-9_-]*$")
]
Inventory = Literal["partial", "inventory_complete", "unavailable"]


class PublicModel(BaseModel):
    model_config = ConfigDict(from_attributes=True, allow_inf_nan=False)


class CompareRequest(PublicModel):
    model_config = ConfigDict(extra="forbid")
    area_id: AreaId
    origin: Position
    destination: Position
    scenario: Scenario
    departure: AwareDatetime | None = None
    preference: Preference = "distance"
    automatic_options: bool = False
    max_detour_pct: Annotated[float, Field(strict=True, ge=0, le=30)] = 30

    @field_validator("departure", mode="before")
    @classmethod
    def iso_timestamp(cls, value):
        if value is not None and (
            not isinstance(value, str) or len(value) > 40 or "T" not in value
        ):
            raise ValueError("Use an ISO date-time with an explicit offset")
        return value

    @model_validator(mode="after")
    def verify_scenario(self):
        if self.departure and (
            not 2000 <= self.departure.year <= 2100 or scenario(self.departure) != self.scenario
        ):
            raise ValueError("Departure must match the scenario in Asia/Kolkata")
        return self

    def effective_departure(self) -> datetime:
        if self.departure is not None:
            return self.departure
        hour = 20 if self.scenario == "evening" else 23
        return datetime.now(LOCAL).replace(hour=hour, minute=0, second=0, microsecond=0)


class PointGeometry(PublicModel):
    type: Literal["Point"]
    coordinates: Position


class LineGeometry(PublicModel):
    type: Literal["LineString"]
    coordinates: Annotated[list[Position], Field(min_length=2)]


class PolygonGeometry(PublicModel):
    type: Literal["Polygon"]
    coordinates: list[list[Position]]


class MultiPolygonGeometry(PublicModel):
    type: Literal["MultiPolygon"]
    coordinates: list[list[list[Position]]]


Boundary = Annotated[PolygonGeometry | MultiPolygonGeometry, Field(discriminator="type")]


class EndpointView(PublicModel):
    original: Position
    snapped: Position | None
    snap_distance_m: float | None


class WindowView(PublicModel):
    start_m: float
    end_m: float
    score: float


class IlluminationView(PublicModel):
    coverage: float
    sufficiency: float
    score: float | None
    bounds: tuple[float, float]
    weakest_bounds: tuple[float, float] | None
    weakest_supported: WindowView | None
    longest_insufficient: tuple[float, float]
    reason_codes: list[str]
    observation_dates: list[str]


class PlaceView(PublicModel):
    entity_id: str
    category: str
    sources: list[str]
    distance_m: float
    lon_lat: Position
    name: str | None
    status: str


class MappedContextView(PublicModel):
    establishment_share: Annotated[float, Field(ge=0, le=1)] | None
    footprint_share: Annotated[float, Field(ge=0, le=1)]
    longest_mapped_gap_m: Annotated[float, Field(ge=0)] | None


class RouteView(PublicModel):
    route_id: str
    geometry: Annotated[PointGeometry | LineGeometry, Field(discriminator="type")]
    distance_m: float
    duration_min: float
    detour_pct: float | None
    physical_overlap: float
    near_parallel_overlap: float
    main_road_share: float | None
    turns: int
    illumination: IlluminationView
    mapped_places: list[PlaceView] | None
    gate_failures: list[str]
    measured_illumination_m: float
    supported_indicators: list[str]
    mapped_context: MappedContextView | None = None

    @computed_field
    @property
    def missing_critical_indicators(self) -> list[Literal["lighting"]]:
        start, end = self.illumination.longest_insufficient
        if self.distance_m and (self.illumination.coverage < 1 - 1e-8 or end > start):
            return ["lighting"]
        return []


class ComparisonView(PublicModel):
    area_id: AreaId
    state: Literal[
        "already_at_destination",
        "no_feasible_mapped_route",
        "shortest_only",
        "insufficient_evidence",
        "unranked_evidence_comparison",
        "better_supported_illumination_route",
    ]
    reasons: list[str]
    explanation: str
    routes: list[RouteView]
    illumination_winner: str | None
    preference: Preference
    preference_route: str | None
    option_labels: dict[
        str, list[Literal["fastest", "illumination", "main_road", "fewest_turns", "contextual"]]
    ] = Field(default_factory=dict)
    context_status: (
        Literal[
            "offered",
            "unavailable",
            "no_distinct_candidate",
            "outside_comparable_coverage",
            "no_material_improvement",
            "overlaps_displayed_route",
        ]
        | None
    ) = None
    supported_average_leaders: list[str]
    candidates_examined: int
    distinct_from_baseline_pool: int
    search_stop: str
    policy: Policy
    network_version: str
    departure: AwareDatetime
    scenario: Scenario
    walking_kmh: float
    attribution: list[str]
    search_strategy: str
    similar_candidates: int
    duplicate_candidates: int
    poi_inventory: Inventory
    poi_inventory_note: str
    snap_detail: str | None
    origin: EndpointView
    destination: EndpointView


class AreaSummary(PublicModel):
    area_id: AreaId
    name: str
    center: Position
    available: bool
    provisional: bool


class AreaView(AreaSummary):
    boundary: Boundary | None
    supported_routing_extent: str
    network_version: str | None = None
    osm_base_utc: str | None = None
    context_layers: list[str]
    poi_inventory: Inventory = "unavailable"
    evidence_availability: str
    limitations: list[str]
    attribution: list[str]


class PlaceProperties(PublicModel):
    entity_id: str
    name: str | None
    category: str
    source: Literal["OpenStreetMap"]
    potential_assistance: bool


class PlaceFeature(PublicModel):
    type: Literal["Feature"] = "Feature"
    geometry: PointGeometry
    properties: PlaceProperties


class PlaceCollection(PublicModel):
    type: Literal["FeatureCollection"] = "FeatureCollection"
    features: list[PlaceFeature]


class ContextView(PublicModel):
    area_id: AreaId
    boundary: Boundary
    mapped_places: PlaceCollection | None
    poi_inventory: Inventory
    poi_inventory_note: str
    evidence_availability: str
    attribution: list[str]


class StreetFeature(PublicModel):
    type: Literal["Feature"] = "Feature"
    geometry: LineGeometry
    properties: dict[str, str]


class StreetCollection(PublicModel):
    type: Literal["FeatureCollection"] = "FeatureCollection"
    features: list[StreetFeature]


class BuildingFeature(PublicModel):
    type: Literal["Feature"] = "Feature"
    geometry: Boundary
    properties: dict[str, str] = Field(default_factory=dict)


class BuildingCollection(PublicModel):
    type: Literal["FeatureCollection"] = "FeatureCollection"
    features: list[BuildingFeature]


class MapView(PublicModel):
    streets: StreetCollection
    buildings: BuildingCollection | None = None
    water: BuildingCollection | None = None
    waterways: StreetCollection | None = None


class HealthView(PublicModel):
    status: Literal["ready", "degraded", "unavailable"]
    ready_areas: list[AreaId]
    unavailable_areas: list[AreaId]
    startup_seconds: float


class PolicyView(PublicModel):
    illumination: Policy
    timezone: str
    scenarios: dict[Scenario, str]
    preferences: list[Preference]
    max_detour_pct: float
    max_snap_m: float
    candidate_limit: int
    search_strategy: str
    nearby_overlap_tolerance_m: float
    max_overlap: float
    walking_kmh: float
    notes: str


class ErrorField(PublicModel):
    field: str
    code: str


class ErrorDetail(PublicModel):
    code: str
    message: str
    fields: list[ErrorField] = Field(default_factory=list)


class ErrorResponse(PublicModel):
    error: ErrorDetail
