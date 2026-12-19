"""Same-origin release entry point for the compiled frontend and local API."""

import json
from hashlib import file_digest
from os import environ
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles

from safetynavigation.api.app import create_app
from safetynavigation.api.config import Settings
from safetynavigation.api.pilots import load_runtime

# OpenFreeMap is the optional, externally hosted basemap. The default map,

# endpoints, search and route comparisons are all served from this origin.

CSP = (
    "default-src 'self'; "
    "script-src 'self'; worker-src 'self' blob:; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob: https://tiles.openfreemap.org; "
    "connect-src 'self' https://tiles.openfreemap.org; "
    "font-src 'self' data: https://tiles.openfreemap.org; "
    "object-src 'none'; base-uri 'self'; frame-ancestors 'none'; form-action 'self'"
)


PUBLIC_PROFILE = "public-g6.1"


def digest(path: Path) -> str:

    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def checked_manifest(directory: Path, name: str) -> dict:

    directory = directory.resolve(strict=True)

    manifest = json.loads((directory / name).read_text(encoding="utf-8"))

    files = {p.relative_to(directory).as_posix() for p in directory.rglob("*") if p.is_file()}

    if files != set(manifest["files"]) | {name}:
        raise ValueError("Public release file list does not match its manifest.")

    for relative, expected in manifest["files"].items():
        path = directory / relative

        if (
            not path.resolve().is_relative_to(directory)
            or path.stat().st_size != expected["bytes"]
            or digest(path) != expected["sha256"]
        ):
            raise ValueError("Public release payload checksum mismatch.")

    return manifest


def validate_public_release(root: Path, release: Path):

    try:
        root, release = root.resolve(strict=True), release.resolve(strict=True)

        if root.is_relative_to(release) or release.is_relative_to(root):
            raise ValueError("Public files and runtime data must use separate directories.")

        data = checked_manifest(root, "release-manifest.json")

        notice = checked_manifest(release, "release.json")

        if (
            data.get("profile") != PUBLIC_PROFILE
            or notice.get("profile") != PUBLIC_PROFILE
            or notice["runtime_manifest_sha256"] != digest(root / "release-manifest.json")
            or "safetynavigation-data.zip" not in notice["files"]
            or "index.html" not in notice["files"]
            or any(path.startswith("data/remote_sensing/imagery/") for path in data["files"])
        ):
            raise ValueError("The runtime does not match the cleared data offer.")

    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise RuntimeError(
            "The public runtime and data offer failed release verification."
        ) from exc


def create_production_app(
    dist: Path | None = None,
    *,
    settings: Settings | None = None,
    loader=load_runtime,
    release_dir: Path | None = None,
) -> FastAPI:
    """Serve only the built assets and the two application entry paths."""

    options = settings or Settings(include_expanded=True, cors_origins=())

    directory = dist or Path(environ.get("SAFETYNAV_FRONTEND_DIST", "frontend/dist"))

    directory = directory.resolve(strict=True)

    index = directory / "index.html"

    if not index.is_file():
        raise FileNotFoundError("Build the frontend before starting the release server.")

    configured = environ.get("SAFETYNAV_PUBLIC_RELEASE_DIR")

    release = release_dir or (Path(configured) if configured else None)

    def require_runtime(options: Settings):

        if release is not None:
            validate_public_release(options.root, release)

        else:
            manifest = options.root / "release-manifest.json"

            if (
                manifest.is_file()
                and json.loads(manifest.read_text(encoding="utf-8")).get("profile")
                == PUBLIC_PROFILE
            ):
                raise RuntimeError("The public runtime requires its matching data offer.")

        runtime = loader(options)

        if options.include_expanded and (
            runtime.expanded_map is None or "vesu-expanded" not in runtime.service.areas
        ):
            raise RuntimeError("The expanded Vesu navigation snapshot is unavailable.")

        return runtime

    application = create_app(options, loader=require_runtime, docs_enabled=False)

    application.mount("/assets", StaticFiles(directory=directory / "assets"), name="assets")

    application.mount(
        "/cinematic", StaticFiles(directory=directory / "cinematic"), name="cinematic"
    )

    if release is not None:
        application.mount("/data", StaticFiles(directory=release, html=True), name="data-offer")

    else:

        @application.get("/data/", include_in_schema=False, response_class=HTMLResponse)
        async def private_data_notice():

            return HTMLResponse(
                "<main><h1>Data and licences</h1><p>This local research instance "
                "has no configured public download.</p><p>Map data © "
                '<a href="https://www.openstreetmap.org/copyright">OpenStreetMap contributors</a>. '
                '<a href="/map">Return to the planner</a>.</p></main>'
            )

    @application.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
    @application.api_route("/map", methods=["GET", "HEAD"], include_in_schema=False)
    @application.api_route("/map/", methods=["GET", "HEAD"], include_in_schema=False)
    async def entry():

        return FileResponse(index, headers={"Cache-Control": "no-cache"})

    @application.middleware("http")
    async def release_headers(request, call_next):

        response = await call_next(request)

        response.headers["Content-Security-Policy"] = CSP

        response.headers["X-Content-Type-Options"] = "nosniff"

        response.headers["X-Frame-Options"] = "DENY"

        response.headers["Referrer-Policy"] = "no-referrer"

        return response

    return application
