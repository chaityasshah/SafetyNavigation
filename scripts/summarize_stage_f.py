"""Render Stage F numeric results and two vector charts from local run artifacts."""

import csv
import pstats
from collections import Counter
from pathlib import Path

import numpy as np
from evaluate_stage_f import CAPS, OUT, read

REPORT = Path("docs/stage-f")


def dist(values):
    a = list(values)
    if not a:
        return "—"
    return " / ".join(f"{v:,.2f}" for v in np.percentile(a, [25, 50, 95]))


def report(rows, http, maps, stress):
    lines = [
        "# Stage F numerical results",
        "",
        "Distributions are p25 / median / p95. Feature changes are percentage points.",
        "",
        "| Cap | Offered | Reasons for all non-offers | East | West | Cross |",
        "|---:|---:|---|---:|---:|---:|",
    ]

    def offer(data):
        return f"{sum('extra_m' in r for r in data)}/{len(data)}"

    for cap in CAPS:
        subset = [r for r in rows if r["cap"] == cap]
        rest = Counter(r["context_status"] for r in subset if "extra_m" not in r)
        reasons = ", ".join(f"{k.replace('_', ' ')} {n}" for k, n in sorted(rest.items()))
        sides = [offer([r for r in subset if r["zone"] == z]) for z in ("east", "west", "cross")]
        lines.append(f"| {cap}% | {offer(subset)} | {reasons} | {' | '.join(sides)} |")

    lines += [
        "",
        "| Group | 10% | 20% | 30% | Median fastest mapped venue proximity at 30% |",
        "|---|---:|---:|---:|---:|",
    ]
    for name in ("reserved", "sparse_endpoint", "dense_endpoint", "residential_to_commercial"):
        subset = [r for r in rows if r["group"] == name]
        values = [offer([r for r in subset if r["cap"] == cap]) for cap in CAPS]
        shares = [
            100 * r["fastest_venue"]
            for r in subset
            if r["cap"] == 30 and r["fastest_venue"] is not None
        ]
        lines.append(
            f"| {name.replace('_', ' ')} | {' | '.join(values)} | {np.median(shares):.1f}% |"
        )
    lines += ["", "| Actual fastest walking distance | Pairs | Offered at 30% |", "|---|---:|---:|"]
    for label, low, high in (
        ("under 1.5 km", 0, 1500),
        ("1.5–3.5 km", 1500, 3500),
        ("3.5 km or more", 3500, float("inf")),
    ):
        subset = [r for r in rows if r["cap"] == 30 and low <= r["fastest_m"] < high]
        lines.append(f"| {label} | {len(subset)} | {offer(subset)} |")
    lines += [
        "",
        "| Cap | Extra metres | Extra minutes | Detour % | Main-road change | Venue change |",
        "|---:|---:|---:|---:|---:|---:|",
    ]
    for cap in CAPS:
        subset = [r for r in rows if r["cap"] == cap and "extra_m" in r]
        lines.append(
            f"| {cap}% | "
            + " | ".join(
                dist(r[k] for r in subset)
                for k in ("extra_m", "extra_min", "detour_pct", "road_pp", "venue_pp")
            )
            + " |"
        )
    lines += [
        "",
        "| Cap | Physical overlap % | Geometric overlap % | Road losses | Venue losses |",
        "|---:|---:|---:|---:|---:|",
    ]
    for cap in CAPS:
        subset = [r for r in rows if r["cap"] == cap and "extra_m" in r]
        values = [
            dist(100 * r[k] for r in subset) for k in ("physical_overlap", "geometric_overlap")
        ]
        neg = [sum(r[k] < -0.00001 for r in subset) for k in ("road_pp", "venue_pp")]
        lines.append(f"| {cap}% | {' | '.join(values)} | {neg[0]} | {neg[1]} |")
    lines += [
        "",
        "| Selection-only sensitivity at 30% | Offered / 126 | Same result as live / 126 |",
        "|---|---:|---:|",
    ]
    thirty = [r for r in rows if r["cap"] == 30]
    for variant in thirty[0]["sensitivity"]:
        comparison = [r["sensitivity"][variant] for r in thirty]
        lines.append(
            f"| {variant} | {sum(x['offered'] for x in comparison)} | "
            f"{sum(x['same'] for x in comparison)} |"
        )

    lines += ["", "| Timing workload | n | Milliseconds p25 / median / p95 |", "|---|---:|---:|"]

    def timing(label, data):
        values = list(data)
        lines.append(f"| {label} | {len(values)} | {dist(values)} |")

    timing("Offline comparisons", (r["ms"] for r in rows))
    timing("Candidate phase, including snap and shortest", (r["search_ms"] for r in rows))
    timing(
        "Post-search comparison and serialization preparation",
        (r["ms"] - r["search_ms"] for r in rows),
    )
    timing("Offline long walks ≥3.5 km", (r["ms"] for r in rows if r["fastest_m"] >= 3500))
    timing("Cold process ready", (r["process_ready_ms"] for r in http["cold"]))
    timing("First HTTP after each startup", (r["first"]["ms"] for r in http["cold"]))
    timing("Same HTTP requests repeated just after cold", (r["repeat"]["ms"] for r in http["cold"]))
    timing("Warm serial HTTP", (r["ms"] for r in http["warm"]))
    timing("Warm HTTP for walks ≥3.5 km", (r["ms"] for r in http["warm"] if r["fastest_m"] >= 3500))
    concurrent = []
    for n, rounds in http["concurrent"].items():
        samples = [item for round_results in rounds for item in round_results]
        successful = [s for s in samples if s["status"] == 200]
        timing(f"{n} simultaneous requests, successful HTTP", (s["ms"] for s in successful))
        concurrent.append(
            f"{n} simultaneous requests returned {len(successful)}/{len(samples)} HTTP 200"
        )
    for device in ("desktop", "mobile"):
        timing(f"{device.title()} planner", (r["plannerMs"] for r in maps if r["device"] == device))
        timing(
            f"{device.title()} first rendered streets",
            (r["streetsMs"] for r in maps if r["device"] == device),
        )
    lines += [
        "",
        ". ".join(concurrent) + ".",
        "",
        "| Map cold browser context | Body bytes by street readiness p25 / median / p95 |",
        "|---|---:|",
    ]
    for device in ("desktop", "mobile"):
        lines.append(
            f"| {device} | {dist(r['responseBodyBytes'] for r in maps if r['device'] == device)} |"
        )
    lines += [
        "",
        "| Inventory side | Searchable | Named housing | Venue eligible | Mapped schedule |",
        "|---|---:|---:|---:|---:|",
    ]
    for zone, counts in stress["inventory"].items():
        mapped = counts["hours"].get("mapped_schedule", 0)
        lines.append(
            f"| {zone} | {counts['named']} | {counts['housing']} | {counts['venue']} | {mapped} |"
        )
    lines += [
        "",
        "## Profile samples",
        "",
        "Cumulative function times in seconds overlap where one function calls another.",
        "",
        "| Function | Short | Tail | Partial |",
        "|---|---:|---:|---:|",
    ]
    stats = [pstats.Stats(str(OUT / f"{tag}.prof")) for tag in ("short", "tail", "partial")]
    for label, name in (
        ("A* search", "astar_path"),
        ("Shortest-path search", "_dijkstra_multisource"),
        ("Build partial-snap graph", "_expanded_graph"),
        ("Corridor penalty geometry", "corridor"),
        ("Candidate selection", "diverse_routes"),
        ("Full comparison function", "_evaluate"),
    ):
        times = [sum(v[3] for k, v in s.stats.items() if k[2] == name) for s in stats]
        lines.append(f"| {label} | " + " | ".join(f"{v:.3f}" for v in times) + " |")
    return "\n".join(lines) + "\n"


