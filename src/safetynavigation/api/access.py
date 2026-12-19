"""Resolve endpoint choices from identified source records and explicit local reviews."""

import logging
from datetime import date
from functools import cached_property, lru_cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import ConfigDict, Field
from shapely import STRtree
from shapely.geometry import LineString, Point, mapping

from safetynavigation.api.geography import PlaceMapFeature, json_file
from safetynavigation.api.schemas import Boundary, Position, PublicModel
from safetynavigation.osm_features import FOOT_ALLOWED, blocks_node, element_geometry, walkable
from safetynavigation.osm_snapshot import digest, validate_response
from safetynavigation.routing import RouteError

LOG = logging.getLogger(__name__)
REVIEW_SNAP_LIMIT_M = 15
WARN_SNAP_M = 20


class PlaceReview(PublicModel):
    model_config = ConfigDict(extra="forbid")
    place_id: Annotated[str, Field(min_length=1, max_length=180)]
    source_records: Annotated[list[str], Field(min_length=1, max_length=30)]
    original_position: Position
    reviewed_on: date
    reason: Annotated[str, Field(min_length=8, max_length=500)]
    provenance: Annotated[str, Field(min_length=8, max_length=500)]


class EntranceReview(PlaceReview):
    entrance_position: Position
    verification_status: Literal["locally_reviewed"]


class RoadApproachReview(PlaceReview):
    way_id: Annotated[int, Field(gt=0)]
    verification_status: Literal["road_locally_reported"]


class EntranceOption(PublicModel):
    label: str
    position: Position
    source: Literal["mapped_entrance", "mapped_access_path", "locally_reviewed", "reported_road"]
    reference: str
    reviewed_on: date | None = None


class PlaceAccess(PublicModel):
    source_records: list[str]
    footprint: Boundary | None = None
    approximate_snap_m: float | None
    snap_warning_m: int = WARN_SNAP_M
    options: list[EntranceOption]
    preferred: EntranceOption | None = None
    fallback_issue: (
        Literal["mapped_barrier", "building_intersection", "multiple_options", "no_unique_snap"]
        | None
    ) = None


def review_path(root: Path, area_id: str):
    return root / "data/location-search" / area_id / "entrance-reviews.json"


@lru_cache(maxsize=8)
def cached_reviews(path, _revision):
    records = json_file(path)
    if records["schema_version"] != 1:
        raise ValueError("Unsupported entrance review schema")
    reviews = []
    for entry in records["reviews"]:
        try:
            model = (
                RoadApproachReview
                if entry.get("verification_status") == "road_locally_reported"
                else EntranceReview
            )
            reviews.append(model.model_validate(entry))
        except AttributeError, TypeError, ValueError:
            LOG.warning("Ignored an invalid entrance review")
    return tuple(reviews)


def read_reviews(root, area_id):
    if root is None:
        return ()
    path = review_path(root, area_id)
    try:
        return cached_reviews(path, path.stat().st_mtime_ns)
    except OSError, KeyError, TypeError, ValueError:
        return ()


@lru_cache(maxsize=12)
def snapshot_rows(path, _revision):
    data = json_file(path)
    raw = data["response"]
    if data["response_sha256"] != digest(raw):
        raise ValueError("OSM snapshot checksum mismatch")
    return validate_response(raw)[0]


def blocks_entrance(tags):
    if tags.get("locked") == "yes" or blocks_node(tags):
        return True
    return (
        tags.get("barrier") in {"gate", "lift_gate", "swing_gate"}
        and tags.get("foot") not in FOOT_ALLOWED
        and tags.get("access") not in {"yes", "permissive", "designated"}
    )


def mapped_records(root, area_id):
    if root is None:
        return {}
    if area_id == "vesu-expanded":
        path = root / "data/vesu-expanded/osm-elements.json"
        try:
            return expanded_records(path, path.stat().st_mtime_ns)
        except OSError, ValueError, KeyError, TypeError:
            return {}
    original_snapshots = {
        "vesu": "data/vesu/raw/snapshot.json",
        "vidyavihar": "data/remote_sensing/mumbai_osm_snapshot.json",
    }
    sources = [root / "data/location-search" / area_id / "osm-addresses.json"]
    if area_id in original_snapshots:
        sources.insert(0, root / original_snapshots[area_id])
    revisions = []
    for path in sources:
        try:
            revisions.append((path, path.stat().st_mtime_ns))
        except OSError:
            continue
    return merged_records(tuple(revisions))


@lru_cache(maxsize=2)
def expanded_records(path, _revision):
    rows = json_file(path)["elements"]
    return AccessRecords({f"osm:{row['type']}/{row['id']}": row for row in rows})


