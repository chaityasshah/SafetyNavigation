"""Bounded, indexed public map and place search for the expanded pilot."""

import json
import unicodedata
from collections import defaultdict
from difflib import SequenceMatcher
from functools import cached_property
from math import isfinite

import geopandas as gpd
import pandas as pd
from shapely import STRtree, line_merge, transform
from shapely.geometry import LineString, MultiLineString, Point, box, mapping

from safetynavigation.api.access import mapped_records
from safetynavigation.api.geography import (
    DERIVED_FIELDS,
    PUBLIC_LICENSES,
    PlaceMap,
    PlaceMapFeature,
    SegmentCollection,
    scalar,
    search_inventory,
)
from safetynavigation.api.schemas import MapView, PublicModel
from safetynavigation.expanded_properties import HOUSING, property_features
from safetynavigation.foursquare_integration import load_integration
from safetynavigation.location_inventory import place_feature, street_candidates
from safetynavigation.osm_features import PROJECT, WGS84, element_geometry
from safetynavigation.osm_search_refresh import search_osm_records
from safetynavigation.search_places import add_search_places, merge_shared_provider_places

EXPANDED = "vesu-expanded"
PRIMARY = {"primary", "secondary", "tertiary", "trunk"}
COLLECTOR = PRIMARY | {
    "unclassified",
    "residential",
    "living_street",
    "primary_link",
    "secondary_link",
    "tertiary_link",
    "trunk_link",
}
CAPS = (5200, 1400, 1200)


class ViewportView(PublicModel):
    map: MapView
    places: PlaceMap
    truncated: bool = False
    segment_context: SegmentCollection | None = None


def viewport_box(bbox):
    west, south, east, north = bbox
    if not all(isfinite(value) for value in bbox) or not (
        -180 <= west < east <= 180
        and -85.1 <= south < north <= 85.1
        and east - west <= 8
        and north - south <= 8
    ):
        raise ValueError("Use a local, ordered WGS84 viewport")
    return box(*bbox)


def normalize(value):
    folded = unicodedata.normalize("NFKD", value.casefold())
    return " ".join(
        "".join(
            char
            if char.isalnum()
            or ("\u0a80" <= char <= "\u0aff" and unicodedata.category(char).startswith("M"))
            else ""
            if unicodedata.combining(char)
            else " "
            for char in folded
        ).split()
    )


SEARCH_VARIANTS = {
    "apt": "apartment",
    "apts": "apartment",
    "apartments": "apartment",
    "flats": "flat",
    "residence": "residency",
    "soc": "society",
    "chs": "society",
    "towers": "tower",
}
GENERIC_HOUSING = {"apartment", "flat", "residency", "society", "tower", "heights", "enclave"}


def search_key(value):
    return " ".join(SEARCH_VARIANTS.get(word, word) for word in normalize(value).split())


def fuzzy_tokens(query, field, housing):
    words = field.split()
    similarity = []
    for term in query:
        scores = [
            1.0
            if term == word
            else 0.93
            if word.startswith(term)
            else SequenceMatcher(None, term, word).ratio()
            for word in words
            if term == word
            or word.startswith(term)
            or (
                len(term) >= 4
                and abs(len(term) - len(word)) <= 2
                and (term[0] == word[0] or term[:2] == word[:2][::-1])
            )
        ]
        if (
            housing
            and len(query) > 1
            and term in GENERIC_HOUSING
            and GENERIC_HOUSING.intersection(words)
        ):
            scores.append(0.81)
        best = max(scores, default=0.0)
        if best < 0.79:
            return 0.0
        similarity.append(best)
    return sum(similarity) / len(similarity)


def text(value):
    return value if isinstance(value, str) and value.strip() else None


