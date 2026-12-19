# Phase 5B routing optimisation

## Candidate discovery

The distance baseline remains an exact Dijkstra path between the snapped endpoints in the eligible graph. Access constraints are resolved before discovery, including partial edges, direction and the temporal restriction envelope inherited from Phase 5.

| Strategy | Mechanism |
|---|---|
| Distance enumeration | Phase 5 loopless distance ordering, preserved for archived replay and comparisons |
| Overlap penalty | Repeated shortest-path searches with temporary costs informed by how much of each physical segment lies in a buffered route corridor |
| Hybrid | A short prefix of distance-ordered paths, then overlap-penalised discovery within the same attempt budget |

The hybrid allocates up to one third of its attempts to distance enumeration, with an initial allowance of at least two where the budget permits. Penalty strengths are deterministic. The first batch penalises the baseline corridor. Subsequent batches can use an accepted route corridor with residual pressure on the baseline. This is a search heuristic. The same configured detour, physical overlap and near-parallel overlap rules qualify discoveries, and the result applies pairwise display overlap. Canonical directed physical intervals deduplicate candidates before route geometry construction and evidence scoring. Synthetic exhaustive enumeration checks shortest-distance correctness and counts available fixture alternatives. No preference-directed costs are used.

A cap-limited search can miss valid alternatives or a better preference within the detour budget. Repeated proposals consume the cap, and the response discloses heuristic discovery and exhaustion. A temporary weight never changes true length, access, evidence, detour or the final preference. Every retained candidate is evaluated before the illumination decision. The original distance-only command and direct Phase 5 comparison defaults remain available.

## Reuse and service interface

Graph instances reuse projected segment lines, the network and POI spatial indexes, and frozen expanded topology for junction-to-junction requests without supplemental access assertions. Load a new network for a new snapshot. Partial snaps or supplemental restrictions rebuild request-local topology. Penalty corridors and generated paths are request-local. An empty illumination inventory collapses to one unknown interval per walk. When assertions are present, time, extent, policy and conflicts are resolved for each walk. These rules avoid shared caches keyed on a user's origin or destination.

Construct an area with `AreaRouter.load_processed(directory, snapshot_sha256, boundary, evidence=...)` or wrap an existing `ComparisonEngine`. The snapshot ID comes from the verified build manifest and the endpoint boundary is WGS84. The existing benchmark rebuilds Vidyavihar from its pinned local OSM snapshot. Register loaded areas with `RoutingService`. Its request factory accepts WGS84 lon/lat pairs, an offset-aware departure, an independent preference and search settings. The factory defaults to hybrid and 24 attempts. `compare(area_id, request, policy)` returns the existing typed result with search diagnostics, inventory coverage and snap details. Unknown areas and unsupported endpoints raise a typed `LocationError`. Successful snapping with no walk returns a no-feasible-route result.

A supplied POI inventory can be marked `inventory_complete` for its declared scope or `partial`. A missing inventory is `unavailable` and returns null POIs. Both pilots use partial real-world inventory status. In Vidyavihar the cached OSM sample can return zero matching facilities, with real-world presence, opening hours, staffing and pedestrian access unresolved. No calls to external providers occur during routing.

## Reproducing benchmarks locally

Use the same pinned input caches as Phase 5. The benchmark emits public pair identifiers, metrics and reproducibility metadata into ignored files. Dates are fixed at 29 November 2026 in Asia/Kolkata. The legacy replay uses both modes and the original 100-path configuration. The expanded run takes one query sample per setting, pair and detour, with the area loaded. Timings exclude the independent-preference and late-night checks. Benchmark output carries the selected pairs and their snapshot versions.

~~~powershell
$uv = '.\.tools\uv\bin\uv.exe'
$env:UV_CACHE_DIR = Join-Path (Get-Location) '.uv-cache'
& $uv run --locked --offline --extra online --extra remote-sensing python -m safetynavigation.routing_replay --output outputs/phase5b-phase5-reproduction.json
& $uv run --locked --offline --extra online --extra remote-sensing python -m safetynavigation.routing_benchmark --mode profile --output outputs/phase5b-profile.json
& $uv run --locked --offline --extra online --extra remote-sensing python -m safetynavigation.routing_benchmark --mode full --output outputs/phase5b-full.json
& $uv run --locked --offline --extra online --extra remote-sensing python -m safetynavigation.routing_benchmark --mode sweep --output outputs/phase5b-sweep.json
& $uv run --locked --offline --extra online --extra remote-sensing python -m safetynavigation.routing_benchmark --mode repeat --output outputs/phase5b-repeat.json
~~~

The expanded sample retains the eight archived pairs and takes 12 additional mapped-junction pairs per pilot. Candidate vertices have at least three connected neighbours, are inside the reporting boundary, and lie on the largest strongly connected component. Separate straight-line distances into 180–419.99 m, 420–749.99 m and 750–1,249.99 m. Within each band, stratify by whether either endpoint has four or more neighbours and whether either joins a mapped main road. Select one per nonempty stratum by stable SHA-256 rank over sorted OSM node IDs. Fill remaining slots by the same rank. The procedure does not use alternative availability or preference outcomes. The sample is exploratory and pairs can share streets.

## Measured results

### Profile and cold setup

Under cProfile, the original Vidyavihar P4 query took 56.59 s. Loopless enumeration took 54.84 cumulative seconds and made 7,227 internal bidirectional searches, accounting for 51.97 cumulative seconds. These timings overlap. Expanded graph preparation took 0.26 s, the exact baseline query 0.04 s, construction of 101 route geometries 1.01 s, and the physical plus near-parallel overlap checks about 0.35 s. Scoring the retained route took under 0.004 s across profile construction and summarisation. Its POI query took 0.05 s. This instrumented run is separate from wall-clock results.