@lru_cache(maxsize=8)
def merged_records(revisions):
    mapped = {}
    for path, revision in revisions:
        try:
            rows = snapshot_rows(path, revision)
        except OSError, KeyError, TypeError, ValueError:
            continue
        for entry in rows:
            key = f"osm:{entry['type']}/{entry['id']}"
            # The address extract selects features independently. Preserve node tags in either
            # snapshot and prefer the earlier graph geometry for the same frozen footprint.
            previous = mapped.get(key)
            tags = entry.get("tags", {})
            if not previous or (not previous.get("tags") and tags):
                mapped[key] = entry
            elif entry["type"] == "node" and blocks_entrance(tags):
                # Keep the frozen geometry while retaining restrictive evidence from either input.
                mapped[key] = {**previous, "tags": {**previous.get("tags", {}), **tags}}
    return AccessRecords(mapped)


class AccessRecords(dict):
    """Raw identities plus a reusable index of explicitly mapped linear barriers."""

    def __init__(self, rows):
        super().__init__(rows)
        barriers = [
            element_geometry(row)
            for row in rows.values()
            if row["type"] == "way"
            and row.get("tags", {}).get("barrier") in {"wall", "fence", "retaining_wall", "hedge"}
        ]
        self.barriers = STRtree(
            [
                line.boundary if line.geom_type == "Polygon" else line
                for line in barriers
                if not line.is_empty
            ]
        )

    @cached_property
    def building_index(self):
        shapes = [
            element_geometry(row)
            for row in self.values()
            if row.get("tags", {}).get("building") not in {None, "no"}
        ]
        return STRtree(
            [
                shape
                for shape in shapes
                if shape.geom_type in {"Polygon", "MultiPolygon"} and not shape.is_empty
            ]
        )


def fallback_issue(network, origin, records):
    try:
        snap = network.snap(origin)
    except RouteError:
        return "no_unique_snap"
    if snap.distance_m < 0.1:
        return None
    link = LineString([origin, network.unproject(*snap.point.coords[0])])
    if records.barriers.query(link, predicate="intersects").size:
        return "mapped_barrier"
    if records.building_index.query(link, predicate="intersects").size:
        return "building_intersection"
    return None


def records_for(place: PlaceMapFeature):
    props = place.properties
    if props.source_records:
        return sorted(set(props.source_records))
    if props.entity_id.startswith(("osm:", "overture:")):
        return [props.entity_id]
    return []


def footprint_record(source_records, mapped):
    """Select a footprint by matched identity, never by containing an arbitrary POI."""
    outlines = []
    for ref in source_records:
        row = mapped.get(ref, {})
        tags = row.get("tags", {})
        if row.get("type") not in {"way", "relation"}:
            continue
        if not (tags.get("building") not in {None, "no"} or tags.get("landuse") == "residential"):
            continue
        geometry = element_geometry(row)
        if geometry.geom_type in {"Polygon", "MultiPolygon"} and not geometry.is_empty:
            outlines.append((row, geometry))
    return outlines[0] if len(outlines) == 1 else (None, None)


def outline_nodes(footprint, mapped):
    if footprint["type"] == "way":
        return set(footprint.get("nodes", ()))
    return {
        node
        for member in footprint.get("members", ())
        if member.get("type") == "way" and member.get("role") in {"outer", ""}
        for node in mapped.get(f"osm:way/{member['ref']}", {}).get("nodes", ())
    }


def access_path(node, point, footprint, area, records):
    """Use a shared boundary node and a mapped path that continues on the walking graph."""
    graph = area.engine.network.graph
    barriers = (
        records.barriers if isinstance(records, AccessRecords) else AccessRecords(records).barriers
    )
    incident = (*graph.out_edges(node, data=True), *graph.in_edges(node, data=True))
    for start, end, edge in incident:
        way = records.get(f"osm:way/{edge.get('way_id')}", {})
        tags = way.get("tags", {})
        highway = tags.get("highway")
        if highway not in {"footway", "path", "pedestrian", "steps", "service"}:
            continue
        if not walkable(tags) or (
            highway == "service"
            and tags.get("foot") not in FOOT_ALLOWED
            and tags.get("service") != "driveway"
        ):
            continue
        other = end if start == node else start
        other_ref = records.get(f"osm:node/{other}", {})
        if "lon" not in other_ref or other < 0 or blocks_entrance(other_ref.get("tags", {})):
            continue
        outside = Point(other_ref["lon"], other_ref["lat"])
        if footprint.covers(outside) or graph.degree(other) <= graph.number_of_edges(
            node, other
        ) + graph.number_of_edges(other, node):
            continue
        link = LineString([point, outside])
        trimmed = LineString([link.interpolate(0.000001, normalized=True), outside])
        if not list(barriers.query(trimmed, predicate="intersects")):
            return f"osm:way/{way['id']}"
    return None


