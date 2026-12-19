"""Run a repeatable batch audit against the live expanded Vesu place-search API."""

import argparse
import csv
import json
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

import geopandas as gpd
import pandas as pd
from shapely.geometry import Point, shape

from safetynavigation.api.access import mapped_records
from safetynavigation.api.config import Settings
from safetynavigation.api.geography import PlaceMap
from safetynavigation.api.pilots import load_runtime
from safetynavigation.api.viewport import EXPANDED, fuzzy_tokens, prefix_tokens, search_key
from safetynavigation.enrichment_sources import read_json, sha256_file
from safetynavigation.foursquare_integration import EXPORT, read_export
from safetynavigation.location_inventory import osm_details, overture_details
from safetynavigation.osm_features import WGS84, element_geometry
from safetynavigation.osm_search_refresh import search_osm_records

MATCH_ORDER = {"exact": 0, "alias": 1, "partial": 2, "fuzzy": 3, "address only": 4, "other": 5}


@dataclass(frozen=True)
class Query:
    name: str
    reviewed_ids: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Candidate:
    name: str
    aliases: tuple[str, ...]
    address: str
    sources: tuple[str, ...]
    source_records: tuple[str, ...]
    position: tuple[float, float] | None
    category: str = ""
    entity_id: str = ""
    providers: tuple[str, ...] = ()

    @property
    def identities(self):
        return frozenset(filter(None, (self.entity_id, *self.source_records)))


def load_queries(path):
    if path.suffix.lower() == ".csv":
        with path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            if not reader.fieldnames or "name" not in reader.fieldnames:
                raise ValueError("CSV requires a name header")
            queries = [
                Query(
                    (row.get("name") or "").strip(),
                    frozenset(
                        key.strip()
                        for key in (row.get("reviewed_correct_ids") or "").split("|")
                        if key.strip()
                    ),
                )
                for row in reader
            ]
    else:
        queries = [
            Query(line.strip()) for line in path.read_text(encoding="utf-8-sig").splitlines()
        ]
    queries = [query for query in queries if query.name]
    if not queries or any(not 2 <= len(query.name) <= 100 for query in queries):
        raise ValueError("Provide at least one name. Each name must have 2 to 100 characters")
    return queries


