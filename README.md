# SafetyNavigation

**A smarter way to navigate after dark.**

An independent AI & Data Science portfolio project exploring evidence-aware pedestrian route comparison in Vesu, Surat, India.

[Technical documentation](docs/README.md) · [Independent evaluation](docs/STAGE_F_EVALUATION.md) · [Run locally or with Docker](docs/DEPLOYMENT.md) · [Data rights](DATA_LICENSE.md)

![SafetyNavigation cinematic homepage with illustrative city artwork](docs/images/cinematic-homepage.png)

## Why this project

Walking navigation typically optimizes distance or time. After dark, a pedestrian may also want to compare the mapped surroundings of alternative walks, such as the proportion of main roads and proximity to public-facing establishments. SafetyNavigation investigates whether those trade-offs can be presented transparently while preserving the exact shortest walking route.

The primary pilot is a 5 km supported circle around Jash Residency, Vesu, with a 6 km network extraction radius. A smaller Vesu snapshot and provisional Vidyavihar–Ghatkopar pilot remain available. All route recommendations are bounded, mapped contextual comparisons. Verified street illumination requires qualifying observations and currently abstains. The application uses deterministic graph algorithms and geospatial feature engineering, with no trained safety-prediction model or verified personal-security outcome.

![Real western Vesu route comparison with separate illumination notice](docs/images/vesu-route-comparison.png)

*Actual local browser capture. A mapped trade-off can include additional distance, higher mapped main-road share or higher mapped establishment proximity. The lighting notice remains visible.*

[View the eastern Vesu route comparison](docs/images/vesu-eastern-route.png).

## Features

- Exact shortest-distance pedestrian routing, plus at most one qualifying mapped contextual trade-off and a distinct fewer-turns option when available.
- Area-wide typo-tolerant search of 5,483 mapped named locations, including businesses, residences and public facilities.
- Entrance-aware endpoint resolution, optional map selection, explicit uncertainty and local-reviewed access corrections.
- Responsive MapLibre planner with route geometries, place markers, layer controls, local basemap and opt-in OpenFreeMap.
- On-demand VIIRS, Dynamic World, Google Open Buildings layers with attribution.
- Separate illumination evidence, coverage, uncertainty and abstention, with no fabricated safety score.
- Cinematic homepage built from approved illustrative artwork and real evaluated route geometry. Route requests stay transient.

## System architecture

```mermaid
flowchart LR
    A["Pinned spatial sources"] --> B["Offline acquisition + provenance"]
    B --> C["Projected features + walking graph"]
    C --> D["GeoParquet / JSON snapshot"]
    D --> E["FastAPI + spatial indexes"]
    E --> F["Exact shortest + bounded candidate search"]
    F --> G["Pareto selection + separate illumination policy"]
    E --> H["Same-origin viewport / search / overlays"]
    G --> I["React + MapLibre planner"]
    H --> I
    J["Lazy cinematic homepage"] --> I
```

The Python pipeline preserves raw source lineage, boundaries, network identifiers, access tags and spatial joins. It normalizes and deduplicates places, prepares access information, calculates environmental context and stores a reproducible local snapshot. FastAPI loads the immutable topology and indexes once. The frontend requests only its viewport and optional layers, while location search spans the supported area. See the [technical overview](docs/TECHNICAL_OVERVIEW.md) for modules and data flow.

## Routing and mathematical objectives

The directed pedestrian graph uses actual walked lengths, including partial-edge traversals. Let *L* denote walking length, *R* the mapped main-road distance share and *F* the share of walked length sampled within 35 m of an eligible named mapped establishment.

The exact baseline minimizes *L*. Additional weighted graph searches discover alternatives using road class and establishment proximity. The algorithm filters the bounded candidate pool by the selected detour, route diversity and comparable coverage.

The three-objective Pareto comparison minimizes *L* while maximizing *R* and *F*. A route dominates another if every objective is at least as good and one is strictly better. An alternative must improve at least one mapped share by **10 percentage points**, satisfy the detour limit and pass both overlap screens. The nearest qualifying non-dominated candidate is selected, with deterministic physical-path tie breaking. The internal 50/50 weighted comparator is used in experiments only.

See [live contextual comparison](docs/STAGE_E_LIVE_CONTEXT.md) for cost functions and selection details and [illumination evidence](docs/EVIDENCE_ROUTING.md) for the independent evidence policy.

## Independent evaluation

The Stage F sample was frozen before evaluation. It comprises 126 previously unused public junction pairs across eastern, western and cross-area strata, aerial distance bands and contrasting mapped-establishment densities. Each pair was tested under three detour caps, with independent graph-distance and traversal-metric checks.

| Detour cap | Contextual alternatives | Median added walking distance |
| --- | ---: | ---: |
| 10% | 58 / 126 (46.0%) | 118.0 m |
| 20% | 68 / 126 (54.0%) | 131.4 m |
| 30% | 74 / 126 (58.7%) | 134.8 m |