def expanded_places(root, network, boundary):
    folder = root / "data/vesu-expanded/processed"
    entities = gpd.read_parquet(folder / "entities.parquet")
    entities = entities.loc[entities.in_reporting_area].to_crs(WGS84)
    records = pd.read_parquet(
        folder / "place-records.parquet", columns=["source", "source_id", "lineage"]
    )
    lineage = {
        f"{row.source}:{row.source_id}": json.loads(row.lineage) for row in records.itertuples()
    }
    places = []
    used = set()
    for row in entities.itertuples():
        refs = json.loads(row.record_ids)
        licenses = {source.get("license") for ref in refs for source in lineage.get(ref, [])}
        if not licenses or not licenses <= PUBLIC_LICENSES or not boundary.covers(row.geometry):
            continue
        used.update(refs)
        places.append(
            PlaceMapFeature(
                geometry=mapping(row.geometry),
                properties={
                    "entity_id": row.entity_id,
                    "name": text(row.name),
                    "category": row.category,
                    "sources": json.loads(row.sources),
                    "source_records": refs,
                    "providers": json.loads(row.upstream_providers),
                    "licenses": sorted(licenses),
                    "hours_state": row.hours_state,
                    "potential_assistance": row.category
                    in {"clinic", "hospital", "pharmacy", "police"},
                },
            )
        )
    elements = search_osm_records(root, mapped_records(root, EXPANDED)).values()
    places.extend(
        property_features(
            elements, folder.parent, network, transform(boundary, PROJECT, interleaved=False), used
        )
    )
    legacy = search_inventory(root, "vesu")
    if legacy:
        listed = {normalize(place.properties.name or "") for place in places}
        places.extend(
            place.model_copy(
                update={"properties": place.properties.model_copy(update={"map_visible": True})}
            )
            for place in legacy.features
            if (
                place.properties.category in HOUSING
                or normalize(place.properties.name or "") == "ankur hospital"
            )
            and normalize(place.properties.name or "") not in listed
            and boundary.covers(Point(place.geometry.coordinates))
            and place.properties.licenses
            and set(place.properties.licenses) <= PUBLIC_LICENSES
        )
    add_search_places(places, elements, folder.parent, network, boundary)
    metric_boundary = transform(boundary, PROJECT, interleaved=False)
    places.extend(
        place
        for row in street_candidates(network, metric_boundary)
        if (place := place_feature([row], network))
    )
    return load_integration(folder.parent, merge_shared_provider_places(places, lineage), boundary)


def display_geometry(shape):
    return mapping(transform(shape, lambda positions: positions.round(6)))


def search_rows(places):
    rows = []
    for place in places:
        props = place.properties
        names = tuple(search_key(value) for value in (props.name, *props.aliases) if value)
        address = search_key(props.address) if props.address else ""
        if names or address:
            rows.append((place, names, address))
    return rows


def prefix_tokens(tokens, value):
    words = value.split()
    return all(any(word.startswith(token) for word in words) for token in tokens)


