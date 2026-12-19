"""Read optional public context on demand, separate from route evaluation."""

import json
import logging
from functools import lru_cache
from math import isfinite
from pathlib import Path
from typing import Literal

import geopandas as gpd
from pydantic import Field
from shapely.geometry import Point, mapping, shape

from safetynavigation.api.schemas import (
    LineGeometry,
    PlaceCollection,
    PointGeometry,
    Position,
    PublicModel,
)
from safetynavigation.osm_features import WGS84
from safetynavigation.osm_snapshot import load_snapshot

LOG = logging.getLogger(__name__)
RasterId = Literal["viirs", "landcover", "built", "trees"]
SegmentLayerId = Literal["segment_context", "imagery"]
RASTERS = ("viirs", "landcover", "built", "trees")
AREA_KEYS = {"vesu": "vesu", "vidyavihar": "mumbai"}
PLACE_NOTE = (
    "Partial mapped inventory. Opening hours, staffing and pedestrian access are unverified."
)
DERIVED_FIELDS = (
    "length_m",
    "viirs_avg_rad_valid_pct",
    "viirs_avg_rad_length_weighted",
    "building_area_fraction_25m",
    "dw_built_mean_25m",
    "dw_trees_mean_25m",
)
PUBLIC_LICENSES = {"Apache-2.0", "CC0-1.0", "CDLA-Permissive-2.0", "ODbL-1.0"}


class PlaceMapProperties(PublicModel):
    entity_id: str
    name: str | None
    category: str
    sources: list[str]
    providers: list[str]
    licenses: list[str]
    hours_state: str
    potential_assistance: bool
    aliases: list[str] = Field(default_factory=list)
    address: str | None = None
    location_hint: str | None = None
    use_review_url: str | None = None
    map_visible: bool = True
    source_records: list[str] = Field(default_factory=list)


class PlaceMapFeature(PublicModel):
    type: Literal["Feature"] = "Feature"
    geometry: PointGeometry
    properties: PlaceMapProperties


class PlaceMap(PublicModel):
    type: Literal["FeatureCollection"] = "FeatureCollection"
    features: list[PlaceMapFeature]
    inventory: Literal["partial", "unavailable"]
    note: str = PLACE_NOTE


class SegmentFeature(PublicModel):
    type: Literal["Feature"] = "Feature"
    geometry: LineGeometry
    properties: dict[str, float | str | None]


class SegmentCollection(PublicModel):
    type: Literal["FeatureCollection"] = "FeatureCollection"
    features: list[SegmentFeature]


class RasterLayer(PublicModel):
    title: str
    period: str
    resolution: str
    unit: str
    source: str
    url: str
    note: str
    legend: list[tuple[str, str]]
    coordinates: tuple[Position, Position, Position, Position]


class MapLayers(PublicModel):
    rasters: dict[RasterId, RasterLayer] = Field(default_factory=dict)
    segment_context: bool = False
    imagery: bool = False
    imagery_cutoff: str | None = None
    imagery_reference: str | None = None


def json_file(path):
    return json.loads(path.read_text(encoding="utf-8"))


def enriched_paths(root):
    base = root / "data/vesu/enrichment"
    return base / "entities.parquet", base / "place_records.parquet"


@lru_cache(maxsize=4)
def enriched_places(entities, records, boundary_json, _revision):
    entities = gpd.read_parquet(entities).to_crs(WGS84)
    boundary = shape(json.loads(boundary_json))
    entities = entities.loc[entities.geometry.covered_by(boundary)]
    records = gpd.read_parquet(records, columns=["source", "source_id", "lineage", "geometry"])
    lineage = {
        f"{row.source}:{row.source_id}": json.loads(row.lineage)
        for row in records.itertuples(index=False)
    }
    features = []
    for row in entities.itertuples(index=False):
        record_ids = json.loads(row.record_ids)
        if not record_ids or any(record not in lineage for record in record_ids):
            raise ValueError("Place entity missing source lineage")
        sources = [item for record in record_ids for item in lineage[record]]
        licenses = {item.get("license") for item in sources}
        if not licenses or not licenses <= PUBLIC_LICENSES:
            raise ValueError("Place entity missing reusable source terms")
        features.append(
            PlaceMapFeature(
                geometry=mapping(row.geometry),
                properties=PlaceMapProperties(
                    entity_id=str(row.entity_id),
                    name=row.name if isinstance(row.name, str) and row.name.strip() else None,
                    category=str(row.category),
                    sources=json.loads(row.sources),
                    source_records=sorted(record_ids),
                    providers=sorted(
                        {item["provider"] for item in sources if item.get("provider")}
                    ),
                    licenses=sorted(licenses),
                    hours_state=str(row.hours_state),
                    potential_assistance=row.category
                    in {"clinic", "hospital", "pharmacy", "police"},
                ),
            )
        )
    return PlaceMap(features=features, inventory="partial")


