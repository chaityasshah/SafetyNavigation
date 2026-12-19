"""Convert audited raster exports into local MapLibre image overlays."""

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
import rasterio
from rasterio.io import MemoryFile
from rasterio.transform import from_bounds
from rasterio.warp import Resampling, reproject, transform_bounds

CLASS_LEGEND = tuple(
    zip(
        (
            "Water",
            "Trees",
            "Grass",
            "Flooded vegetation",
            "Crops",
            "Shrub & scrub",
            "Built",
            "Bare ground",
            "Snow & ice",
        ),
        (
            "#419bdf",
            "#397d49",
            "#88b053",
            "#7a87c6",
            "#e49635",
            "#dfc35a",
            "#c45e54",
            "#a99a89",
            "#b4d7f5",
        ),
        strict=True,
    )
)
RADIANCE = ("#1f1641", "#594294", "#a75e9b", "#e98a69", "#ffd889")
BUILT = ("#24243c", "#675286", "#a86e96", "#df8e83", "#ffd5a0")
TREES = ("#202843", "#265458", "#2c8a68", "#69b575", "#d3e693")
AREA_KEYS = {"vesu": "vesu", "vidyavihar": "mumbai"}


def rgb(color):
    return tuple(int(color[i : i + 2], 16) for i in (1, 3, 5))


def colorize(values, valid, colors, breaks=None):
    valid = valid & np.isfinite(values)
    clean = np.where(valid, values, 0)
    if breaks is None:
        indices = np.clip(clean, 0, len(colors) - 1).astype(np.uint8)
    else:
        indices = np.digitize(clean, breaks)
    rgba = np.zeros((4, *values.shape), dtype=np.uint8)
    rgba[:3] = np.asarray([rgb(c) for c in colors], dtype=np.uint8)[indices].transpose(2, 0, 1)
    rgba[3] = np.where(valid, 255, 0)
    return rgba


def read_band(dataset, name):
    return (
        dataset.read(dataset.descriptions.index(name) + 1, masked=True)
        .astype("float32")
        .filled(np.nan)
    )


def image_png(dataset, rgba, *, max_pixels=320):
    """Warp a colourised source grid into a Mercator rectangle with transparent gaps."""
    west, south, east, north = transform_bounds(dataset.crs, "EPSG:3857", *dataset.bounds)
    span = max(east - west, north - south)
    width = max(1, round(max_pixels * (east - west) / span))
    height = max(1, round(max_pixels * (north - south) / span))
    affine = from_bounds(west, south, east, north, width, height)
    image = np.zeros((4, height, width), dtype=np.uint8)
    reproject(
        rgba,
        image,
        src_transform=dataset.transform,
        src_crs=dataset.crs,
        dst_transform=affine,
        dst_crs="EPSG:3857",
        resampling=Resampling.nearest,
    )
    w, s, e, n = transform_bounds("EPSG:3857", "EPSG:4326", west, south, east, north)
    with MemoryFile() as memory:
        with memory.open(driver="PNG", width=width, height=height, count=4, dtype="uint8") as png:
            png.write(image)
        data = memory.read()
    return data, [[w, n], [e, n], [e, s], [w, s]]


def source_layers(dataset, kind, source):
    catalog = source["catalog"]
    if kind == "viirs":
        values = read_band(dataset, "avg_rad")
        count = read_band(dataset, "cf_cvg")
        valid = np.isfinite(count) & (count > 0)
        legend = tuple(zip(("< 20", "20–<35", "35–<45", "45–<60", "≥ 60"), RADIANCE, strict=True))
        yield (
            "viirs",
            values,
            valid,
            RADIANCE,
            (20, 35, 45, 60),
            {
                "title": "VIIRS nighttime radiance",
                "period": source["date"] + " monthly composite (export notes)",
                "resolution": "15 arc-seconds (about 464 m at the equator)",
                "unit": "nW/cm²/sr",
                "source": "Earth Observation Group · VIIRS · Public domain",
                "url": catalog,
                "legend": legend,
                "note": (
                    "No-data and zero-observation pixels are transparent. "
                    "Satellite radiance cannot establish street-level lighting."
                ),
            },
        )
        return
    count = read_band(dataset, "observation_count")
    observed = np.isfinite(count) & (count > 0)
    classes = read_band(dataset, "landcover")
    common = {
        "period": source["start"]
        + " to "
        + source["end_exclusive"]
        + " (end exclusive, export notes)",
        "resolution": "10 m native grid",
        "source": "Google & WRI · Dynamic World · CC BY 4.0",
        "url": catalog,
        "note": "Satellite classification context. Transparent pixels have no valid observations.",
    }
    yield (
        "landcover",
        classes,
        observed & np.isin(classes, np.arange(9)),
        tuple(color for _, color in CLASS_LEGEND),
        None,
        {
            **common,
            "title": "Dynamic World land cover",
            "unit": "Modal class",
            "legend": CLASS_LEGEND,
        },
    )
    for name, title, colors in (
        ("built", "Built-up probability", BUILT),
        ("trees", "Tree-cover probability", TREES),
    ):
        probability = read_band(dataset, name)
        legend = tuple(
            zip(("0–<20%", "20–<40%", "40–<60%", "60–<80%", "80–100%"), colors, strict=True)
        )
        yield (
            name,
            probability,
            observed & (probability >= 0) & (probability <= 1),
            colors,
            (
                0.2,
                0.4,
                0.6,
                0.8,
            ),
            {**common, "title": title, "unit": "% class probability", "legend": legend},
        )


def generate(root):
    inputs = root / "data/remote_sensing"
    audit = json.loads((inputs / "processed/manifest.json").read_text(encoding="utf-8"))
    config = json.loads((root / "config/remote_sensing.json").read_text(encoding="utf-8"))
    for area, key in AREA_KEYS.items():
        target = inputs / "web" / area
        target.mkdir(parents=True, exist_ok=True)
        layers = {}
        for kind in ("viirs", "dynamic_world"):
            entry = audit["datasets_by_area"][key][kind]
            path = inputs / config["areas"][key][kind]
            if (
                not path.is_file()
                or hashlib.sha256(path.read_bytes()).hexdigest() != entry["sha256"]
            ):
                print(f"{area}: {kind} skipped. Missing input or audit checksum mismatch.")
                continue
            with rasterio.open(path) as dataset:
                for id_, values, mask, colors, breaks, metadata in source_layers(
                    dataset, kind, entry["source"]
                ):
                    rgba = colorize(values, mask, colors, breaks)
                    if not rgba[3].any():
                        print(f"{area}: {id_} skipped. No valid pixels.")
                        continue
                    data, coordinates = image_png(dataset, rgba)
                    (target / f"{id_}.png").write_bytes(data)
                    layers[id_] = {**metadata, "coordinates": coordinates}
                    pixels = int((rgba[3] > 0).sum())
                    print(f"{area}: {id_}, {pixels} source pixels, {len(data)} bytes")
        (target / "layers.json").write_text(json.dumps(layers, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    generate(parser.parse_args().root)
