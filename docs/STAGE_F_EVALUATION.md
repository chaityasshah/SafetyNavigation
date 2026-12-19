# Stage F independent Vesu evaluation

## Frozen inputs and sampling

The evaluation starts from Stage E `53a9efb` and the frontend checkpoint `41c0928`. The [public junction sample](../config/benchmarks/vesu-stage-f.json) was committed before evaluating routes in `4adc965`. The application uses the same 5 km reporting and 6 km extraction boundaries. The fixture records the processed graph and inventory checksums, the exact effective named inventory checksum, 5,483 searchable names, and 3,075 eligible mapped venue points. It also records the Stage D archive checksum. Gujarat RERA was outside the evaluation. Inputs came from the frozen local snapshot.

There are 126 directed junction pairs and 252 distinct public junctions. The 36 prospectively reserved pairs were retained. The remaining 90 use seed 611049, sorted candidate junction IDs and geography and aerial-distance strata. Each of east, west and cross-centre has 42 pairs, with 14 per 400–1,200 m, 1,200–2,600 m and 2,600–4,600 m aerial band. Endpoints lie inside the supported circle and outside the original pilot polygon. The test excludes archived Stage D/E endpoints and junctions within 70 m of the prior Stage C demonstration locations. Endpoints come from the largest directed strongly connected component. Connectivity is separately stressed outside that frame.

Thirty-six sparse pairs have zero eligible mapped venues within 150 m of the origin. Thirty-six dense pairs have at least six within 150 m, the 75th-percentile threshold for the candidate junctions. Eighteen residential-to-commercial pairs use junctions within 85 m of a named housing point and 45 m of an eligible venue, respectively. Those labels describe surrounding mapped uses, with no claim of building entrance, access or activity. Aerial length bands are assigned before routing. The numeric tables report the distribution of actual walking distances. The sample measures performance over these strata and may include shared streets, so a region-wide or real user availability estimate would require different sampling.

## Correctness and comparison protocol

Every pair was replayed at 10%, 20% and 30% detour. The reference builds a separate directed node graph from source edge geometries, retaining the shortest parallel edge. It independently computes exact distances for the actual snapped public nodes. This oracle applies to this frozen evaluation because no additional verified closure or access assertions were loaded. The production graph still enforces its existing mapped access policy.

The geometry verifier rebuilds each ordered edge traversal from its canonical offsets, including reverse orientation, and independently re-samples 10 m intervals with the final fractional length. Duration uses the existing 4.5 km/h assumption. It cross-checks main-road metres, projected geometry length, walking duration, reporting footprint, venue proximity and longest mapped venue gaps. The overlap check recomputes shared physical intervals and both directed buffered intersections. The Pareto check reconstructs the walked-distance and share vectors for the whole discovered candidate pool. It checks the 10-point threshold, selected cap, both 70% overlap limits, and that the selected alternative has minimum distance among qualifying non-dominated candidates. The search remains bounded. These tests give no guarantee about routes outside the discovered pool.

The [numerical results](stage-f/NUMERIC_RESULTS.md) provide stratified counts, p25/median/p95 distributions, trade-offs, sensitivity results, timings and profile samples. The [comparison rows](stage-f/comparisons.csv) join to the public fixture by pair ID.

![Availability and latency charts](stage-f/availability-latency.svg)

Sensitivity remeasures the discovered routes at 20 m and 50 m and checks 5- and 15-point minimum gains alongside the frozen 35 m and 10-point case. It leaves the live candidate pool fixed. This isolates selection effects and does not estimate how search itself would react to different settings. The sensitivity results had no influence on the approved model.

## Independent results and examples

All 378 runs preserved the independently computed shortest distance. All displayed walks passed the geometry check. Every mapped option met all checked constraints and zero were dominated within the eligible candidate pool. Verified illumination abstained on all 378 runs.

| Detour cap | Offers | Share of held-out pairs | Median extra walk | Median extra time |
|---:|---:|---:|---:|---:|
| 10% | 58 / 126 | 46.0% | 118.0 m | 1.57 min |
| 20% | 68 / 126 | 54.0% | 131.4 m | 1.75 min |
| 30% | 74 / 126 | 58.7% | 134.8 m | 1.80 min |

At 30%, the eastern, western and cross-area samples offered 22, 27 and 25 options out of 42 each. At the same cap, 39 pairs lacked a material gain, 10 lacked a distinct candidate and three lacked comparable spatial support. Four out of five named inventory entries are east of the centre. The western cohort can still show substantial road-share differences and a higher offer rate in this sample, so offer counts are unsuitable as an inventory completeness measure. The figures do not establish regional population or demand differences.

| Public pair at 30% | Fastest | Alternative change | Explanation |
|---|---:|---|---|
| F111, west | 1,563.76 m | +4.63 m, +25.31 road points, +0.54 venue points | A large road-share difference for a small detour. |
| F115, east | 1,449.95 m | +26.80 m, −13.54 road points, +10.08 venue points | More mapped venues nearby along the walk with a lower main-road share. |
| F006, west | 2,191.24 m | +554.35 m, +25.72 road points, −12.35 venue points | A large trade-off near the 30% cap. |
| F001, west | 793.40 m | No offer | Discovered alternatives lacked a material gain. |

At 35 m, moving the threshold to 5 and 15 points produced 85 and 62 offers. The same selected route or abstention was retained for 99 and 101 pairs, respectively. With the 10-point threshold fixed, the 20 m and 50 m buffers produced 68 and 75 offers at 30%. These remain provisional sensitivity and selection descriptions for this frozen inventory.

## Performance findings