def chart(rows):
    colours = {"east": "#007f95", "west": "#a54468", "cross": "#596d9d"}
    panels = []
    for title, x, factor, ticks, units, plot in (
        (
            "Contextual alternative availability",
            46,
            7,
            [0, 10, 20, 30, 40, 50],
            "% of pairs",
            [
                (
                    z,
                    str(c),
                    100
                    * sum("extra_m" in r for r in rows if r["cap"] == c and r["zone"] == z)
                    / 42,
                )
                for c in CAPS
                for z in colours
            ],
        ),
        (
            "Warm in-process route latency by distance",
            527,
            0.09,
            [0, 1000, 2000, 3000, 4000],
            "milliseconds",
            [],
        ),
    ):
        items = []
        if not plot:
            for lo, hi, key in (
                (0, 1500, "east"),
                (1500, 3500, "west"),
                (3500, float("inf"), "cross"),
            ):
                values = [r["ms"] for r in rows if lo <= r["fastest_m"] < hi]
                items.extend(
                    (key, label, float(np.percentile(values, q)))
                    for label, q in (("median", 50), ("p95", 95))
                )
            longest = max(v for _, _, v in items)
            step = max(1000, 1000 * int(np.ceil(longest / 4000)))
            ticks = list(range(0, step * 4 + 1, step))
            factor = 350 / ticks[-1]
        else:
            items = plot
            longest = max(v for _, _, v in items)
            top = max(50, 10 * int(np.ceil(longest / 10)))
            ticks = list(range(0, top + 1, 10))
            factor = 350 / top
        panels.append(f'<text x="{x}" y="38" font-weight="bold">{title}</text>')
        panels.append(f'<text x="{x}" y="62" font-size="12">{units}</text>')
        origin = x + 79
        for tick in ticks:
            tx = origin + tick * factor
            panels.append(f'<path d="M{tx:.1f} 76V335" stroke="#d9e0e5"/>')
            panels.append(
                f'<text x="{tx:.1f}" y="354" text-anchor="middle" font-size="11">{tick}</text>'
            )
        for i, (group, label, value) in enumerate(items):
            y = 85 + i * (26 if plot else 38)
            descriptor = (
                f"{label}% {group}" if plot else f"{['short', 'medium', 'long'][i // 2]} {label}"
            )
            panels.append(f'<text x="{x}" y="{y + 11}" font-size="11">{descriptor}</text>')
            panels.append(
                f'<rect x="{origin}" y="{y}" width="{value * factor:.1f}" height="13" rx="2" '
                f'fill="{colours[group]}"/>'
            )
            panels.append(
                f'<text x="{origin + value * factor + 5:.1f}" y="{y + 11}" font-size="11">'
                f"{value:.0f}</text>"
            )
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" width="1010" height="382" viewBox="0 0 1010 382" '
        'role="img" aria-label="Stage F availability and latency charts">\n'
        '<rect width="1010" height="382" fill="#f8fbfc"/>\n'
        '<g font-family="system-ui,sans-serif" fill="#1a2e42">\n'
        + "\n".join(panels)
        + "\n</g>\n</svg>\n"
    )


def main():
    rows = read(OUT / "evaluation.json")["rows"]
    REPORT.mkdir(parents=True, exist_ok=True)
    (REPORT / "NUMERIC_RESULTS.md").write_text(
        report(
            rows, read(OUT / "http.json"), read(OUT / "map.json"), read(OUT / "robustness.json")
        ),
        encoding="utf-8",
    )
    (REPORT / "availability-latency.svg").write_text(chart(rows), encoding="utf-8")
    fields = [
        "id",
        "zone",
        "group",
        "cap",
        "fastest_m",
        "fastest_road",
        "fastest_venue",
        "context_status",
        "examined",
        "comparable",
        "extra_m",
        "extra_min",
        "detour_pct",
        "road_pp",
        "venue_pp",
        "physical_overlap",
        "geometric_overlap",
        "ms",
        "search_ms",
    ]
    with (REPORT / "comparisons.csv").open("w", newline="", encoding="utf-8") as output:
        writer = csv.DictWriter(output, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    main()
