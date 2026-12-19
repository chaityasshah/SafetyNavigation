"""Acquire individual CC0 AllThePlaces archive members without downloading the world archive."""

import argparse
import hashlib
import io
import json
from pathlib import Path
from urllib.request import Request, urlopen
from zipfile import ZipFile

from shapely.geometry import Point

from safetynavigation.enrichment_sources import read_json, write_json
from safetynavigation.expansion import extent
from safetynavigation.osm_features import PROJECT

RELEASE = "2026-11-21-13-32-33"
ARCHIVE = f"https://alltheplaces-data.openaddresses.io/runs/{RELEASE}/output.zip"
ARCHIVE_BYTES = 2869045773
MEMBER_MAX_BYTES = 25_000_000


class RangeReader(io.RawIOBase):
    def __init__(self, url, length):
        self.url = url
        self.length = length
        self.offset = 0
        self.bytes_read = 0

    def readable(self):
        return True

    def seekable(self):
        return True

    def tell(self):
        return self.offset

    def seek(self, offset, whence=io.SEEK_SET):
        bases = {io.SEEK_SET: 0, io.SEEK_CUR: self.offset, io.SEEK_END: self.length}
        value = bases[whence] + offset
        if value < 0:
            raise ValueError("Cannot seek before archive")
        self.offset = value
        return value

    def read(self, size=-1):
        remaining = max(0, self.length - self.offset)
        size = remaining if size < 0 else min(size, remaining)
        if not size:
            return b""
        if size > MEMBER_MAX_BYTES:
            raise ValueError("Refusing oversized archive read")
        start, end = self.offset, self.offset + size - 1
        content = self.checked_range(start, end)
        self.offset += size
        return content

    def checked_range(self, start, end):
        for first, last in (
            (start, end),
            (max(0, start - 1), end),
            (start, min(end + 1, self.length - 1)),
        ):
            request = Request(
                self.url,
                headers={
                    "Range": f"bytes={first}-{last}",
                    "Accept-Encoding": "identity",
                    "User-Agent": "SafetyNavigation/1.0",
                },
            )
            with urlopen(request, timeout=20) as response:
                expected = f"bytes {first}-{last}/{self.length}"
                if response.status != 206 or response.headers.get("Content-Range") != expected:
                    continue
                size = last - first + 1
                data = response.read(size + 1)
            if len(data) == size:
                self.bytes_read += size
                return data[start - first : end - first + 1]
        if end - start >= 64_000:
            return b"".join(
                self.checked_range(offset, min(end, offset + 63_999))
                for offset in range(start, end + 1, 64_000)
            )
        raise ValueError(f"Archive did not honour the requested range {start}-{end}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=Path("config/vesu_expanded.json"))
    parser.add_argument("--out", type=Path)
    parser.add_argument("--list", action="store_true")
    parser.add_argument("members", nargs="*")
    args = parser.parse_args()
    if not args.list and (not args.out or not args.members):
        parser.error("Specify an output path and at least one exact member")
    boundary, _, _ = extent(read_json(args.config))
    with RangeReader(ARCHIVE, ARCHIVE_BYTES) as ranges, ZipFile(ranges) as archive:
        if args.list:
            for item in archive.infolist():
                if any(
                    term in item.filename.lower()
                    for term in (
                        "starbucks",
                        "india",
                        "reliance",
                        "lenskart",
                        "croma",
                        "dmart",
                        "dominos_in",
                        "mcdonalds_in",
                        "apollo_pharmacy",
                        "vijay_sales",
                    )
                ):
                    print(item.filename, item.file_size)
            return
        rows, members = [], {}
        for request in args.members:
            if "/" in request or not request.endswith(".geojson"):
                parser.error("Pass exact file names without paths")
            member = archive.getinfo("output/" + request)
            if member.file_size > MEMBER_MAX_BYTES:
                parser.error(f"Member exceeds the byte limit: {request}")
            raw = archive.read(member)
            members[request] = {"sha256": hashlib.sha256(raw).hexdigest(), "scoped": 0}
            if not raw:
                continue
            for record in json.loads(raw)["features"]:
                geometry = record.get("geometry") or {}
                coords = geometry.get("coordinates", [])
                if geometry.get("type") != "Point" or len(coords) != 2:
                    continue
                if not boundary.covers(Point(*PROJECT(*coords))):
                    continue
                props = record["properties"]
                if not props.get("ref"):
                    continue
                public = {
                    key: props[key]
                    for key in (
                        "ref",
                        "name",
                        "brand",
                        "shop",
                        "amenity",
                        "cuisine",
                        "opening_hours",
                        "addr:full",
                        "addr:street",
                        "addr:housenumber",
                        "addr:city",
                        "addr:postcode",
                    )
                    if key in props
                }
                public["member"] = request
                rows.append({"geometry": geometry, "properties": public})
                members[request]["scoped"] += 1
    args.out.parent.mkdir(parents=True, exist_ok=True)
    write_json(
        args.out,
        {
            "archive": ARCHIVE,
            "release": RELEASE,
            "license": "CC0-1.0",
            "members": members,
            "transferred_bytes": ranges.bytes_read,
            "features": rows,
        },
    )
    print(json.dumps({"members": members, "scoped": len(rows), "bytes": ranges.bytes_read}))


if __name__ == "__main__":
    main()
