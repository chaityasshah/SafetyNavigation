# Evidence-aware walking comparison

The public interface returns a distance baseline and up to two distinct alternatives. All public pilot evidence currently supports abstention on nighttime illumination. The independent main-road and turn preferences are available on the same walks. A supported experimental decision uses the label **Better-supported illumination route**. No output estimates personal security, crime risk or the probability of avoiding harm.

## Using the interface

Construct a WalkingNetwork from a pinned processed snapshot and set its graph-level snapshot_sha256 from that snapshot's manifest. Create an EvidenceIndex with the matching fingerprint. ComparisonEngine(network, evidence, places=..., attribution=...) validates the segment extents and rejects simulated inputs. Call compare(Request(origin, destination, departure, preference=...), Policy(...)). The typed Result exposes payload() for JSON serialization. Coordinates use WGS84 longitude then latitude. The departure needs an offset. The pilot timezone is Asia/Kolkata. An empty evidence index is valid. The older distance-only WalkingNetwork.compare and its CLI remain available.

Set preference to distance, main_road or fewest_turns. The baseline is always first. The preference_route references a displayed walk and illumination_winner is a separate, nullable field. Distances use metres, duration uses minutes, detour uses percent and shares use fractions. POIs are optional. A null mapped_places means no contextual inventory was supplied. An empty collection means no matching features were found within the search radius of that walk in the supplied inventory. Per-place entity IDs refer back to the local entity inventory. Respect the source licences and attribution in the existing enrichment audit before distributing any derived inventory. Requests and responses are in memory. Only the explicit offline research command writes public-landmark benchmarks.

## Evidence schema and timing

EvidenceAssertion carries ID, network fingerprint, indicator, canonical segment ID and metre interval, canonical direction and side, raw value, evidence kind, verification and darkness-review flags, observation and retrieval times, validity interval, scenario, quality, source, lineage, optional licence, source version and parent IDs. Indicators have explicit roles in the registry. Mapped, historical and contextual assertions cannot activate illumination. Missing rows, unknown values and an observed absence remain distinct. Metadata provenance remains in the private input layer. A result returns aggregate observation dates and reasons without private references.

The field adapter validates the survey registry snapshot, reuses the CSV importer, translates reversed section sides and links each observation to its actual intervals. Darkness review is a set of confirmed CSV line numbers for the exact file being imported. Keep it private and repeat review when the file changes. Side-specific assertions on an unresolved walking side give zero support. A local sidewalk interruption never becomes a full-road closure automatically. Access assertions must establish traversal scope, time and verification independently.

Evening is [18:00,22:00), late night is [22:00,02:00). The after-midnight portion uses the actual next date. Split the walking profile at scenario and explicit validity boundaries using estimated walking speed. Compare each interval's estimated passage time with the assertion scenario. Age is assessed once at departure. Daytime imagery, map radiance, POI density and schedules supply zero direct lighting evidence. No operating schedules or staffing have been verified for use in these comparisons.

## Mathematics and evidence gates

Only illumination is enabled. Its policy weight is one. Absent, intermittent and continuous correspond to 0, 0.5 and 1. On each homogeneous interval, eligible direct measurements give coverage C=1. Missing, stale or inapplicable records give C=0. A conflict between eligible observed categories gives C=1 and Q=0. Even two copies of the same observation never accumulate quality. Retain the strongest applicable quality among agreeing rows, with Q = source quality × max(0, 1 − age/horizon). The experimental horizon is 30 days and the field rubric gives clear=1, limited=0.5, otherwise 0.

For normalized condition v, lower mass L=Qv and upper mass U=L+1−Q. Unresolved evidence has Q=L=0 and U=1. The supported score is L/Q when Q>0, otherwise null. Heuristic policy bounds describe the unresolved share. Length-weighted integrals give route coverage, sufficiency and bounds. The supported route score is integral(L)/integral(Q). Integral(C) is measured metres. The longest contiguous insufficient run includes both route ends and crosses mapped edges. Insufficient means Q=0 or Q below 0.5.

