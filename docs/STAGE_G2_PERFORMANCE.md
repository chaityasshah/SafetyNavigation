# Stage G2 performance verification

The frozen 5,483-location inventory and 126 Stage F test pairs remained fixed. All 378 comparisons reproduced the archived shortest distances, candidate IDs and order, contextual decisions, displayed options, search counts, and sensitivity outputs. The replay independently checks traversed-edge distance and feature measurements. The 10-point improvement gate, detour and overlap screens, Pareto selection and verified illumination abstention remain in effect.

## Implemented

- Keep the NetworkX shortest-distance baseline. Weighted discovery uses an indexed A* traversal graph with the same neighbour order, arithmetic and first-discovered tie handling. The loaded unsplit snapshot shares an immutable adjacency index. Endpoint splits still use a private graph, and restricted discovery uses the existing fallback.
- Cache projected destination estimates and repeated corridor searches within each comparison. Keep every original logical attempt in the search budget and leave all three mapped probes active. Batch corridor intersections and skip an unnecessary overlap intersection when the first geometry test already rules out rejection.
- Serve at most two comparisons concurrently by default and admit up to two more to a bounded in-memory wait queue. Additional requests receive the existing busy response. One-slot configurations keep immediate rejection unless a pending slot is configured. The API keeps comparison endpoints and paths in memory for the request lifetime.
- Request the first fitted expanded viewport while MapLibre is still initializing. Keep movement debounce and abort obsolete viewport requests. The expanded viewport, labels, sources, layer controls, and route styling use the existing data and rules.

## Measurements

The routing run reused Stage F’s 24 warm serial requests and four bursts at each concurrency level with a dedicated loopback Uvicorn process. Times are seconds. p95 uses linear interpolation. Burst latencies include queue time and describe successful responses.

| Workload | Samples | Stage F median / p95 | Stage G2 median / p95 |
|---|---:|---:|---:|
| Frozen offline replay | 378 | 0.805 / 4.005 | 0.277 / 1.367 |
| Offline search, including snap and shortest | 378 | 0.711 / 3.859 | 0.225 / 1.220 |
| Cold HTTP process readiness | 3 | 35.370 / 35.834 | 14.802 / 15.746 |
| First HTTP comparison after startup | 3 | 1.734 / 4.657 | 0.638 / 1.190 |
| Warm serial HTTP | 24 | 0.978 / 3.894 | 0.279 / 1.708 |
| Warm serial HTTP, walks of 3.5 km or more | 10 | 3.497 / 4.087 | 1.583 / 1.715 |
| Two simultaneous long comparisons | 8 | 10.631 / 11.120 | 2.771 / 3.242 |
| Four simultaneous long comparisons | 16 offered | 10.450 / 13.751 | 4.856 / 6.977 |
| Desktop planner | 5 | 0.630 / 2.396 | 0.446 / 0.609 |
| Desktop first streets | 5 | 6.448 / 12.188 | 4.133 / 5.751 |
| Mobile-sized first streets | 5 | 2.817 / 23.580 | 1.695 / 1.785 |

Two-way bursts returned 8/8 successful responses in both runs. Four-way bursts improved from 8/16 to 16/16 successful responses. With a two-slot worker, queued work still has a substantial effect on four-way tail latency. Cold startup varies with machine and filesystem state.

First-street response bodies totalled 558,264 bytes on desktop and 514,969 bytes at mobile size across 13 requests each, 32 bytes above each corresponding Stage F sample. The app transfers essentially the same data sooner. Desktop still exceeds the 3-second target in the software-WebGL benchmark. The existing lazy MapLibre vendor chunk is 1,054 kB minified and 285 kB gzip. Vite still reports its chunk-size warning.

For the same short profile (F122), logical search attempts were preserved while actual weighted searches fell from 26 to 15. Their cumulative profiled time fell from 110 ms to 25 ms. In the new slow-sample profile, indexed weighted searches used 1.77 s cumulatively in a 3.40 s profiled comparison. That route needed all 26 weighted searches. Private partial-snap graphs still have per-request construction cost. Profiling overhead and different tail sample IDs make the individual profile timings unsuitable for direct before-and-after comparisons.

## Reproduce locally

Run from the active repository in PowerShell. The Stage F artifacts stay in their original directory.

```powershell
@'
from pathlib import Path
import sys
from scripts import evaluate_stage_f as evaluator
evaluator.OUT = Path("outputs/stage-g2")
sys.argv = ["evaluate_stage_f.py", "--evaluate"]
evaluator.main()
'@ | .\.venv\Scripts\python.exe -u -
```

```powershell
@'
from pathlib import Path
import sys
sys.path.insert(0, "scripts")
import benchmark_stage_f as benchmark
benchmark.OUT = Path("outputs/stage-g2")
benchmark.main()
'@ | .\.venv\Scripts\python.exe -u -
```

Run the backend and preview from separate shells. With both ready, run the browser benchmark in a third shell.

```powershell
$env:SAFETYNAV_EXPANDED = '1'
.\.venv\Scripts\python.exe -m uvicorn safetynavigation.api.app:app --host 127.0.0.1 --port 8020 --no-access-log
```

```powershell
$env:SAFETYNAV_API = 'http://127.0.0.1:8020'
npm.cmd --prefix frontend run build
npm.cmd --prefix frontend run preview -- --port 4200 --strictPort
```

```powershell
$env:SAFETYNAV_WEB = 'http://127.0.0.1:4200'
$env:SAFETYNAV_MAP_BENCHMARK_STAGE = 'stage-g2'
node frontend/scripts/stage-f-map.mjs
```

Raw timing samples, profiles and replay results are local in the ignored `outputs/stage-g2` directory. The browser benchmark uses five fresh Edge contexts each for 1440 × 900 and 390 × 844, with software WebGL and external requests blocked.