class LocalOnly(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def api_search(base, name):
    parsed = urlsplit(base)
    if (
        parsed.scheme != "http"
        or parsed.hostname not in {"localhost", "127.0.0.1", "::1"}
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
        or parsed.path not in {"", "/"}
    ):
        raise ValueError("Use a loopback HTTP origin such as http://127.0.0.1:4194")
    url = f"{base.rstrip('/')}/api/v1/areas/{EXPANDED}/place-search"
    request = Request(
        url,
        data=json.dumps({"query": name}).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with build_opener(ProxyHandler({}), LocalOnly()).open(request, timeout=15) as response:
        places = PlaceMap.model_validate_json(response.read())
    if places.inventory == "unavailable":
        raise ValueError("The live API reported that the search inventory is unavailable")
    return [
        Candidate(
            place.properties.name or "",
            tuple(place.properties.aliases),
            place.properties.address or "",
            tuple(place.properties.sources),
            tuple(place.properties.source_records),
            tuple(place.geometry.coordinates),
            place.properties.category,
            place.properties.entity_id,
            tuple(place.properties.providers),
        )
        for place in places.features
    ]


def match_kind(key, name, aliases, address, housing=False):
    if not key:
        return "other", 0.0
    if key == name:
        return "exact", 1.0
    if key in aliases:
        return "alias", 1.0
    terms = key.split()
    names = (name, *aliases)
    if any(prefix_tokens(terms, title) for title in names):
        return "partial", 1.0
    # Supplemental hints for review. The live API supplies the ranks.
    score = max((fuzzy_tokens(terms, title, housing) for title in names), default=0.0)
    if score >= (0.8 if len(terms) > 1 else 0.9):
        return "fuzzy", score
    if address and prefix_tokens(terms, address):
        return "address only", 0.0
    return "other", 0.0


def normalised(candidate):
    return (
        search_key(candidate.name),
        tuple(search_key(alias) for alias in candidate.aliases),
        search_key(candidate.address),
        candidate.category in {"residential", "named_property"},
    )


def classify(kinds):
    strong = sum(kind in {"exact", "alias"} for kind in kinds)
    plausible = sum(kind in {"partial", "fuzzy"} for kind in kinds)
    if strong > 1 or (not strong and plausible > 1):
        return "ambiguous match"
    if strong:
        return "exact match"
    if plausible:
        return "probable match"
    if "address only" in kinds:
        return "ambiguous match"
    return "missing"


def reviewed_rank(query, returned):
    return next(
        (
            rank
            for rank, candidate in enumerate(returned, 1)
            if candidate.identities & query.reviewed_ids
        ),
        None,
    )


def raw_candidates(root):
    core = root / "data/vesu-expanded"
    osm = search_osm_records(root, mapped_records(root, EXPANDED))
    if not osm:
        raise ValueError("Local expanded OSM snapshot could not be read")
    for reference, record in osm.items():
        tags = record.get("tags", {})
        name, aliases, address = osm_details(tags)
        if not name:
            continue
        geometry = element_geometry(record)
        point = None if geometry.is_empty else geometry.representative_point()
        category = " | ".join(
            f"{key}={tags[key]}"
            for key in ("building", "landuse", "place", "amenity", "shop", "highway")
            if key in tags
        )
        yield Candidate(
            name,
            tuple(aliases),
            address or "",
            ("osm",),
            (reference,),
            (point.x, point.y) if point is not None else None,
            category,
        )
    manifest = read_json(core / "manifest.json")
    fsq = core / "supplemental/foursquare"
    if (fsq / EXPORT).is_file() and (fsq / "receipt.json").is_file():
        rows, _ = read_export(fsq, manifest["configuration"])
        for row in rows:
            if row["name"]:
                yield Candidate(
                    row["name"],
                    (),
                    row["address"] or "",
                    ("foursquare",),
                    (f"foursquare:{row['id']}",),
                    tuple(row["coords"]),
                    " | ".join(row["labels"]),
                    providers=("foursquare",),
                )
    release = manifest["configuration"]["overture_release"]
    for file, prefix in (("places", ""), ("building", "building/")):
        path = core / "overture" / f"{file}-{release}.parquet"
        columns = ["id", "names", "geometry", "sources"]
        if file == "places":
            columns += ["addresses", "basic_category"]
        frame = gpd.read_parquet(path, columns=columns).to_crs(WGS84)
        for row in frame.itertuples():
            name, aliases, address = overture_details(row)
            if not name:
                continue
            point = (
                None
                if row.geometry is None or row.geometry.is_empty
                else (row.geometry.representative_point())
            )
            yield Candidate(
                name,
                tuple(aliases),
                address or "",
                ("overture",),
                (f"overture:{prefix}{row.id}",),
                (point.x, point.y) if point is not None else None,
                kind if isinstance(kind := getattr(row, "basic_category", file), str) else "",
                providers=tuple(
                    sorted(
                        {
                            str(metadata.get("provider") or metadata.get("dataset"))
                            for metadata in (() if row.sources is None else row.sources)
                            if metadata.get("provider") or metadata.get("dataset")
                        }
                    )
                ),
            )


class LocalTrace:
    def __init__(self, root):
        core = root / "data/vesu-expanded"
        runtime = load_runtime(Settings(root=root, include_expanded=True))
        index = runtime.expanded_map
        if index is None:
            raise ValueError("The expanded local search index could not be replayed")
        self.boundary = shape(runtime.contexts[EXPANDED].boundary.model_dump())
        self.indexed = {ref for place in index.places for ref in place.properties.source_records}
        product = core / "processed"
        records = pd.read_parquet(
            product / "place-records.parquet", columns=["source", "source_id"]
        )
        properties = pd.read_parquet(
            product / "osm-named-properties-and-addresses.parquet", columns=["osm_key"]
        )
        buildings = pd.read_parquet(product / "overture-building.parquet", columns=["id"])
        self.processed = {
            *(f"{row.source}:{row.source_id}" for row in records.itertuples()),
            *(f"osm:{key}" for key in properties.osm_key),
            *(f"overture:building/{key}" for key in buildings.id),
        }
        self.raw = [(item, normalised(item)) for item in raw_candidates(root)]

    def hits(self, key, limit):
        matches = []
        for candidate, fields in self.raw:
            kind, score = match_kind(key, *fields)
            if kind in {"other", "address only"}:
                continue
            matches.append((kind, score, candidate))
        matches.sort(key=lambda row: (MATCH_ORDER[row[0]], -row[1], row[2].source_records))
        return len(matches), matches[:limit]

    def stage(self, candidate, returned_refs):
        ref = candidate.source_records[0]
        if ref in returned_refs:
            return "returned by live API"
        if ref in self.indexed:
            return "indexed locally; absent from live response"
        if candidate.position is None:
            return "raw; position unavailable"
        if not self.boundary.covers(Point(*candidate.position)):
            return "raw; outside supported area"
        if ref in self.processed:
            return "processed; absent from local search index"
        return "raw; absent from processed tables and local search index"


def audit(queries, search, trace, raw_limit):
    summaries, details = [], []
    responses = {}
    for case, query in enumerate(queries, 1):
        if query.name not in responses:
            responses[query.name] = search(query.name)
        returned = responses[query.name]
        key = search_key(query.name)
        kinds = [match_kind(key, *normalised(item))[0] for item in returned]
        label = classify(kinds)
        correct_rank = reviewed_rank(query, returned)
        raw_count, raw_rows = trace.hits(key, raw_limit)
        refs = {ref for item in returned for ref in item.source_records}
        raw_unindexed = any(
            item.position is not None
            and trace.boundary.covers(Point(*item.position))
            and not (item.identities & trace.indexed)
            and kind in {"exact", "alias", "partial"}
            for kind, _, item in raw_rows
        )
        summaries.append(
            {
                "case": case,
                "name": query.name,
                "classification": label,
                "reviewed_correct_ids": "|".join(sorted(query.reviewed_ids)),
                "correct_rank": correct_rank,
                "api_results": len(returned),
                "api_top_five": " | ".join(item.name for item in returned[:5]),
                "raw_name_candidates": raw_count,
                "raw_candidates_reported": len(raw_rows),
                "raw_unindexed_lead": raw_unindexed,
            }
        )
        rows = [
            ("api", rank, kind, item, "returned by live API")
            for rank, (kind, item) in enumerate(zip(kinds, returned, strict=True), 1)
        ]
        rows.extend(
            ("raw", None, kind, item, trace.stage(item, refs)) for kind, _, item in raw_rows
        )
        for surface, rank, kind, item, stage in rows:
            lon, lat = item.position or (None, None)
            details.append(
                {
                    "case": case,
                    "query": query.name,
                    "classification": label,
                    "surface": surface,
                    "api_rank": rank,
                    "match_kind": kind,
                    "name": item.name,
                    "aliases": " | ".join(item.aliases),
                    "sources": " | ".join(item.sources),
                    "providers": " | ".join(item.providers),
                    "address": item.address,
                    "longitude": lon,
                    "latitude": lat,
                    "category": item.category,
                    "entity_id": item.entity_id,
                    "source_records": " | ".join(item.source_records),
                    "stage": stage,
                    "reviewed_correct": bool(item.identities & query.reviewed_ids),
                }
            )
    return summaries, details


def csv_report(path, rows, fields):
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow(
                {
                    key: "'" + value
                    if isinstance(value := row[key], str)
                    and value.lstrip().startswith(("=", "+", "-", "@"))
                    else value
                    for key in fields
                }
            )


DETAIL_FIELDS = (
    "case",
    "query",
    "classification",
    "surface",
    "api_rank",
    "match_kind",
    "name",
    "aliases",
    "sources",
    "providers",
    "address",
    "longitude",
    "latitude",
    "category",
    "entity_id",
    "source_records",
    "stage",
    "reviewed_correct",
)


def report(out, summaries, details, metadata=None):
    out.mkdir(parents=True, exist_ok=True)
    csv_report(out / "queries.csv", summaries, tuple(summaries[0]))
    csv_report(out / "candidates.csv", details, DETAIL_FIELDS)
    csv_report(
        out / "review.csv",
        summaries,
        ("case", "name", "reviewed_correct_ids"),
    )
    counts = Counter(row["classification"] for row in summaries)
    reviewed = [row for row in summaries if row["reviewed_correct_ids"]]
    metrics = {
        "queries": len(summaries),
        "classification": dict(counts),
        "reviewed": len(reviewed),
        **{
            f"top_{k}_hits": sum(0 < (row["correct_rank"] or 0) <= k for row in reviewed)
            for k in (1, 5)
        },
    }
    for k in (1, 5):
        metrics[f"top_{k}_rate"] = metrics[f"top_{k}_hits"] / len(reviewed) if reviewed else None
    (out / "run.json").write_text(
        json.dumps({**(metadata or {}), **metrics}, indent=2) + "\n",
        encoding="utf-8",
    )
    lines = [
        "# Expanded Vesu batch location audit",
        "",
        f"Queries: {len(summaries)}. Reviewed target queries: {len(reviewed)}.",
        "",
        *(
            f"- {kind.title()}: {counts[kind]}"
            for kind in ("exact match", "probable match", "ambiguous match", "missing")
        ),
        "",
    ]
    for k in (1, 5):
        hits = sum(0 < (row["correct_rank"] or 0) <= k for row in reviewed)
        result = (
            f"{hits}/{len(reviewed)} ({hits / len(reviewed):.1%})"
            if reviewed
            else ("unmeasured (no reviewed targets)")
        )
        lines.append(f"- Reviewed top-{k}: {result}")
    lines += [
        "",
        "| Query | Screening result | API candidates | Raw name candidates |",
        "|---|---|---:|---:|",
    ]
    for row in summaries:
        title = row["name"].replace("|", "\\|")
        lines.append(
            f"| {title} | {row['classification']} | {row['api_results']} | "
            f"{row['raw_name_candidates']} |"
        )
    lines += [
        "",
        "Matching labels describe text similarity. Ambiguous and unreviewed results do not",
        "receive correctness credit. Raw name matches and their points are diagnostic leads.",
        "Local replay and the live API should use the same snapshot for stage comparisons.",
    ]
    (out / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines[:12]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="UTF-8 text names or CSV with a name column")
    parser.add_argument("--base-url", default="http://127.0.0.1:4194")
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--raw-limit", type=int, default=20)
    args = parser.parse_args()
    if args.raw_limit < 1:
        parser.error("--raw-limit must be positive")
    try:
        queries = load_queries(args.input)
        trace = LocalTrace(args.root)
        rows, details = audit(
            queries,
            lambda name: api_search(args.base_url, name),
            trace,
            args.raw_limit,
        )
    except (HTTPError, URLError, OSError, ValueError) as error:
        parser.exit(1, f"Batch audit failed: {error}\n")
    manifest = args.root / "data/vesu-expanded/manifest.json"
    report(
        args.out,
        rows,
        details,
        {
            "generated_utc": datetime.now(UTC).isoformat(),
            "area_id": EXPANDED,
            "api_origin": args.base_url,
            "input_sha256": sha256_file(args.input),
            "local_manifest_sha256": sha256_file(manifest),
            "local_overture_release": read_json(manifest)["configuration"]["overture_release"],
        },
    )


if __name__ == "__main__":
    main()
