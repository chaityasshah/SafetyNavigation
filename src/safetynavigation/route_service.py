"""In-process area routing for an eventual HTTP adapter."""

from datetime import datetime
from pathlib import Path
from typing import Mapping

from shapely.geometry import Point
from shapely.geometry.base import BaseGeometry

from safetynavigation.assertions import EvidenceIndex, Policy
from safetynavigation.comparison import ComparisonEngine, Request, Result
from safetynavigation.routing import WalkingNetwork


class LocationError(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


class AreaRouter:
    """Loaded network, evidence, and WGS84 endpoint boundary for one area."""

    def __init__(self, engine: ComparisonEngine, boundary: BaseGeometry):
        if boundary.geom_type not in {"Polygon", "MultiPolygon"} or not boundary.is_valid:
            raise ValueError("Provide a valid WGS84 area boundary")
        self.engine = engine
        self.boundary = boundary

    @classmethod
    def load_processed(
        cls,
        directory: Path,
        snapshot_sha256: str,
        boundary: BaseGeometry,
        *,
        evidence: EvidenceIndex | None = None,
    ) -> "AreaRouter":
        """Load a processed graph from a previously verified area snapshot."""
        network = WalkingNetwork.load(directory)
        network.graph.graph["snapshot_sha256"] = snapshot_sha256
        return cls(ComparisonEngine(network, evidence or EvidenceIndex(snapshot_sha256)), boundary)

    def compare(self, request: Request, policy: Policy = Policy()) -> Result:
        if not self.boundary.covers(Point(request.origin)):
            raise LocationError("origin_outside_supported_area")
        if not self.boundary.covers(Point(request.destination)):
            raise LocationError("destination_outside_supported_area")
        return self.engine.compare(request, policy)


class RoutingService:
    """Registry of loaded snapshots. Holds no state from route requests."""

    def __init__(self, areas: Mapping[str, AreaRouter]):
        self.areas = dict(areas)

    def compare(self, area_id: str, request: Request, policy: Policy = Policy()) -> Result:
        area = self.areas.get(area_id)
        if area is None:
            raise LocationError("area_not_loaded")
        return area.compare(request, policy)

    @staticmethod
    def request(
        origin: tuple[float, float],
        destination: tuple[float, float],
        departure: datetime,
        **settings,
    ) -> Request:
        """Construct the application default, with explicit strategy overrides."""
        settings.setdefault("search_strategy", "hybrid")
        settings.setdefault("candidate_limit", 24)
        return Request(origin, destination, departure, **settings)