For the expanded benchmark, network loading or construction took 1.17 s for Vesu and 0.55 s for Vidyavihar. Preparing frozen topology added 0.08 s and 0.13 s respectively. POI indexes took 0.07 s and 0.01 s. Total cold area setup including archive and inventory I/O took approximately 1.61 s and 3.17 s respectively, excluding Python imports and sample selection. Warm timings below include snapping, graph preparation where needed, candidate search, evidence evaluation and distance-ordered result construction. Single query samples on one machine measure this local workload.

### Expanded public pair benchmark

All 32 baselines matched between strategies within 0.000001 m at every detour. The eight archived baselines also matched within 0.1 m. The original Phase 5 reproduction matched its prior non-timing output exactly. Repeating the expanded hybrid benchmark reproduced the 32-pair catalogue and all 96 non-timing query outputs.

| Detour | Search and cap | Median / p95 / max, s | Median paths | Pairs with alternatives | Distinct displayed alternatives | Cap reached |
|---|---|---|---:|---:|---:|---:|
| 10% | Distance 100 | 3.96 / 22.83 / 24.65 | 63 | 10/32 (31.3%) | 16 | 14/32 |
| 10% | Hybrid 24 | 0.48 / 1.97 / 2.05 | 24 | 10/32 (31.3%) | 14 | 32/32 |
| 20% | Distance 100 | 5.20 / 21.80 / 23.40 | 100 | 12/32 (37.5%) | 18 | 16/32 |
| 20% | Hybrid 24 | 0.57 / 1.97 / 1.99 | 24 | 14/32 (43.8%) | 21 | 32/32 |
| 30% | Distance 100 | 5.60 / 21.96 / 29.92 | 100 | 14/32 (43.8%) | 21 | 19/32 |
| 30% | Distance 24 | 1.45 / 5.50 / 11.18 | 24 | 11/32 (34.4%) | 14 | 25/32 |
| 30% | Hybrid 24 | 0.54 / 1.93 / 2.26 | 24 | 18/32 (56.3%) | 26 | 32/32 |

At 30%, displayed alternative detours were 0.15% / 7.96% / 27.88% (min / median / max) with distance 100 and 0.15% / 9.50% / 27.88% with hybrid 24. Median physical and near-parallel overlap fell from 56.7% and 63.5% to 40.8% and 56.8%. The median number of rejected similar discoveries fell from 53.5 to 7. Hybrid still proposed a median of 14 duplicate paths at 30%. These were discarded before geometry reconstruction and scoring. P4 fell from 13.57 s to 1.70 s and still returned only the baseline. P5 fell from 7.28 s to 0.92 s and gained a displayed alternative. Ankur fell from 8.98 s to 0.38 s.

At 30% hybrid gained Vesu J03 and J11 and Vidyavihar P5, J05 and J07, and missed the alternative that distance enumeration found on Vidyavihar P3. P3 was also missed at 10% and 20%. At 10%, P5 offset that loss in the aggregate. At 20%, Vesu J11 and Vidyavihar P5 and J05 gained alternatives. The archived eight-pair sweep at 30% found alternatives for three pairs with distance 24, penalty 24 and hybrid 12. The penalty-only run had 0.19 s median and 0.48 s p95 but recovered no turn-count improvement. Hybrid 40 recovered P3 and increased coverage to four of eight, with 0.88 s median and 2.25 s p95. The application defaults to hybrid 24 because it improved discovery over both distance budgets on all 32 pairs at 30%, while bounding warm latency on this sample. The 40-attempt budget is configurable.

Independent hybrid choices improved main-road share on 10 pairs and turns on 10 at 30%, with highest gains of 72.4 percentage points and 10 turns respectively. Distance 100 improved main-road share on 10 pairs and turns on six, with highest gains of 74.4 points and three turns. On Ankur, the hybrid reached 80.5% mapped main-road share versus the 8.1% baseline and the legacy candidate's 82.4%. P3's missed route also removed its one-turn improvement at budget 24. No preference-directed search was needed to establish the changes measured here.

All 96 expanded hybrid evening requests and 32 late-night checks withheld an illumination preference. At the 30% default, 18 pairs returned insufficient evidence and 14 returned shortest only. Available mapped features did not fill any illumination intervals. The bounds and decision gates remain experimental.

### Additional public junction pairs

The endpoints below are OSM node IDs. The replay output includes coordinates, geographic strata and snapshot identifiers.

| Pair | Vesu | Vidyavihar |
|---|---|---|
| J01 | 5087301111–10262072808 | 2246472713–4366100889 |
| J02 | 8667085976–8670448652 | 13718589681–13719798764 |
| J03 | 8670224707–8700725522 | 12854813284–12863948973 |
| J04 | 3170063922–11268469731 | 4369105824–10653480112 |
| J05 | 8670271786–8692258254 | 7379636283–12866469278 |
| J06 | 8772458530–11268469730 | 6568869621–12071465003 |
| J07 | 8670224711–8670271781 | 2246472515–12855367170 |
| J08 | 8700621082–8700699006 | 10936517727–12071465002 |
| J09 | 8667085980–8700610008 | 12866469279–14251986373 |
| J10 | 8670448646–8700725528 | 2246472238–10207309408 |
| J11 | 8667085980–8700610011 | 2246472691–12866469276 |
| J12 | 3170063531–8696231339 | 10936517727–11054611402 |

The verification run passed 93 tests, Ruff lint, the format check on 35 Python files and the offline lockfile check. The synthetic graph's exhaustive enumeration found one eligible alternative. Both penalty and hybrid recovered it within four attempts, while enumeration at the same cap missed it. Neither these cases nor the public graph replay establish real-world personal-security outcomes.
