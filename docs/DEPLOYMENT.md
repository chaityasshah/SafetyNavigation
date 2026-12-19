# Public release deployment

The G6.1 package is designed for a single same-origin FastAPI/Uvicorn worker. The public runtime is the contact-minimized 55-file snapshot with historical imagery coverage excluded. It has a matching downloadable database archive and SHA-256 manifest. The process fails startup if the configured public files and runtime checksums do not match.

## Run the prepared package locally

Extract `safetynavigation-public-deployment.zip` into an ordinary local directory. It contains the backend source, lockfiles, compiled frontend, `runtime-data/`, `public-release/`, licences and instructions. Install Python 3.14 and uv, then run from that directory:

```powershell
uv sync --locked --no-dev --extra api
$env:SAFETYNAV_ROOT = (Resolve-Path runtime-data).Path
$env:SAFETYNAV_FRONTEND_DIST = (Resolve-Path frontend/dist).Path
$env:SAFETYNAV_PUBLIC_RELEASE_DIR = (Resolve-Path public-release).Path
uv run --locked --no-dev --extra api uvicorn safetynavigation.api.production:create_production_app --factory --host 127.0.0.1 --port 4211 --no-access-log
```

- [Homepage](http://127.0.0.1:4211/)
- [Navigation application](http://127.0.0.1:4211/map)
- [Data download and licences](http://127.0.0.1:4211/data/)
- [Health endpoint](http://127.0.0.1:4211/api/v1/health)

The public repository source archive can also be built using Node 24 and `npm.cmd --prefix frontend ci` followed by `npm.cmd --prefix frontend run build`. Use the matching public deployment package's runtime and public-release directories. The source package and data offer are distributed separately.

## Docker

The source archive includes the Dockerfile and deny-by-default build context. The image builds with Node 24 and the locked npm packages, installs Python 3.14 and uv 0.13.10 dependencies, and serves the compiled app as non-root UID 10001. It checks all area readiness and uses a one-worker process. The verified public runtime and the data-offer directory must be mounted read-only. The public image configuration requires both.

From the clean source directory, with the extracted deployment package available:

```powershell
docker build --tag safetynavigation:g6.1 .
$runtime = (Resolve-Path PATH_TO_PUBLIC_DEPLOYMENT/runtime-data).Path
$offer = (Resolve-Path PATH_TO_PUBLIC_DEPLOYMENT/public-release).Path
docker run --rm --name safetynavigation --publish 127.0.0.1:4211:8000 --mount "type=bind,source=$runtime,target=/runtime-data,readonly" --mount "type=bind,source=$offer,target=/public-release,readonly" safetynavigation:g6.1
```

Replace the two example paths with the actual local extraction folder. Inspect health with `docker inspect --format '{{.State.Health.Status}}' safetynavigation` in a separate terminal. Docker is unavailable on the Windows development laptop. Linux wheel compatibility, container startup and target-host capacity still need verification.

## Public launch

The approved source and matching archives are available from [v1.0.0-beta](https://github.com/chaityasshah/SafetyNavigation/releases/tag/v1.0.0-beta). The [public data archive](https://github.com/chaityasshah/SafetyNavigation/releases/download/v1.0.0-beta/safetynavigation-data.zip) and [SHA-256 release manifest](https://github.com/chaityasshah/SafetyNavigation/releases/download/v1.0.0-beta/release-manifest.json) accompany the licence and modification disclosures. The local verified data page offers the same archive through `/data/`.

- Use a CPU host with at least an initial 2 GB RAM budget for one worker. Measure actual capacity.
- Place Uvicorn behind an HTTPS reverse proxy with host validation and trusted forwarded-header settings. Restrict the backend port to the gateway.
- Preserve the 4 KiB comparison/search body cap, bounded application queue and per-client public rate limits. Disable access logs containing endpoints, searches or query strings.
- Keep the public data and notices directory reachable, and ensure browser downloads match the release checksum.
- Recheck cached source attribution, both homepage links, the expanded default, all three pilots and representative archived routes on the chosen host. Record the concrete image digests and Linux dependency notices.

The original private research runtime is maintained separately. The public package has its own manifest and release profile.
