"""Acquire and validate one cached Overpass response for offline replay."""

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

ENDPOINTS = (
    "https://ovp.dresel.systems/api-as/interpreter",
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
)


class SnapshotError(ValueError):
    """A snapshot is unavailable, invalid or incomplete."""


def digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def validate_response(raw):
    try:
        payload = json.loads(raw)
        if payload.get("remark"):
            raise SnapshotError(f"Overpass reported {payload['remark']}")
        *elements, count = payload["elements"]
        totals = count["tags"]
        expected = {kind: int(totals[f"{kind}s"]) for kind in ("node", "way", "relation")}
        unique = {(element["type"], element["id"]) for element in elements}
        actual = {kind: sum(key[0] == kind for key in unique) for kind in expected}
        if (
            count["type"] != "count"
            or expected != actual
            or int(totals["total"]) != len(elements)
            or len(unique) != len(elements)
        ):
            raise SnapshotError("Overpass element count mismatch")
        highway_nodes = {
            node_id
            for element in elements
            if element["type"] == "way" and element.get("tags", {}).get("highway")
            for node_id in element["nodes"]
        }
        if any(("node", node_id) not in unique for node_id in highway_nodes):
            raise SnapshotError("Overpass road geometry references missing nodes")
        return elements, payload["osm3s"]["timestamp_osm_base"]
    except SnapshotError:
        raise
    except (AttributeError, KeyError, TypeError, ValueError) as error:
        raise SnapshotError("Invalid Overpass response or missing terminal count") from error


def load_snapshot(query, path, *, offline=False):
    if path.exists():
        record = json.loads(path.read_text(encoding="utf-8"))
        if record["query"] != query or record["response_sha256"] != digest(record["response"]):
            raise SnapshotError("Cached response or query mismatch. Use a fresh data directory.")
        elements, timestamp = validate_response(record["response"])
        return elements, {**record["metadata"], "osm_base_utc": timestamp}
    if offline:
        raise SnapshotError(f"No cached snapshot at {path}")

    problems = []
    for endpoint in ENDPOINTS:
        try:
            url = f"{endpoint}?{urlencode({'data': query})}"
            request = Request(
                url,
                headers={
                    "User-Agent": "SafetyNavigation-Vesu-Audit/0.1",
                    "Accept": "application/json",
                },
            )
            with urlopen(request, timeout=55) as response:
                raw = response.read().decode("utf-8")
            elements, timestamp = validate_response(raw)
        except HTTPError as error:
            problems.append(f"{endpoint}: HTTP {error.code}")
            if error.code not in {500, 502, 503, 504}:
                break
            continue
        except (URLError, TimeoutError, SnapshotError) as error:
            problems.append(f"{endpoint}: {error}")
            continue

        metadata = {
            "endpoint": endpoint,
            "retrieved_utc": datetime.now(UTC).isoformat(),
            "osm_base_utc": timestamp,
            "query_sha256": digest(query),
            "response_sha256": digest(raw),
        }
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".part")
        temporary.write_text(
            json.dumps(
                {
                    "query": query,
                    "metadata": metadata,
                    "response_sha256": digest(raw),
                    "response": raw,
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        temporary.replace(path)
        return elements, metadata
    raise SnapshotError("\n".join(problems))


def main():
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=Path("data/vesu"))
    args = parser.parse_args()
    query = Path("config/vesu.overpassql").read_text(encoding="utf-8")
    elements, metadata = load_snapshot(query, args.data_dir / "raw" / "snapshot.json")
    print(json.dumps({**metadata, "elements": len(elements)}, indent=2))


if __name__ == "__main__":
    main()
