"""Load and expose only the local pilot assets approved for the HTTP adapter."""

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from time import perf_counter
from typing import Any

import geopandas as gpd
from pyproj import Transformer
from shapely import transform
from shapely.geometry import Point, mapping

from safetynavigation.api.config import Settings
from safetynavigation.api.schemas import AreaView, ContextView, MapView, PlaceCollection
from safetynavigation.api.viewport import EXPANDED, ExpandedViewport
from safetynavigation.assertions import EvidenceIndex
from safetynavigation.comparison import ComparisonEngine
from safetynavigation.mapped_context import FRONTAGE_CATEGORIES, MappedContextIndex
from safetynavigation.osm_features import UTM, WGS84, inventory_pois, walking_graph
from safetynavigation.osm_snapshot import load_snapshot
from safetynavigation.pilot_boundaries import study_areas
from safetynavigation.route_context import HELP_CATEGORIES, PlaceIndex
from safetynavigation.route_service import AreaRouter, RoutingService
from safetynavigation.routing import WalkingNetwork

LOG = logging.getLogger(__name__)
PILOTS = {"vesu": "vesu", "vidyavihar": "mumbai"}
ATTRIBUTION = ("© OpenStreetMap contributors · https://www.openstreetmap.org/copyright",)
OSM_PLACES = HELP_CATEGORIES | {"shop", "food_drink_market"}
POI_NOTE = "Partial OpenStreetMap snapshot. Access, hours and staffing are unverified."
EVIDENCE_GAP = "No qualifying verified nighttime illumination observations loaded."


@dataclass(frozen=True)
class Runtime:
    service: RoutingService
    areas: dict[str, AreaView]
    contexts: dict[str, ContextView]
    startup_seconds: float
    maps: dict[str, MapView] = field(default_factory=dict)
    root: Path | None = None
    expanded_map: ExpandedViewport | None = None


def read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def normalized_places(frame, metric_crs):
    frame = frame.to_crs(metric_crs)
    frame = frame.loc[frame.category.isin(OSM_PLACES)].copy()
    frame["entity_id"] = frame.osm_sources.map(lambda sources: f"osm:{sources[0]}")
    frame["sources"] = [("osm",)] * len(frame)
    frame.geometry = frame.geometry.representative_point()
    return frame


def place_layer(frame, pilot):
    filtered = frame.loc[frame.geometry.covered_by(pilot)].to_crs(WGS84)
    return PlaceCollection.model_validate(
        {
            "features": [
                {
                    "geometry": mapping(row.geometry),
                    "properties": {
                        "entity_id": row.entity_id,
                        "name": row.name,
                        "category": row.category,
                        "source": "OpenStreetMap",
                        "potential_assistance": row.category in HELP_CATEGORIES,
                    },
                }
                for row in sorted(filtered.itertuples(index=False), key=lambda row: row.entity_id)
            ]
        }
    )


def assets(root, area_id, config, scope):
    if area_id == "vesu":
        directory = root / "data/vesu"
        processed = directory / "processed"
        manifest = read_json(directory / "manifest.json")
        network = WalkingNetwork.load(processed)
        try:
            points = gpd.read_parquet(processed / "pois.parquet")
        except OSError, ValueError:
            points = None
        return network, manifest, points
    if area_id == EXPANDED:
        directory = root / "data/vesu-expanded"
        processed = directory / "processed"
        manifest = read_json(directory / "manifest.json")
        return (
            WalkingNetwork.load(processed),
            {
                "response_sha256": manifest["output_files"]["edges.parquet"]["sha256"],
                "osm_base_utc": manifest["osm_source"]["replication_timestamp_utc"],
            },
            gpd.read_parquet(processed / "pois.parquet"),
        )
    directory = root / "data/remote_sensing"
    query = (root / config["osm_query"]).read_text(encoding="utf-8").strip()
    elements, manifest = load_snapshot(query, directory / config["osm_snapshot"], offline=True)
    graph, _, _ = walking_graph(elements, scope)
    points, _ = inventory_pois(elements, scope)
    return WalkingNetwork(graph), manifest, points


def display_mapping(geometry):
    # Six WGS84 decimal places are about 0.11 m at these latitudes.
    return mapping(transform(geometry, lambda coordinates: coordinates.round(6)))


def map_layers(root, area_id, network, scope):
    streets = {}
    for _, _, edge in network.graph.edges(data=True):
        segment = edge["segment_id"]
        if segment in streets:
            continue
        line = network.lines[segment]
        road = edge.get("highway")
        if not isinstance(road, str):
            road = ""
        name = edge.get("name")
        properties = {"highway": road}
        if isinstance(name, str) and name.strip():
            properties["name"] = name.strip()
        streets[segment] = {
            "geometry": display_mapping(transform(line, network.unproject, interleaved=False)),
            "properties": properties,
        }
    buildings = None
    file = "Vesu_Buildings_V3.geojson" if area_id == "vesu" else "Mumbai_Buildings_V3.geojson"
    path = root / "data/remote_sensing" / file
    if not path.is_file():
        return MapView.model_validate({"streets": {"features": list(streets.values())}})
    try:
        frame = gpd.read_file(path).to_crs(UTM)
        selected = frame.geometry.iloc[frame.sindex.query(scope, predicate="intersects")]
        shapes = selected.simplify(0.35).to_crs(WGS84)
        buildings = {
            "features": [
                {"geometry": display_mapping(shape)}
                for shape in shapes
                if shape.geom_type in {"Polygon", "MultiPolygon"} and not shape.is_empty
            ]
        }
    except (OSError, ValueError, AttributeError) as error:
        LOG.info("Optional building map unavailable for %s (%s)", area_id, type(error).__name__)
    return MapView.model_validate(
        {"streets": {"features": list(streets.values())}, "buildings": buildings}
    )


