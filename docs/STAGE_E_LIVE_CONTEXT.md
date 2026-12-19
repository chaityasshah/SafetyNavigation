# Stage E live mapped route comparison

## Scope and contract

Expanded Vesu automatically compares mapped trade-offs on the existing 5 km reporting and 6 km network geometry. The UI still starts with the fastest eligible walking route. It may offer one additional mapped trade-off and keeps fewest turns and verified nighttime illumination as independent route labels. Equivalent choices share one card. The original Vesu and Vidyavihar workflows retain their existing preferences and endpoints. This work uses the frozen OSM network and currently installed place inventory. It downloads or collects no new datasets and stores no user journeys.

An automatic `POST /api/v1/routes/compare` for `vesu-expanded` returns optional `mapped_context` per route and a `context_status` for comparison. The route object contains mapped establishment proximity share, sampled reporting-footprint share, and longest mapped venue gap in metres. `establishment_share` and `longest_mapped_gap_m` are null when sampling crosses incomplete spatial scope. The status is one of `offered`, `unavailable`, `no_distinct_candidate`, `outside_comparable_coverage`, `no_material_improvement` or `overlaps_displayed_route`. The client shows named changes in mapped road and venue shares, added distance and percentage detour. It discloses a longer mapped-venue gap when the rounded change is material and describes hours and access as unverified. Existing clients can ignore the additive fields. Supporting facilities, satellite and other remote layers remain in their original details and overlays.

## Algorithm

Let L be the sum of the lengths actually walked, including partial edge intervals. Main-road share R is the classified primary, secondary, tertiary and trunk length divided by L after walking-edge admissibility. A comparable R requires known classes. On each oriented used edge, split into intervals of up to 10 m, using any shorter final remainder. Sample each midpoint and count an interval once if its midpoint is within the reporting polygon and ≤35 m from at least one eligible named mapped venue. F is the sum of those counted interval lengths divided by L. Venue categories are shops, supermarkets, convenience stores and food/drink; search-only data such as residential pins and mapped offices do not enter this measure. Longest mapped gap is the longest adjacent sequence of intervals without a mapped venue hit. It can cross segment boundaries. The zero case describes a snapshot and cannot establish absence of businesses. Endpoint fractions, reversed walking directions and closure splits are measured over their actual traversal geometry.

The app builds an immutable oriented-edge measure table from the loaded graph and local named inventory when the expanded pilot starts. There is no disk cache to confuse vintages. After a verified asset change, restart the backend to rebuild the table. Partial checks use request-local geometry and retain no coordinates. The search and metric layers share the same approved venue categories. The Stage D discovery-only cache had additionally admitted mapped commercial complexes. This is one possible source of archived discovery differences.

The exact unweighted baseline uses the existing legal pedestrian graph and existing access handling. The 24-attempt expanded corridor search, including the baseline, is followed by three deterministic context probes. Probe cost is **c(e)=ℓ(e)[1+λ(1−x(e))]**, with **x=αR_e+(1−α)F̃_e**, and **F̃_e=0.5+0.5·f_e**, where f_e is the complete canonical edge's fraction with mapped venue support. Unknown road class uses 0.5 and unavailable venue footprint contributes a neutral 0.5. The (α,λ) settings are (0.5,0.5), (0.5,1.25), and (0.2,1.25). The baseline's exact distance and the non-negative discovery penalties preserve admissible A* search bounds. Probe paths traverse the same restricted graph as the baseline. Deduplicate in physical traversal order. Filter by the selected detour ceiling and the existing maximum 70% geometric and exact overlap screen with 12 m tolerance.

For comparable routes consider the vector **(L↓, R↑, F↑)**. A route dominates another only when it is no worse on all three axes and strictly better on at least one. An eligible alternate must be non-dominated in the whole comparable candidate pool and gain at least **0.10** in R or F over the exact shortest walk. Sort by distance ascending and then by canonical ordered physical segments and offsets ascending. Choose the first that can coexist with a separately displayed verified illumination route under pairwise overlap. The fastest route is always first. Up to three cards fit the existing planner. The internal comparator is **(R+F)/2**, used by the offline replay and omitted from the response. Search remains bounded and there is no global contextual optimality claim.