Set h=min(100 m, walk length). Prefix sums integrate C, Q, L and insufficient metres at arbitrary metre offsets. For each window compute mean(L), mean(U) and supported L/Q if its whole length qualifies. Exact minima occur at route endpoints, interval boundaries or boundaries shifted backwards by h, because the integrals are linear between those points and a ratio of linear functions is monotone or constant where its denominator is positive. Return separate minima of the lower and upper bounds and the earliest weakest fully supported window. Overlapping windows add no exposure distance. A zero-length request has no scored window.

All candidates entering the comparison must have coverage at least 0.80, mean Q at least 0.70, at least one fully supported window and a longest insufficient run shorter than h. A winner's weakest lower bound must exceed each rival's weakest upper bound by at least 0.05. Its mean lower bound must also be within 0.05 of or above every rival's mean upper bound. Ties, overlapping bounds, objective trade-offs, missing support and search limits return structured reasons. A single feasible displayed walk has no comparative illumination label. Null illumination score and zero illumination score have different meanings.

## Candidate algorithm

1. Snap fixed endpoints within 60 m. Expand the directed graph with keyed edge portions at snaps and access boundaries.
2. Compute the distance baseline. Examine verified closures against the envelope from departure through the latest allowed arrival at the configured speed. Remove affected portions and repeat if the baseline increases. Expiry or a closure beginning inside this envelope causes a conservative time exclusion. Report conflicting applicable access and unresolved scope. The baseline is exact on the resulting eligible graph. This conservative approach can exclude a traversal that a time-dependent pathfinder could pass earlier.
3. Enumerate up to 100 loopless paths in nondecreasing distance order. Stop above 30% detour. For comparison, retain routes with at most 70% exact physical and buffered near-parallel overlap with the baseline, using a 12 m tolerance. Report paths exhausted, detour stop or cap reached. Very similar paths can consume the budget.
4. Integrate evidence and calculate road-class distance share and meaningful turns over the retained pool. Select the robust illumination winner if one exists. For a requested independent preference choose maximum main-road share or minimum turns, breaking ties by distance and enumeration order. Keep the baseline and enforce pairwise distinctness among the displayed alternatives. Global illumination optimality is unknown.
5. Main-road classes default to mapped trunk, primary, secondary and tertiary. Unknown classification makes the share unavailable. A turn is at least 45 degrees at a mapped junction with more than one onward option. It describes a decision on the mapped network. POI display uses a 35 m projected distance from the route to mapped clinic, hospital, pharmacy, police or public facility points. The radius, road classes, angle and speed of 4.5 km/h are configurable. Proximity establishes neither pedestrian access nor attendance.

For an expanded graph with V nodes and E arcs, one distance search costs O((V+E) log V). Each access pass removes at least one portion or terminates. NetworkX's loopless enumeration has worst-case O(K V³) for K paths. Geometry overlap adds spatial-intersection costs. With n homogeneous intervals on a candidate, prefix construction is O(n) and exact window evaluation is O(n log n). Naive per-interval resolution can take quadratic time in the number of assertions overlapping a single physical segment. Dominance checks are O(K²). The bounded search and its measured latency are appropriate for local research. Interactive latency still needs evaluation.

## Worked simulated checks

* On 100 m, 60 m fully observed continuous plus 40 m unknown gives C=Q=0.60, supported score 1, policy bounds [0.60,1], longest unsupported run 40 m and no supported 100 m window.
* A 500 m walk with 400 m continuous and a contiguous 100 m absent has mean 0.80 and weakest window 0. A 550 m alternative with 300 m continuous and 250 m intermittent has mean 0.773 and weakest window 0.50. At full quality the alternative wins despite a 10% detour. With mean tolerance zero the trade-off produces an unranked comparison.
* A 50 m observed unilluminated stretch surrounded by continuous illumination produces weakest means 0, 0.50 and 0.667 for 50, 100 and 150 m windows respectively. These fixtures describe no real street.
* With full, initially clear continuous illumination at one age d, C stays 1 until expiry, Q=1−d/H and bounds are [Q,1]. The 0.70 quality gate passes through d=0.30H, or 2.1, 9 and 18 days for horizons of 7, 30 and 60 days. Under a 30-day horizon day 10 yields Q=0.667 and abstention despite full coverage. At quality gates 0.60 and 0.80 the cutoff becomes 12 and 6 days. Even before cutoff, widening bounds can prevent a robust win. None of the horizons or gates is empirically calibrated.