def load_runtime(settings: Settings) -> Runtime:
    started = perf_counter()
    root = settings.root
    metadata, contexts, routers, maps = {}, {}, {}, {}
    try:
        configs = read_json(root / "config/remote_sensing.json")
        if configs["metric_crs"] != UTM or not isinstance(configs["areas"], dict):
            raise ValueError("Cached pilot CRS does not match the walking network")
    except (OSError, ValueError, KeyError, TypeError) as error:
        LOG.warning("Pilot configuration unavailable (%s)", type(error).__name__)
        return Runtime(RoutingService({}), {}, {}, perf_counter() - started)

    project = Transformer.from_crs(UTM, WGS84, always_xy=True).transform
    enabled = PILOTS | ({EXPANDED: EXPANDED} if settings.include_expanded else {})
    expanded_map = None
    for area_id, config_id in enabled.items():
        try:
            if area_id == EXPANDED:
                config = read_json(root / "config/vesu_expanded.json")
                config["export_radius_m"] = config["report_radius_m"] + config["buffer_m"]
                config["name"] = "Vesu, Surat · 5 km"
            else:
                config = dict(configs["areas"][config_id])
            name, center = config["name"], config["center_lon_lat"]
            metadata[area_id] = AreaView(
                area_id=area_id,
                name=name,
                center=center,
                available=False,
                provisional=area_id == "vidyavihar",
                boundary=None,
                supported_routing_extent="Both endpoints must lie in the pilot boundary.",
                context_layers=[],
                evidence_availability=EVIDENCE_GAP,
                limitations=["Pedestrian access and nighttime conditions are unverified."],
                attribution=ATTRIBUTION,
            )
        except OSError, KeyError, TypeError, ValueError:
            LOG.warning("Invalid configuration for %s", area_id)
            continue
        if area_id == "vidyavihar":
            metadata[area_id].limitations.append("Provisional remote-only pilot.")
        try:
            if "boundaries" in config:
                config["boundaries"] = root / config["boundaries"]
            pilot, scope = study_areas(config, UTM)
            boundary = transform(pilot, project, interleaved=False)
            network, stamp, frame = assets(root, area_id, config, scope)
            version = stamp["response_sha256"]
            network.graph.graph["snapshot_sha256"] = version
            if area_id == EXPANDED:
                network.graph.graph["projected_candidate_heuristic"] = True
                # Warm immutable topology and its ordered search index before serving requests.
                _ = network.indexed_topology
            else:
                _ = network.expanded_topology
            places = layer = None
            if frame is not None:
                try:
                    frame = normalized_places(frame, UTM)
                    layer = place_layer(frame, pilot) if area_id != EXPANDED else None
                    places = PlaceIndex(frame, network, note=POI_NOTE)
                except (
                    OSError,
                    ValueError,
                    KeyError,
                    AttributeError,
                    IndexError,
                    TypeError,
                ) as error:
                    LOG.warning("POI layer unavailable for %s (%s)", area_id, type(error).__name__)
                    layer = None
            engine = ComparisonEngine(
                network, EvidenceIndex(version), places=places, attribution=ATTRIBUTION
            )
            context = ContextView(
                area_id=area_id,
                boundary=mapping(boundary),
                mapped_places=layer,
                poi_inventory="partial" if frame is not None else "unavailable",
                poi_inventory_note=POI_NOTE if frame is not None else "No POI inventory loaded.",
                evidence_availability=EVIDENCE_GAP,
                attribution=ATTRIBUTION,
            )
            router = AreaRouter(engine, boundary)
            metadata[area_id] = metadata[area_id].model_copy(
                update={
                    "available": True,
                    "boundary": context.boundary,
                    "network_version": version,
                    "osm_base_utc": stamp.get("osm_base_utc"),
                    "poi_inventory": context.poi_inventory,
                    "context_layers": ["boundary", "evidence_availability"]
                    + (["mapped_places"] if layer is not None else []),
                }
            )
            routers[area_id], contexts[area_id] = router, context
            try:
                if area_id == EXPANDED:
                    expanded_map = ExpandedViewport(root, network, boundary)
                    venues = [
                        Point(*network.project(*place.geometry.coordinates))
                        for place in expanded_map.places
                        if place.properties.name
                        and place.properties.category in FRONTAGE_CATEGORIES
                    ]
                    if venues:
                        engine.context = MappedContextIndex(network, pilot, venues)
                else:
                    maps[area_id] = map_layers(root, area_id, network, scope)
            except (OSError, ValueError, TypeError, KeyError) as error:
                LOG.warning("Map layer unavailable for %s (%s)", area_id, type(error).__name__)
        except Exception as error:
            # Keep other pilots available. Filesystem paths and raw provider errors stay private.
            LOG.warning("Network unavailable for %s (%s)", area_id, type(error).__name__)
    return Runtime(
        RoutingService(routers),
        metadata,
        contexts,
        perf_counter() - started,
        maps,
        root,
        expanded_map,
    )