class ExpandedViewport:
    def __init__(self, root, network, boundary):
        self.processed = root / "data/vesu-expanded/processed"
        self.places = expanded_places(root, network, boundary)
        self.by_id = {place.properties.entity_id: place for place in self.places}
        self.search_rows = search_rows(self.places)
        self.visible = [
            place
            for place in self.places
            if place.properties.map_visible
            or (
                place.properties.name and place.properties.category in {"building", "neighbourhood"}
            )
        ]
        elements = mapped_records(root, EXPANDED)
        self.water = {"water": [], "waterways": []}
        for row in elements.values():
            tags = row.get("tags", {})
            if tags.get("natural") != "water" and "waterway" not in tags:
                continue
            shape = element_geometry(row)
            kind = "water" if shape.geom_type in {"Polygon", "MultiPolygon"} else "waterways"
            if shape.is_empty or not shape.intersects(boundary):
                continue
            props = {
                key: tags[tag]
                for key, tag in (("name", "name"), ("name_en", "name:en"), ("name_gu", "name:gu"))
                if tag in tags
            }
            geometry = shape if kind == "water" else shape.simplify(0.00001)
            if kind == "water" or geometry.geom_type == "LineString":
                self.water[kind].append((geometry, props))
        for place in self.visible:
            if place.properties.category in {"building", "neighbourhood"}:
                place.properties.map_visible = True
        self.place_tree = STRtree([Point(place.geometry.coordinates) for place in self.visible])
        streets = {}
        by_way = defaultdict(list)
        for _, _, data in network.graph.edges(data=True):
            segment = data["segment_id"]
            if segment in streets:
                continue
            road = text(data.get("highway")) or ""
            name = text(data.get("name"))
            by_way[data["way_id"], road, name].append(len(streets))
            tags = elements.get(f"osm:way/{data['way_id']}", {}).get("tags", {})
            street = {"highway": road, **({"name": name} if name else {})}
            for key, tag in (("name_en", "name:en"), ("name_gu", "name:gu")):
                if tag in tags:
                    street[key] = tags[tag]
            streets[segment] = street
        self.street_props = list(streets.values())
        self.street_shapes = list(
            gpd.GeoSeries(
                [network.lines[key] for key in streets],
                crs=network.graph.graph["crs"],
            ).to_crs(WGS84)
        )
        self.overview_shapes = []
        self.overview_props = []
        for (_, road, _), indices in by_way.items():
            if road not in COLLECTOR:
                continue
            merged = line_merge(MultiLineString([self.street_shapes[i] for i in indices]))
            parts = list(merged.geoms) if merged.geom_type == "MultiLineString" else [merged]
            self.overview_shapes.extend(part.simplify(0.000025) for part in parts)
            self.overview_props.extend([self.street_props[indices[0]]] * len(parts))
        way_ids = {str(way) for way, _, _ in by_way}
        for element in elements.values():
            tags = element.get("tags", {})
            road = tags.get("highway")
            if (
                element["type"] != "way"
                or str(element["id"]) in way_ids
                or road not in COLLECTOR | {"motorway", "motorway_link"}
            ):
                continue
            coordinates = [(point["lon"], point["lat"]) for point in element.get("geometry", [])]
            if len(coordinates) < 2:
                continue
            line = LineString(coordinates)
            properties = {"highway": road}
            for key, tag in (("name", "name"), ("name_en", "name:en"), ("name_gu", "name:gu")):
                if tag in tags:
                    properties[key] = tags[tag]
            self.street_shapes.append(line)
            self.street_props.append(properties)
            self.overview_shapes.append(line.simplify(0.000025))
            self.overview_props.append(properties)
        self.street_tree = STRtree(self.street_shapes)
        self.overview_tree = STRtree(self.overview_shapes)
        named_roads = [
            (transform(geometry, PROJECT, interleaved=False), props.get("name_en", props["name"]))
            for geometry, props in zip(self.overview_shapes, self.overview_props, strict=True)
            if props.get("name")
        ]
        self.apply_location_hints(named_roads)

    def apply_location_hints(self, named_roads):
        streets = STRtree([shape for shape, _ in named_roads])
        for place in self.places:
            props = place.properties
            if not props.name or props.category in {"street", "neighbourhood", "address"}:
                continue
            point = Point(*PROJECT(*place.geometry.coordinates))
            nearest = streets.query_nearest(point, max_distance=150, all_matches=False)
            if len(nearest):
                props.location_hint = f"Near {named_roads[nearest[0]][1]}"

    @cached_property
    def building_index(self):
        file = self.processed / "environment-buildings.parquet"
        if not file.is_file():
            return [], STRtree([])
        frame = gpd.read_parquet(file).to_crs(WGS84)
        shapes = list(frame.geometry)
        return shapes, STRtree(shapes)

    @cached_property
    def segment_index(self):
        path = self.processed / "environment-segments.parquet"
        frame = gpd.read_parquet(path, columns=["geometry", *DERIVED_FIELDS]).to_crs(WGS84)
        rows = list(frame.itertuples(index=False))
        return rows, STRtree(list(frame.geometry))

    def segment_context(self, window, limit):
        rows, tree = self.segment_index
        indices = sorted(tree.query(window, predicate="intersects"))
        return SegmentCollection(
            features=[
                {
                    "geometry": display_geometry(rows[i].geometry),
                    "properties": {key: scalar(getattr(rows[i], key)) for key in DERIVED_FIELDS},
                }
                for i in indices[:limit]
            ]
        ), len(indices) > limit

    def search(self, query):
        normalized = search_key(query)
        if len(normalized) < 2:
            return PlaceMap(features=[], inventory="partial")
        tokens = normalized.split()
        matches = []
        for place, names, address in self.search_rows:
            if normalized in names:
                rank = 0
            elif any(value.startswith(normalized) for value in names):
                rank = 1
            elif any(prefix_tokens(tokens, value) for value in names):
                rank = 2
            elif address and (address.startswith(normalized) or prefix_tokens(tokens, address)):
                rank = 3
            else:
                continue
            matches.append((rank, (names or (address,))[0], place))
        if not matches and len(normalized) >= 4:
            for place, names, _ in self.search_rows:
                similarity = max(
                    (
                        fuzzy_tokens(tokens, value, place.properties.category in HOUSING)
                        for value in names
                    ),
                    default=0.0,
                )
                minimum = 0.9 if len(tokens) == 1 else 0.8
                if similarity >= minimum:
                    matches.append((5 - similarity, names[0], place))
        if any(rank == 0 for rank, _, _ in matches):
            matches = [match for match in matches if match[0] < 3]
        matches.sort(key=lambda entry: (entry[0], entry[1], entry[2].properties.entity_id))
        return PlaceMap(features=[entry[2] for entry in matches[:12]], inventory="partial")

    def view(self, window, zoom, show_buildings, show_context=False):
        overview = zoom < 15
        road_shapes = self.overview_shapes if overview else self.street_shapes
        road_props = self.overview_props if overview else self.street_props
        tree = self.overview_tree if overview else self.street_tree
        roads = tree.query(window, predicate="intersects")
        if zoom < 13:
            roads = [i for i in roads if road_props[i]["highway"] in PRIMARY]
        roads = sorted(roads, key=lambda i: (road_props[i]["highway"] not in PRIMARY, i))
        sites = sorted(self.place_tree.query(window, predicate="intersects")) if zoom >= 12 else []
        major_sites = {"hospital", "police", "college", "school", "landmark", "neighbourhood"}
        if zoom < 14:
            sites = [i for i in sites if self.visible[i].properties.category in major_sites]
        else:
            sites.sort(
                key=lambda i: (
                    self.visible[i].properties.category not in major_sites,
                    self.visible[i].properties.category not in HOUSING,
                    i,
                )
            )
        place_cap = CAPS[2] if zoom >= 15 else 500
        building_shapes, buildings = [], []
        if show_buildings and zoom >= 15:
            building_shapes, tree = self.building_index
            buildings = sorted(
                tree.query(window, predicate="intersects"),
                key=lambda i: (-building_shapes[i].area, i),
            )
        context, context_truncated = (
            self.segment_context(window, 2500) if show_context and zoom >= 14 else (None, False)
        )
        return ViewportView(
            segment_context=context,
            map=MapView(
                **{
                    layer: {
                        "features": [
                            {"geometry": display_geometry(geometry), "properties": props}
                            for geometry, props in features
                            if geometry.intersects(window)
                        ]
                    }
                    for layer, features in self.water.items()
                },
                streets={
                    "features": [
                        {
                            "geometry": display_geometry(road_shapes[i]),
                            "properties": road_props[i],
                        }
                        for i in roads[: CAPS[0]]
                    ]
                },
                buildings={
                    "features": [
                        {
                            "geometry": display_geometry(building_shapes[i].simplify(0.000004)),
                            "properties": {},
                        }
                        for i in buildings[: CAPS[1]]
                    ]
                }
                if building_shapes
                else None,
            ),
            places=PlaceMap(
                features=[self.visible[i] for i in sites[:place_cap]], inventory="partial"
            ),
            truncated=context_truncated
            or any(
                count > cap
                for count, cap in zip(
                    (len(roads), len(buildings), len(sites)), (*CAPS[:2], place_cap), strict=True
                )
            ),
        )
