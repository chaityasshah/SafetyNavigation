"""Optional online source adapters with scoped caches and explicit availability."""

import hashlib
import json
import subprocess
import sys
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path
from time import sleep
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import geopandas as gpd

KARTAVIEW = "https://api.kartaview.org/2.0/photo/"
OVERTURE_CATALOG = "https://stac.overturemaps.org/catalog.json"
PAGE_LIMIT = 30


class SourceUnavailable(ValueError):
    """A provider did not yield a complete, validated input."""


def utc_now():
    return datetime.now(UTC).isoformat()


def sha256_file(path):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def write_json(path, value):
    temporary = path.with_suffix(path.suffix + ".part")
    temporary.write_text(json.dumps(value, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    temporary.replace(path)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def fetch_json(url):
    request = Request(
        url,
        headers={
            "User-Agent": "SafetyNavigation-Enrichment/0.1",
            "Accept": "application/json",
        },
    )
    for attempt in range(2):
        try:
            with urlopen(request, timeout=15) as response:
                return json.load(response)
        except HTTPError as error:
            if error.code not in {502, 503, 504} or attempt:
                raise SourceUnavailable(f"HTTP {error.code}") from error
        except (TimeoutError, URLError) as error:
            if attempt:
                raise SourceUnavailable(str(error)) from error
        except (ValueError, UnicodeError) as error:
            raise SourceUnavailable("Provider returned invalid JSON") from error
        sleep(2)


def overture_extract(cache, bbox, release, *, offline, feature_type="place"):
    label = {
        "place": "places",
        "infrastructure": "infrastructure",
        "building": "building",
        "address": "address",
    }[feature_type]
    path = cache / f"{label}-{release}.parquet"
    sidecar = path.with_suffix(".json")
    if path.exists() and sidecar.exists():
        metadata = read_json(sidecar)
        if (
            metadata["bbox"] != list(bbox)
            or metadata["release"] != release
            or metadata["sha256"] != sha256_file(path)
        ):
            raise SourceUnavailable("Overture cache extent, release or checksum mismatch")
        return gpd.read_parquet(path), metadata
    if offline:
        raise SourceUnavailable("No complete cached Overture extract")

    helper = Path(sys.executable).with_name(
        "overturemaps.exe" if sys.platform == "win32" else "overturemaps"
    )
    if not helper.is_file():
        raise SourceUnavailable("Install the optional online dependencies (--extra online)")
    cache.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".part.parquet")
    cmd = [
        str(helper),
        "download",
        "--release",
        release,
        "--type",
        feature_type,
        "-f",
        "geoparquet",
        "--bbox=" + ",".join(map(str, bbox)),
        "--output",
        str(temp),
        "--connect_timeout",
        "12",
        "--request_timeout",
        "25",
    ]
    try:
        subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=150)
    except subprocess.TimeoutExpired as error:
        raise SourceUnavailable("Official Overture client timed out") from error
    except subprocess.CalledProcessError as error:
        detail = error.stderr.strip().splitlines()
        raise SourceUnavailable(
            "Overture query failed: " + (detail[-1][:420] if detail else f"exit {error.returncode}")
        ) from error
    if temp.exists():
        frame = gpd.read_parquet(temp)
    else:
        # The CLI can return success with no output when an extent has no features.
        raise SourceUnavailable("Official Overture client produced no verifiable result file")
    if not {"id", "geometry"}.issubset(frame.columns):
        raise SourceUnavailable("Places extract is missing required columns")
    metadata = {
        "bbox": list(bbox),
        "release": release,
        "retrieved_utc": utc_now(),
        "client_version": version("overturemaps"),
        "catalog": OVERTURE_CATALOG,
        "sha256": sha256_file(temp),
        "bbox_rows": len(frame),
    }
    temp.replace(path)
    write_json(sidecar, metadata)
    return frame, metadata


def kartaview_frames(cache, bbox, *, offline, fetch=fetch_json):
    path = cache / "kartaview.json"
    if path.exists():
        snapshot = read_json(path)
        if snapshot["bbox"] != list(bbox) or not snapshot["complete"]:
            raise SourceUnavailable("KartaView cache extent mismatch or incomplete cache")
        return snapshot
    if offline:
        raise SourceUnavailable("No complete cached KartaView inventory")
    west, south, east, north = bbox
    frames = {}
    for page in range(1, PAGE_LIMIT + 1):
        query = urlencode(
            {
                "nwLat": north,
                "nwLng": west,
                "seLat": south,
                "seLng": east,
                "itemsPerPage": 150,
                "page": page,
                "orderBy": "id",
                "orderDirection": "asc",
            }
        )
        response = fetch(KARTAVIEW + "?" + query)
        result = response.get("result", {})
        rows = result.get("data")
        more = result.get("hasMoreData")
        if (
            response.get("status", {}).get("apiCode") != 600
            or not isinstance(rows, list)
            or not isinstance(more, bool)
        ):
            raise SourceUnavailable("Unexpected KartaView API result")
        for row in rows:
            try:
                frame = {
                    "id": str(row["id"]),
                    "longitude": float(row["lng"]),
                    "latitude": float(row["lat"]),
                    "captured_at": row.get("shotDate"),
                    "sequence_id": row.get("sequenceId"),
                    "heading": row.get("heading"),
                }
            except (TypeError, ValueError, KeyError) as error:
                raise SourceUnavailable("Incomplete frame metadata") from error
            if not (west <= frame["longitude"] <= east and south <= frame["latitude"] <= north):
                raise SourceUnavailable("KartaView returned a frame outside the requested box")
            if frame["id"] in frames:
                raise SourceUnavailable(
                    "KartaView pages overlap; completeness could not be verified"
                )
            frames[frame["id"]] = frame
        if not more:
            snapshot = {
                "bbox": list(bbox),
                "endpoint": KARTAVIEW,
                "retrieved_utc": utc_now(),
                "complete": True,
                "pages": page,
                "frames": list(frames.values()),
            }
            cache.mkdir(parents=True, exist_ok=True)
            write_json(path, snapshot)
            return snapshot
        if not rows:
            raise SourceUnavailable("KartaView reported further pages without yielding frames")
        sleep(1)
    raise SourceUnavailable(f"KartaView exceeded the {PAGE_LIMIT}-page pilot budget")