**378/378** exact shortest distances preserved. Every displayed contextual walk met the tested constraints, and illumination abstained in every run. Stage G4 reproduced all 378 archived comparisons, including the selected route IDs and context measurements. Alternative availability describes this held-out route sample. Real-world personal-security outcomes remain unmeasured.

![Stage F availability and latency charts](docs/stage-f/availability-latency.svg)

[Evaluation report](docs/STAGE_F_EVALUATION.md) · [Frozen numerical results](docs/stage-f/NUMERIC_RESULTS.md) · [Machine-readable comparisons](docs/stage-f/comparisons.csv)

## Performance

Measured on the local Windows development machine using the verified G4 production-style server. Browser startup measurements use software-rendered Edge and fresh contexts.

| Metric | Median | p95 |
| --- | ---: | ---: |
| Warm serial route comparisons (24/24) | 0.43 s | 2.04 s |
| Two simultaneous long comparisons (8/8) | 4.09 s | 4.65 s |
| Four simultaneous long comparisons (16/16) | 6.17 s | 8.16 s |
| Desktop first streets (five runs) | 4.78 s | 6.55 s |
| Mobile-sized first streets (five runs) | 2.23 s | 2.33 s |

The expanded network contains 22,975 nodes and 51,280 directed edges. The verified runtime snapshot contains 55 payload files totaling 58.5 MB. G4 recorded 200 passing backend tests (one optional dependency skipped), 28 passing browser checks and successful lint, type checking and builds. [Release verification](docs/STAGE_G6_1_RELEASE_CLEARANCE.md)

## Technology stack

| Layer | Tools |
| --- | --- |
| Geospatial processing | Python 3.14, GeoPandas, Shapely, pyproj, OSMnx, GeoParquet |
| Routing | NetworkX, indexed A* candidate search, spatial indexes, Pareto comparison |
| API | FastAPI, Pydantic, Uvicorn |
| Interface | React, TypeScript, MapLibre GL JS, Vite, GSAP, Lucide |
| Quality and reproducibility | uv, npm lockfile, pytest, Ruff, ESLint, Playwright |

## Run locally

Requirements are Python 3.14, uv, Node 24 and the approved local runtime snapshot. The source repository alone cannot reconstruct every licensed, pinned asset without the corresponding verified inputs. Download the verified public deployment and data offer from [v1.0.0-beta](https://github.com/chaityasshah/SafetyNavigation/releases/tag/v1.0.0-beta).

From PowerShell in the project root, for a verified runtime directory already available locally:

```powershell
uv sync --locked --extra api
npm.cmd --prefix frontend ci
npm.cmd --prefix frontend run build
$env:SAFETYNAV_ROOT = (Resolve-Path runtime-data).Path
$env:SAFETYNAV_FRONTEND_DIST = (Resolve-Path frontend/dist).Path
$env:SAFETYNAV_PUBLIC_RELEASE_DIR = (Resolve-Path public-release).Path
uv run --locked --extra api uvicorn safetynavigation.api.production:create_production_app --factory --host 127.0.0.1 --port 4211 --no-access-log
```

Open [the homepage](http://127.0.0.1:4211/) or [the planner](http://127.0.0.1:4211/map). Use the [deployment guide](docs/DEPLOYMENT.md) for snapshot preparation, container commands, health checks and hosting configuration.

```powershell
uv run --locked --extra api pytest -q
uv run --locked ruff check .
uv lock --check --offline
npm.cmd --prefix frontend run lint
npm.cmd --prefix frontend run build
$env:SAFETYNAV_WEB = 'http://127.0.0.1:4211'
npm.cmd --prefix frontend test
```

## Limitations, privacy and evidence

- Mapped establishments do not establish opening status, public activity, accessible assistance or verified illumination. Unmapped areas remain uncertain.
- Commercial and residential coverage varies geographically. Entrances may be inferred or approximate. The user can adjust endpoints.
- The candidate search is bounded. Walking duration uses a 4.5 km/h assumption and route availability is conditional on mapped pedestrian access.
- Routing requests, exact endpoints and searches remain transient. Optional OpenFreeMap tile requests can disclose the viewed area to that service.
- Satellite radiance, building footprints and land cover are contextual layers. Historical street imagery coverage is excluded from the public release. Actual personal-security outcomes and continuous nighttime street conditions remain unverified.

## Licensing and attribution

Original application code is licensed under [MIT](LICENSE) by Chaitya Sapnesh Shah. Geographic datasets, dependencies and illustrations retain their own terms. See [data licensing and database offer](DATA_LICENSE.md), [source attribution](ATTRIBUTION.md), [artwork provenance](docs/ARTWORK_PROVENANCE.md) and [third-party notices](THIRD_PARTY_NOTICES.md). The application links to its matching data download and checksum. The [public data offer](https://github.com/chaityasshah/SafetyNavigation/releases/download/v1.0.0-beta/safetynavigation-data.zip) and [SHA-256 release manifest](https://github.com/chaityasshah/SafetyNavigation/releases/download/v1.0.0-beta/release-manifest.json) accompany the published prerelease. Hosting verification remains pending.