def mapped_options(footprint, geometry, mapped, area):
    if footprint is None or blocks_entrance(footprint.get("tags", {})):
        return []
    graph = area.engine.network.graph
    result = []
    for id_ in sorted(outline_nodes(footprint, mapped)):
        if id_ not in graph or not graph.degree(id_):
            continue
        reference = f"osm:node/{id_}"
        row = mapped.get(reference, {})
        tags = row.get("tags", {})
        if "lon" not in row or blocks_entrance(tags):
            continue
        position = (row["lon"], row["lat"])
        point = Point(position)
        if not area.boundary.covers(point) or geometry.boundary.distance(point) > 1e-7:
            continue
        kind = tags.get("entrance")
        if kind in {"main", "yes"}:
            result.append(
                EntranceOption(
                    label="Mapped main entrance" if kind == "main" else "Mapped entrance",
                    position=position,
                    source="mapped_entrance",
                    reference=reference,
                )
            )
        elif kind is None:
            path_reference = access_path(id_, point, geometry, area, mapped)
            if path_reference:
                result.append(
                    EntranceOption(
                        label="Inferred access via mapped path",
                        position=position,
                        source="mapped_access_path",
                        reference=path_reference,
                    )
                )
    return result


def reported_road_approach(review, area, mapped):
    network = area.engine.network
    road = mapped.get(f"osm:way/{review.way_id}")
    if not road or not walkable(road.get("tags", {})):
        return None
    point = Point(network.project(*review.original_position))
    candidates = [
        network.lines[segment]
        for index in network.index.query(point, predicate="dwithin", distance=100)
        if (segment := network.segment_ids[index]).startswith(f"{review.way_id}:")
    ]
    if not candidates:
        return None
    line = min(candidates, key=lambda geometry: (geometry.distance(point), geometry.bounds))
    position = network.unproject(*line.interpolate(line.project(point)).coords[0])
    if not area.boundary.covers(Point(position)):
        return None
    try:
        snap = network.snap(position, max_distance_m=1)
    except RouteError:
        return None
    if not snap.segment_id.startswith(f"{review.way_id}:"):
        return None
    return EntranceOption(
        label="Approximate approach on locally reported access road",
        position=position,
        source="reported_road",
        reference=f"osm:way/{review.way_id}",
        reviewed_on=review.reviewed_on,
    )


def review_options(reviews, place, source_records, area, mapped):
    options = []
    anchor = place.geometry.coordinates
    for review in reviews:
        if (
            review.place_id != place.properties.entity_id
            or not source_records
            or set(review.source_records) != set(source_records)
            or review.original_position != anchor
        ):
            continue
        if isinstance(review, RoadApproachReview):
            approach = reported_road_approach(review, area, mapped)
            if approach:
                options.append(approach)
            continue
        point = Point(review.entrance_position)
        network = area.engine.network
        if not area.boundary.covers(point):
            continue
        x, y = network.project(*point.coords[0])
        original_x, original_y = network.project(*anchor)
        if (x - original_x) ** 2 + (y - original_y) ** 2 > 250**2:
            continue
        blocked = [
            Point(row["lon"], row["lat"])
            for row in mapped.values()
            if row["type"] == "node" and blocks_entrance(row.get("tags", {}))
        ]
        if any(
            Point(x, y).distance(Point(*network.project(*gate.coords[0]))) <= 3 for gate in blocked
        ):
            continue
        try:
            network.snap(review.entrance_position, max_distance_m=REVIEW_SNAP_LIMIT_M)
        except RouteError:
            continue
        options.append(
            EntranceOption(
                label="Locally reviewed entrance",
                position=review.entrance_position,
                source="locally_reviewed",
                reference="local entrance review",
                reviewed_on=review.reviewed_on,
            )
        )
    return options


def build_access(place, area, mapped, reviews=()):
    refs = records_for(place)
    row, geometry = footprint_record(refs, mapped)
    mapped_choices = (
        mapped_options(row, geometry, mapped, area)
        if geometry is not None and geometry.covers(Point(place.geometry.coordinates))
        else []
    )
    reviewed = review_options(reviews, place, refs, area, mapped) if reviews else []
    by_position = {entry.position: entry for entry in [*mapped_choices, *reviewed]}
    options = list(by_position.values())
    priority = ("locally_reviewed", "mapped_entrance", "mapped_access_path", "reported_road")
    preferred_pool = []
    for source in priority:
        preferred_pool = [entry for entry in options if entry.source == source]
        if preferred_pool:
            break
    try:
        snap = area.engine.network.snap(place.geometry.coordinates)
        distance = round(snap.distance_m, 2)
    except RouteError:
        distance = None
    return PlaceAccess(
        source_records=refs,
        footprint=mapping(geometry) if geometry is not None else None,
        approximate_snap_m=distance,
        options=options,
        preferred=preferred_pool[0] if len(preferred_pool) == 1 else None,
    )
