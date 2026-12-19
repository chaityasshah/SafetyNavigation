# Stage F numerical results

Distributions are p25 / median / p95. Feature changes are percentage points.

| Cap | Offered | Reasons for all non-offers | East | West | Cross |
|---:|---:|---|---:|---:|---:|
| 10% | 58/126 | no distinct candidate 26, no material improvement 40, outside comparable coverage 2 | 14/42 | 21/42 | 23/42 |
| 20% | 68/126 | no distinct candidate 15, no material improvement 40, outside comparable coverage 3 | 19/42 | 26/42 | 23/42 |
| 30% | 74/126 | no distinct candidate 10, no material improvement 39, outside comparable coverage 3 | 22/42 | 27/42 | 25/42 |

| Group | 10% | 20% | 30% | Median fastest mapped venue proximity at 30% |
|---|---:|---:|---:|---:|
| reserved | 15/36 | 20/36 | 22/36 | 12.5% |
| sparse endpoint | 13/36 | 16/36 | 19/36 | 11.8% |
| dense endpoint | 20/36 | 21/36 | 21/36 | 32.2% |
| residential to commercial | 10/18 | 11/18 | 12/18 | 44.8% |

| Actual fastest walking distance | Pairs | Offered at 30% |
|---|---:|---:|
| under 1.5 km | 31 | 7/31 |
| 1.5–3.5 km | 45 | 26/45 |
| 3.5 km or more | 50 | 41/50 |

| Cap | Extra metres | Extra minutes | Detour % | Main-road change | Venue change |
|---:|---:|---:|---:|---:|---:|
| 10% | 50.42 / 117.96 / 281.10 | 0.67 / 1.57 / 3.75 | 1.98 / 2.85 / 9.48 | 13.20 / 17.35 / 40.58 | 2.80 / 7.54 / 27.66 |
| 20% | 53.75 / 131.43 / 426.02 | 0.72 / 1.75 / 5.68 | 2.13 / 3.04 / 15.32 | 12.25 / 16.96 / 40.69 | 2.20 / 7.24 / 25.06 |
| 30% | 65.92 / 134.77 / 743.56 | 0.88 / 1.80 / 9.91 | 2.28 / 3.24 / 23.69 | 11.85 / 16.96 / 41.20 | 2.42 / 7.09 / 25.28 |

| Cap | Physical overlap % | Geometric overlap % | Road losses | Venue losses |
|---:|---:|---:|---:|---:|
| 10% | 32.50 / 46.39 / 66.72 | 39.96 / 54.07 / 69.13 | 4 | 9 |
| 20% | 29.97 / 42.88 / 66.28 | 35.46 / 49.94 / 68.66 | 6 | 12 |
| 30% | 27.26 / 41.12 / 66.04 | 33.89 / 46.23 / 68.28 | 7 | 13 |

| Selection-only sensitivity at 30% | Offered / 126 | Same result as live / 126 |
|---|---:|---:|
| 20m/10pp | 68 | 110 |
| 35m/5pp | 85 | 99 |
| 35m/10pp | 74 | 126 |
| 35m/15pp | 62 | 101 |
| 50m/10pp | 75 | 115 |

| Timing workload | n | Milliseconds p25 / median / p95 |
|---|---:|---:|
| Offline comparisons | 378 | 275.81 / 804.66 / 4,005.19 |
| Candidate phase, including snap and shortest | 378 | 250.60 / 710.91 / 3,858.68 |
| Post-search comparison and serialization preparation | 378 | 19.72 / 61.04 / 381.27 |
| Offline long walks ≥3.5 km | 150 | 1,609.52 / 2,381.92 / 7,320.05 |
| Cold process ready | 3 | 30,426.29 / 35,370.17 / 35,833.76 |
| First HTTP after each startup | 3 | 1,018.93 / 1,733.59 / 4,656.66 |
| Same HTTP requests repeated just after cold | 3 | 1,136.67 / 2,076.56 / 4,640.48 |
| Warm serial HTTP | 24 | 352.38 / 978.34 / 3,894.23 |
| Warm HTTP for walks ≥3.5 km | 10 | 2,080.76 / 3,496.67 / 4,087.09 |
| 2 simultaneous requests, successful HTTP | 8 | 10,030.41 / 10,630.90 / 11,120.29 |
| 4 simultaneous requests, successful HTTP | 8 | 10,111.70 / 10,450.12 / 13,750.96 |
| Desktop planner | 5 | 615.00 / 630.00 / 2,395.80 |
| Desktop first rendered streets | 5 | 5,979.00 / 6,448.00 / 12,188.40 |
| Mobile planner | 5 | 559.00 / 687.00 / 1,213.20 |
| Mobile first rendered streets | 5 | 2,774.00 / 2,817.00 / 23,579.80 |

2 simultaneous requests returned 8/8 HTTP 200. 4 simultaneous requests returned 8/16 HTTP 200.

| Map cold browser context | Body bytes by street readiness p25 / median / p95 |
|---|---:|
| desktop | 558,232.00 / 558,232.00 / 558,232.00 |
| mobile | 514,937.00 / 514,937.00 / 514,937.00 |

| Inventory side | Searchable | Named housing | Venue eligible | Mapped schedule |
|---|---:|---:|---:|---:|
| west | 889 | 25 | 581 | 11 |
| east | 4594 | 248 | 2494 | 60 |

## Profile samples

Cumulative function times in seconds overlap where one function calls another.

| Function | Short | Tail | Partial |
|---|---:|---:|---:|
| A* search | 0.110 | 1.846 | 0.152 |
| Shortest-path search | 0.004 | 0.304 | 0.007 |
| Build partial-snap graph | 0.000 | 0.000 | 1.863 |
| Corridor penalty geometry | 0.013 | 0.119 | 0.012 |
| Candidate selection | 0.146 | 2.194 | 0.176 |
| Full comparison function | 0.186 | 2.870 | 2.148 |