@lru_cache(maxsize=4)
def secondary_landmarks(root, boundary_json, _revision):
    """Read named station, junction and gate nodes from the cached road extract."""
    config = json_file(root / "config/remote_sensing.json")["areas"]["mumbai"]
    query = (root / config["osm_query"]).read_text(encoding="utf-8").strip()
    elements, _ = load_snapshot(
        query, root / "data/remote_sensing" / config["osm_snapshot"], offline=True
    )
    boundary = shape(json.loads(boundary_json))
    seen = set()
    features = []
    for row in elements:
        tags = row.get("tags", {})
        name = tags.get("name", "").strip()
        if row["type"] != "node" or not name or name.casefold() in seen:
            continue
        point = Point(row["lon"], row["lat"])
        if not boundary.covers(point):
            continue
        if tags.get("railway") == "station" or tags.get("public_transport"):
            category = "transit"
        elif tags.get("junction") or tags.get("highway") == "traffic_signals":
            category = "junction"
        elif tags.get("entrance") or tags.get("barrier") == "gate":
            category = "entrance"
        else:
            continue
        seen.add(name.casefold())
        features.append(
            PlaceMapFeature(
                geometry=mapping(point),
                properties=PlaceMapProperties(
                    entity_id=f"osm:node/{row['id']}",
                    name=name,
                    category=category,
                    sources=["osm"],
                    source_records=[f"osm:node/{row['id']}"],
                    providers=[],
                    licenses=["ODbL-1.0"],
                    hours_state="unknown",
                    potential_assistance=False,
                ),
            )
        )
    return features


def place_inventory(root, area, boundary, mapped_places: PlaceCollection | None):
    if root is not None and area == "vesu":
        entities, records = enriched_paths(root)
        try:
            revision = entities.stat().st_mtime_ns, records.stat().st_mtime_ns
            return enriched_places(entities, records, boundary.model_dump_json(), revision)
        except (OSError, ValueError, AttributeError, KeyError, TypeError) as exc:
            LOG.info("Enriched place inventory unavailable (%s)", type(exc).__name__)
    if mapped_places is None:
        return PlaceMap(
            features=[], inventory="unavailable", note="No local place inventory loaded."
        )
    features = [
        PlaceMapFeature(
            geometry=row.geometry,
            properties=PlaceMapProperties(
                entity_id=row.properties.entity_id,
                name=row.properties.name,
                category=row.properties.category,
                sources=["osm"],
                source_records=[row.properties.entity_id],
                providers=[],
                licenses=["ODbL-1.0"],
                hours_state="unknown",
                potential_assistance=row.properties.category
                in {"clinic", "hospital", "pharmacy", "police"},
            ),
        )
        for row in mapped_places.features
    ]
    if root is not None and area == "vidyavihar":
        try:
            config = json_file(root / "config/remote_sensing.json")["areas"]["mumbai"]
            snapshot = root / "data/remote_sensing" / config["osm_snapshot"]
            landmarks = secondary_landmarks(
                root, boundary.model_dump_json(), snapshot.stat().st_mtime_ns
            )
            known = {item.properties.entity_id for item in features}
            features.extend(item for item in landmarks if item.properties.entity_id not in known)
        except (OSError, ValueError, AttributeError, KeyError, TypeError) as exc:
            LOG.info("Named transit and landmark inventory unavailable (%s)", type(exc).__name__)
        return PlaceMap(
            features=features,
            inventory="partial",
            note=(
                "Partial OpenStreetMap extract with landmarks and transit points. "
                "Business coverage is unavailable."
            ),
        )
    return PlaceMap(features=features, inventory="partial")


@lru_cache(maxsize=4)
def read_search_inventory(path, _revision):
    return PlaceMap.model_validate_json(path.read_text(encoding="utf-8"))