Across the 378 in-process runs, median comparison time was 805 ms and p95 was 4.01 s. The candidate phase accounted for a 711 ms median and a 3.86 s p95. In the profiled tail case F036, 26 A* calls accounted for 1.85 s of a 2.87 s profiled comparison. This explains why normalizing the small response or work after candidate selection would have limited effect on the long-walk tail. Timings depend heavily on journey length and machine load.

The optimized loopback worker returned 24 warm serial responses in 978 ms median and 3.89 s p95. The 10 long serial requests reached 3.50 s median and 4.09 s p95. Cold process readiness measured 35.37 s median across three starts, with process- and snapshot-loading time included. Four bursts of two simultaneous long requests returned all eight responses, with 11.12 s p95. Four bursts of four returned eight successful responses and eight explicit busy responses. The successful subset had 13.75 s p95. These bursts deliberately target the longest benchmark journeys and characterize overload behavior on this machine.

The partial-edge profile concentrated 1.86 s of 2.15 s in constructing the request-local graph, including rebuilding traversals for edges with no split. The performance change reuses the immutable traversal object for an unchanged edge while preserving edge insertion order, weights and split/restriction behavior. The request still builds a private graph when needed. A more invasive split overlay would need separate correctness and memory evaluation. Reducing up to 26 A* searches could affect which alternatives are found and was outside this evaluation.

Seven alternating comparisons for the 784.03 m partial-edge case measured 1,177 ms median before and 956 ms after, an 18.7% reduction on this case. Complete outputs were identical. Ordered node, successor and predecessor signatures matched the approved implementation for the full unsplit graph, one and two endpoint splits, reversed endpoints, two snaps on one edge, and an explicit restriction split. All independent junction requests use that unchanged unsplit graph and the same policies. Every successful request in the optimized HTTP benchmark also reproduced its independently checked route IDs and exact shortest distance. The single-case improvement does not establish lower p95 for long walks.

Desktop first rendered streets measured 6.45 s median and 12.19 s p95. The mobile-sized viewport measured 2.82 s median and 23.58 s p95. The first mobile run took 28.68 s and the next four took 2.77–3.19 s, so the small-sample p95 is sensitive to the first run. The measured transferred response bodies by readiness were about 558 kB desktop and 515 kB mobile. These are local software-rendered timings. The two viewport samples do not establish a device performance ranking.

## Robustness probes

- Two fractional snaps on a public western route matched an independently augmented graph at 784.03 m. Moving both inputs 5 m east or west in the projected CRS produced 785.99 m and 795.46 m. All three remained below the policy's material gain threshold and kept verified illumination unknown. These are coordinate perturbations, with no claim that the shifts describe an actual entrance.
- A route to a mapped junction near the reporting edge measured 6,363.08 m. Only 64.5% of the walk sampled inside the reporting footprint and the mapped comparison abstained. An outside endpoint was rejected. A different in-area junction in a disconnected component returned no feasible mapped walk.
- Removing the venue index made mapped comparison unavailable while reproducing the exact fastest distance. The public RATNA KROOTI place record returned neither a preferred entrance nor a mapped entrance option. A nearby approximate snap remains possible under the existing rules. Evening and late-night on the same test pair produced the same contextual labels.

## Reproduction

Use the existing local environment and snapshots. The acquisition and regional input files remain governed by their existing provenance records. The frozen fixture is already committed. Recreating it with `--freeze` also requires the archived Stage D replay and reserved Stage E junctions. The command refuses to overwrite an existing fixture.

~~~powershell
.venv\Scripts\python.exe scripts/evaluate_stage_f.py --evaluate
.venv\Scripts\python.exe scripts/stress_stage_f.py
.venv\Scripts\python.exe scripts/benchmark_stage_f.py
.venv\Scripts\python.exe scripts/benchmark_stage_f_topology.py
# With the local production preview and expanded API running
$env:SAFETYNAV_WEB = 'http://127.0.0.1:4195'
node frontend/scripts/stage-f-map.mjs
.venv\Scripts\python.exe scripts/summarize_stage_f.py
~~~

The in-process phase timing excludes the independent oracle and geometry verification. The HTTP benchmark measures fresh worker startup, first requests of three lengths, 24 serial repetitions and four two- and four-request bursts on a dedicated loopback port. Browser startup uses five fresh desktop and five fresh mobile-sized Edge contexts, software WebGL, the local basemap and the built frontend. These workloads are not interchangeable. In particular server timings cannot predict first map paint.

## Interpretation and deployment readiness

The venue inventory is incomplete and uneven across the pilot. Residence names and a nearby venue point do not establish a usable gate, opening hours, crowding or access to assistance. An eligible venue marker can come from an establishment with unverified current operation. The 35 m test measures geometric proximity to mapped points and permits results across a wall or other access barrier. The 10-point rule and Pareto method express differences in mapped characteristics. Alternative availability measures how often candidates met the mapped comparison criteria. Safety prediction accuracy would require independent labelled outcomes. The separate verified-nighttime illumination model still abstains.

The system is suitable for a local research demonstration with the pilot, evidence gaps, bounded search and approximate access disclosed. Public readiness requires a deployment-specific load and memory budget, a fresh-browser rendering check on real devices, source-specific redistribution review, and operational treatment of slow comparisons and explicit busy responses. Independent field evidence would be required before making claims about personal security. No deployment, tuning, data acquisition or source integration took place in Stage F.


## Verification

The backend suite passed 174 tests and skipped one optional OSM extraction fixture because `osmium` is absent. The existing Reliance Market approach test also passed in isolation. Ruff lint and formatting, the offline lock check, frontend lint and TypeScript passed. All ten browser startup samples completed.