## Measured pilot replay

The frozen public sample has two Vesu and six Vidyavihar pairs. All eight shortest routes reproduced archived lengths within 0.1 m. The Vidyavihar loader also validates the earlier six shortest paths and five alternative traces against their original criteria. The new candidate cap, detour and near-parallel screen can change which alternatives are displayed. Across the two time modes all 16 requests produced no illumination winner. Three pairs had distinct alternatives and insufficient evidence. Five returned shortest only in each mode. On the displayed routes C=Q=0, score and supported window are null, bounds are [0,1], and the entire distance is unsupported.

| Public pair | Shortest m | Other distance-ordered walks displayed, m | Most main-road share, m and % | Fewest turns, m and turns | Paths examined / retained pool at 30% | Seconds |
|---|---:|---|---|---|---|---:|
| Vesu Ankur | 1054.6 | 1110.4, 1143.9 | 1287.4 / 82.4% | 1054.6 / 2 | 100 / 65 | 3.799 |
| Vesu Florence | 676.9 | — | 676.9 / 55.0% | 676.9 / 4 | 33 / 1 | 1.214 |
| Vidyavihar P1 | 1127.7 | — | 1127.7 / 23.4% | 1127.7 / 3 | 100 / 1 | 4.411 |
| Vidyavihar P2 | 1038.7 | — | 1038.7 / 22.2% | 1038.7 / 4 | 25 / 1 | 0.953 |
| Vidyavihar P3 | 943.6 | 1033.0 | 943.6 / 0% | 1033.0 / 3 | 90 / 2 | 1.030 |
| Vidyavihar P4 | 1271.9 | — | 1271.9 / 38.9% | 1271.9 / 5 | 100 / 1 | 11.208 |
| Vidyavihar P5 | 1176.7 | — | 1176.7 / 22.4% | 1176.7 / 7 | 100 / 1 | 6.461 |
| Vidyavihar P6 | 967.8 | 1087.7 | 1097.4 / 21.9% | 967.8 / 3 | 100 / 93 | 3.940 |

The retained pool includes the baseline and walks distinct from it. Pool alternatives may overlap one another. At detours of 10%, 20% and 30%, Ankur retained 6, 55 and 65 walks, P3 retained 2 throughout and P6 retained 1, 93 and 93. The other five retained one throughout. Florence's archived alternative is 912.2 m, above its approximately 880 m default budget. Five pairs reached the 100-path cap. Zero displayed alternatives at the cap cannot establish geographical uniqueness. Timings are one local run per evening pair after graph loading, including context and geometry serialization in the result object. No network calls, user location histories or field collection were used. On distance baselines the 35 m mapped-assistance counts were 9 for Ankur, 1 for Florence and 0 on the six secondary-pilot routes. The last result describes the cached secondary inventory.

## Reproduction on Windows

From the project root, with the existing cached datasets and locked environment:

~~~powershell
$uv = '.\.tools\uv\bin\uv.exe'
$env:UV_CACHE_DIR = Join-Path (Get-Location) '.uv-cache'
& $uv lock --check --offline
& $uv run --locked --offline --extra online --extra remote-sensing pytest -q
& $uv run --locked --offline --extra online --extra remote-sensing ruff check .
& $uv run --locked --offline --extra online --extra remote-sensing ruff format --check src tests
& $uv run --locked --offline --extra online --extra remote-sensing python -m safetynavigation.routing_replay --output outputs/phase5-public-pairs.json
~~~

Tests with simulated observations live only in the test suite. The replay imports the cached public networks and uses an empty qualifying nighttime evidence index. The eight-pair study measures search behaviour and data gaps. It supplies no independent validation of lighting or personal-security outcomes. The next research milestone should broaden public-pair benchmarks, profile slow path enumeration, and examine whether candidate diversity changes materially with the path cap. Optional Vesu spot checks can assess the illumination rubric independently.