def search_inventory(root, area):
    if root is None:
        return None
    path = root / "data/location-search" / area / "inventory.json"
    try:
        return read_search_inventory(path, path.stat().st_mtime_ns)
    except (OSError, ValueError) as exc:
        LOG.info("Expanded location inventory unavailable (%s)", type(exc).__name__)
        return None


def web_directory(root: Path, area: str):
    if area == "vesu-expanded":
        return root / "data/vesu-expanded/web"
    return root / "data/remote_sensing/web" / area


def segment_path(root: Path, area: str):
    return root / "data/remote_sensing/processed" / AREA_KEYS[area] / "segment_context.parquet"


def imagery_directory(root: Path):
    return root / "data/remote_sensing/imagery/mumbai"


def imagery_receipt(root, version):
    directory = imagery_directory(root)
    try:
        receipt = json_file(directory / "report.json")
        if (directory / "segment_proximity.json").is_file() and version == receipt["osm_snapshot"][
            "response_sha256"
        ]:
            return (
                receipt["capture_cutoffs_utc_inclusive"]["preceding_12_months"],
                receipt["reference_date_utc"],
            )
    except OSError, ValueError, KeyError, TypeError:
        pass
    return None


def map_layer_list(root, area, version):
    if root is None:
        return MapLayers()
    if area == "vesu-expanded":
        try:
            environment = json_file(root / "data/vesu-expanded/environment-manifest.json")
            if environment["network_sha256"] != version:
                return MapLayers()
        except OSError, ValueError, KeyError, TypeError:
            return MapLayers()
    folder = web_directory(root, area)
    rasters = {}
    try:
        manifest = json_file(folder / "layers.json")
        for key in RASTERS:
            if key in manifest and (folder / f"{key}.png").is_file():
                rasters[key] = RasterLayer.model_validate(manifest[key])
    except OSError, ValueError, TypeError:
        pass
    receipt = imagery_receipt(root, version) if area == "vidyavihar" else None
    segments = (
        (root / "data/vesu-expanded/processed/environment-segments.parquet").is_file()
        if area == "vesu-expanded"
        else segment_path(root, area).is_file()
    )
    return MapLayers(
        rasters=rasters,
        segment_context=segments,
        imagery=bool(receipt) and segments,
        imagery_cutoff=receipt[0] if receipt else None,
        imagery_reference=receipt[1] if receipt else None,
    )


def scalar(value):
    return float(value) if isfinite(value) else None


@lru_cache(maxsize=8)
def load_segment_layer(segments, proximity, _revision):
    columns = ["segment_id", "geometry", *(() if proximity else DERIVED_FIELDS)]
    frame = gpd.read_parquet(segments, columns=columns).to_crs(WGS84)
    if proximity:
        report = json_file(proximity)["reporting"]
        historical = {row["segment_id"]: row["covered_m"] for row in report["all_20m"]}
        recent = {row["segment_id"]: row["covered_m"] for row in report["preceding_12_months_20m"]}
        if set(frame.segment_id) != set(historical) or set(historical) != set(recent):
            raise ValueError("Imagery coverage and report segments differ")
    features = []
    for row in frame.itertuples(index=False):
        if proximity:
            status = (
                "recent"
                if recent[row.segment_id] > 0
                else ("historical" if historical[row.segment_id] > 0 else "unavailable")
            )
            properties = {"coverage": status}
        else:
            properties = {name: scalar(getattr(row, name)) for name in DERIVED_FIELDS}
        features.append(SegmentFeature(geometry=mapping(row.geometry), properties=properties))
    return SegmentCollection(features=features)


def segment_layer(root, area, layer, version):
    if root is None or area == "vesu-expanded":
        return None
    segments = segment_path(root, area)
    proximity = None
    if layer == "imagery":
        if area != "vidyavihar" or not imagery_receipt(root, version):
            return None
        proximity = imagery_directory(root) / "segment_proximity.json"
    try:
        revision = segments.stat().st_mtime_ns, proximity.stat().st_mtime_ns if proximity else None
        return load_segment_layer(segments, proximity, revision)
    except (OSError, ValueError, AttributeError, TypeError, KeyError) as exc:
        LOG.info("Segment context unavailable (%s)", type(exc).__name__)
        return None