The full-bounds verified illumination gates and their evidence requirements remain independent. Evenings and late nights use the same mapped variables and probe formulas. Opening status, crowds, and pedestrian access to assistance are unverified. An apparent mapped advantage establishes no safety outcome.

## Verification and held-out set

The Stage E replay checks all 66 previously archived Vesu junction pairs at 10/20/30% detour over loopback, validates fastest distance against the known exact network length, validates projected route geometry against reported metres, and checks the verified illumination abstention and contextual option invariants. The archived Stage D test filtered smaller caps out of a fixed 30% pool. The live search uses the selected bound during candidate generation, which can change corridor seeds. Lexicographic physical path ordering settles exact ties.

The [reserved junctions](../config/benchmarks/vesu-heldout-junctions.json) contain 36 public OSM pairs for future independent evaluation, sampled without running routing or calculating context. The seed is 2718228. Both ends are in the frozen graph's largest directed strongly connected component and inside the reporting polygon. Sampling uses four pairs for each east/west/cross-centre and aerial distance-band combination (0.4–1.2, 1.2–2.6 and 2.6–4.6 km). Stage D endpoints and junctions within 70 m of older Stage C demonstration endpoints are excluded along with the original pilot reporting polygon. No reserved junction is repeated. Real walking length, route availability and outcome labels will be evaluated only in the next approved milestone. These are independent endpoint pairs and may still share streets.

~~~powershell
$env:SAFETYNAV_EXPANDED='1'
.venv\Scripts\python.exe -m uvicorn safetynavigation.api.app:app --host 127.0.0.1 --port 8013 --no-access-log

# In a second terminal
$env:SAFETYNAV_API='http://127.0.0.1:8013'
npm.cmd --prefix frontend run build
npm.cmd --prefix frontend run preview -- --port 4195 --strictPort

# From the repository root with the backend running
.venv\Scripts\python.exe scripts/replay_stage_e.py
~~~

## Live results

| Detour cap | Balanced trade-offs (live / archived) | Targeted trade-offs (live / archived) |
|---|---:|---:|
| 10% | 18 / 18 of 54 | 5 / 7 of 12 |
| 20% | 22 / 22 of 54 | 7 / 7 of 12 |
| 30% | 24 / 24 of 54 | 7 / 7 of 12 |

At 30% the live balanced counts are 10 east, 9 west and 5 cross-centre. At this cap 62 of 66 live decisions match the archived decision and measured selected-route metrics. Agreement includes pairs that abstain in both runs. Differences are possible under the shared-inventory probe and deterministic tie ordering described above. All 198 comparisons preserve archived exact shortest distances, agree with traversed route geometry to within 0.01 m, and keep verified illumination unranked. Sample two-request runs used both local comparison slots successfully and produced identical contextual options across evening and late night.

| Public pair, 30% cap | Fastest | Extra | Main-road share change | Mapped venue share change |
|---|---:|---:|---:|---:|
| Western #41 | 956.66 m | +3.60 m (0.38%) | +40.30 points | +9.51 points |
| Eastern #24 | 1,177.08 m | +46.84 m (3.98%) | +19.46 points | +14.39 points |
| Eastern #26 | 2,465.21 m | +382.71 m (15.52%) | +22.50 points | −8.20 points |

The expanded Reliance Market southern approach still uses the reported OSM way 311369907 and returns **741.57 m** to the archived Jash Residency endpoint. It remains an approximate approach and verified illumination stays unknown. The UI tests show a mapped trade-off from a real western pair and clear it after the user changes the detour. Existing tests check cancellation and stale response handling.

Two local 198-request runs recorded median **299–305 ms** and p95 **2.17–5.93 s**. The slower run overlapped browser/QA work on the same machine. Two-request smoke checks returned in roughly **0.48–0.64 s** for the sampled pair. These measurements show responsiveness across this test workload, with slower long-path tail results under load. They do not characterize deployment latency.
