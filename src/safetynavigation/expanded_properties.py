"""Assemble expanded address and property search candidates from existing local sources."""

import re
from collections.abc import Iterable

import geopandas as gpd

from safetynavigation.enrichment_sources import read_json
from safetynavigation.location_inventory import (
    NAMED_PROPERTY_CATEGORIES,
    OVERTURE_RESIDENTIAL,
    PROPERTY_SUFFIX,
    RESIDENTIAL,
    candidate,
    osm_candidates,
    overture_details,
    overture_residential,
    place_feature,
)
from safetynavigation.osm_features import UTM
from safetynavigation.place_matching import deduplicate, normalized_name


def reviewed_housing(frame, boundary, reviews):
    """Apply source-bound use decisions without supplying a new point or entrance."""
    by_ref = {review["source_record"]: review for review in reviews}
    if len(by_ref) != len(reviews):
        raise ValueError("Duplicate property use review source record")
    for row in frame.itertuples():
        ref = f"overture:{row.id}"
        if ref not in by_ref or row.sources is None or row.operating_status == "closed":
            continue
        review = by_ref[ref]
        name, aliases, address = overture_details(row)
        address_key = f" {normalized_name(address)} "
        expected = [normalized_name(term) for term in review["expected_address_terms"]]
        if (
            not name
            or normalized_name(name) != normalized_name(review["expected_name"])
            or not expected
            or not all(term and f" {term} " in address_key for term in expected)
            or not boundary.covers(row.geometry)
        ):
            continue
        entry = candidate(
            "overture",
            str(row.id),
            name,
            "residential",
            sorted(set(aliases + review["reviewed_aliases"])),
            address,
            row.geometry,
            list(row.sources),
        )
        entry["use_review_url"] = review["evidence_url"]
        yield entry


HOUSING = {"residential", "named_property"}
HOUSING_DETAIL = re.compile(
    r"\b(?:apartments?|housing society|housing colony|residential tower|row houses?)\b",
    re.IGNORECASE,
)
PHASE_OR_BLOCK = re.compile(
    r"[ ,/\-]+(?:phase|block|wing|tower|building)\s*[a-z0-9ivx.-]+$",
    re.IGNORECASE,
)


def recovered_housing(frame, boundary):
    """Only promote explicit housing classes or property names with a housing descriptor."""
    for row in frame.itertuples():
        name, aliases, address = overture_details(row)
        if not name or row.sources is None or getattr(row, "operating_status", None) == "closed":
            continue
        taxonomy = row.taxonomy if isinstance(row.taxonomy, dict) else {}
        kinds = {row.basic_category, taxonomy.get("primary")}
        explicit = kinds & (
            OVERTURE_RESIDENTIAL
            | {
                "housing_society",
                "housing_association",
                "apartment_building_complex",
            }
        )
        generic = kinds & NAMED_PROPERTY_CATEGORIES or not any(
            isinstance(value, str) for value in kinds
        )
        base = PHASE_OR_BLOCK.sub("", name).strip(" .,-")
        housing_name = HOUSING_DETAIL.search(base) or (
            base != name and PROPERTY_SUFFIX.search(base)
        )
        if (explicit or (generic and housing_name)) and boundary.covers(row.geometry):
            yield candidate(
                "overture",
                str(row.id),
                name,
                "residential" if explicit else "named_property",
                aliases,
                address,
                row.geometry,
                list(row.sources),
            )


def named_buildings(frame, boundary):
    for row in frame.itertuples():
        if row.sources is None or not isinstance(row.names, dict):
            continue
        name, aliases, address = overture_details(row)
        if not name or not row.geometry.intersects(boundary):
            continue
        # Keep the source footprint intact. Its representative point is a place marker.
        marker = row.geometry.representative_point()
        if not boundary.covers(marker):
            continue
        subtype = getattr(row, "subtype", None)
        building_class = row.building_class
        residential = subtype == "residential" or building_class in RESIDENTIAL
        yield candidate(
            "overture",
            f"building/{row.id}",
            name,
            "residential" if residential else "building",
            aliases,
            address,
            marker,
            list(row.sources),
        )


def property_features(elements, core, network, boundary, seen_refs) -> Iterable:
    candidates = list(osm_candidates(elements, boundary))
    review_path = core.parents[1] / "config/vesu_property_use_reviews.json"
    reviews = read_json(review_path)["reviews"] if review_path.is_file() else []
    release = read_json(core / "manifest.json")["configuration"]["overture_release"]
    places = core / "overture" / f"places-{release}.parquet"
    buildings = core / "processed/overture-building.parquet"
    if places.is_file():
        frame = gpd.read_parquet(
            places,
            columns=[
                "id",
                "geometry",
                "basic_category",
                "taxonomy",
                "names",
                "addresses",
                "sources",
                "operating_status",
            ],
        ).to_crs(UTM)
        reviewed = list(reviewed_housing(frame, boundary, reviews))
        reviewed_ids = {row["source_id"] for row in reviewed}
        mapped = reviewed + [
            row
            for row in overture_residential(frame, boundary)
            if row["source_id"] not in reviewed_ids
        ]
        seen = {row["source_id"] for row in mapped}
        candidates.extend(mapped)
        candidates.extend(
            row for row in recovered_housing(frame, boundary) if row["source_id"] not in seen
        )
    if buildings.is_file():
        frame = (
            gpd.read_parquet(
                buildings, columns=["id", "geometry", "names", "sources", "subtype", "class"]
            )
            .rename(columns={"class": "building_class"})
            .to_crs(UTM)
        )
        candidates.extend(named_buildings(frame, boundary))

    # Share matching across source classifications, while preferring explicit residential
    # tags for presentation. Similar suffixes alone are insufficient to merge entities.
    for row in candidates:
        row["use_category"] = row["category"]
        row["name"] = normalized_name(row["display"])
        if row["category"] in HOUSING:
            row["category"] = "named_property"
    groups, _ = deduplicate(candidates)
    for group in groups:
        if any(f"{row['source']}:{row['source_id']}" in seen_refs for row in group):
            continue
        category = (
            "residential"
            if any(row["use_category"] == "residential" for row in group)
            else group[0]["use_category"]
        )
        group[0]["category"] = category
        if result := place_feature(group, network, visible=category in HOUSING):
            references = {row["use_review_url"] for row in group if row.get("use_review_url")}
            if len(references) == 1:
                result.properties.use_review_url = next(iter(references))
            yield result
