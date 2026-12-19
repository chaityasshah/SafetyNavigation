# Current technical architecture

This is the implementation at the finalized G4 application checkpoint. The original development decisions and milestone-specific analyses remain in the private development history.

## Data pipeline and spatial model

1. Boundary configuration uses Jash Residency at 21.1456° N, 72.7697° E. The 5 km reporting circle and 6 km extraction circle are projected to EPSG:32643. WGS84 is used for geographic presentation.
2. Pinned OSM elements produce a directed admissible pedestrian graph. Complete way geometry, physical segment IDs, access tags, barriers and connected footpaths inform routing and endpoint resolution. Canonical edges are retained through partial traversals.
3. Overture, OSM, Foursquare and AllThePlaces place assertions are normalized and matched by identity, category, distance and provider lineage. Named properties, streets and supplemental records enter search independently of contextual eligibility.
4. The environment processing preserves native VIIRS resolution and valid pixels. Dynamic World and building footprints contribute projected area or segment context. Historical imagery coverage is excluded from the public runtime.
5. GeoParquet graph/feature tables, raw permitted bounded inputs and JSON receipts support reproducibility. The server uses spatial indexes, cached non-personal data and bounded viewport queries. The 55-file public runtime is checksum-verified and excludes private inputs. [Source and licence matrix](../DATA_LICENSE.md)

## Runtime flow

| Responsibility | Implementation |
| --- | --- |
| Acquisition and expansion | `expansion.py`, `osm_snapshot.py`, `enrichment_sources.py`, `foursquare_integration.py` |
| Spatial features and matching | `osm_features.py`, `place_matching.py`, `expanded_properties.py`, `mapped_context.py`, `expanded_environment.py` |
| Route graph and exact baseline | `routing.py`, `route_service.py` |
| Candidate discovery and comparison | `candidate_search.py`, `comparison.py` |
| Verified illumination evidence | `illumination.py`, `assertions.py`, `evidence.py` |
| HTTP and map assets | `api/app.py`, `api/pilots.py`, `api/routes.py`, `api/viewport.py`, `api/access.py`, `api/production.py` |
| Browser | `frontend/src/App.tsx`, `WalkMap.tsx`, `api.ts`, `TripPanel.tsx`, `CinematicHome.tsx` |

The source lives under `src/safetynavigation/`. The production app loads geography once. The two-slot comparison gate and bounded pending queue limit CPU-intensive work. The same-origin API exposes area metadata, local search, viewport features, optional rasters, endpoint access and route comparison. Results are typed, transient and invalidated when inputs change. [API contract](API.md)

## Route mathematics

For an admissible directed walk, let the actual traversed interval lengths be ℓᵢ. Walking distance is L = Σℓᵢ and estimated time is L / 75 minutes when L is in metres. Main-road share R is Σℓᵢ for primary, secondary, tertiary and trunk classes divided by L, with comparable classes required. Establishment proximity F is calculated using midpoint samples of at most 10 m, including fractional remainders. Each interval contributes once if its midpoint falls within 35 m of any eligible mapped venue and the reporting footprint. F is null without comparable spatial support. The eligible categories are shops, supermarkets, convenience stores and food/drink establishments.

The exact baseline minimizes L before computing the contextual alternatives. The expanded bounded corridor search attempts 24 paths including the baseline, followed by three deterministic probes with edge cost

```text
c(e) = length(e) × [1 + λ(1 − x(e))]
x(e) = αR_e + (1 − α)F̃_e
F̃_e = 0.5 + 0.5 f_e
(α, λ) ∈ {(0.5, 0.5), (0.5, 1.25), (0.2, 1.25)}
```

Here f_e is the full canonical edge's mapped-establishment proximity fraction. Unknown road class or unavailable spatial footprint supplies neutral discovery support. Discovery weights are nonnegative. They guide the bounded search while the exact baseline remains independent. Canonical path identity, partial intervals, walking constraints and admissible heuristics prevent geometry drift. [Algorithm and acceptance details](STAGE_E_LIVE_CONTEXT.md)

Selection uses (L minimized, R maximized, F maximized). A path is eligible when it is within the selected detour, satisfies the 70% exact and geometric overlap screens (12 m geometric tolerance), is comparable in both mapped shares, gains at least 0.10 in either share relative to the baseline, and is not Pareto-dominated within the comparable discovered pool. Choose the minimum-distance qualifying route, with canonical physical traversal and offsets as the tie-breaker. One contextual alternative is offered. Separate fewest-turns or verified illumination labels may coexist under the existing diversity rule.

The 50/50 weighted road/frontage comparator is an internal experiment. Verified illumination has independent coverage, uncertainty bounds and rolling weakest-window rules. It abstains when evidence gates fail. The live model assigns no direction to vegetation, satellite radiance, building density or potential assistance proximity. [Evidence specification](EVIDENCE_ROUTING.md)

## Evaluation and deployment

The 126-pair [held-out fixture](../config/benchmarks/vesu-stage-f.json) was frozen before independent testing. The 378 evaluations use separate shortest-path and traversed-edge measurement checks, three detour limits and geographical strata. The [report](STAGE_F_EVALUATION.md) and [archived CSV](stage-f/comparisons.csv) are preserved. [Performance optimizations](STAGE_G2_PERFORMANCE.md) retain the candidate results and exact shortest distances. [Production verification](STAGE_G6_1_RELEASE_CLEARANCE.md) and the [current deployment guide](DEPLOYMENT.md) describe the release process and limitations.
