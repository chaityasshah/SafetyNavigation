"""Measure cold start, warm HTTP routing, and two-slot contention on loopback."""

from concurrent.futures import ThreadPoolExecutor
from os import environ
from subprocess import DEVNULL, Popen
from sys import executable
from threading import Barrier
from time import perf_counter, sleep
from urllib.error import URLError

from evaluate_stage_f import AREA, FIXTURE, OUT, STAMP, read, write

from safetynavigation.stage_c_benchmark import request

BASE = "http://127.0.0.1:8016"
HEALTH = "/api/v1/health"
COMPARE = "/api/v1/routes/compare"


def wait_readiness(server):
    until = perf_counter() + 90
    while server.poll() is None and perf_counter() < until:
        try:
            _, health = request(BASE, HEALTH)
            if AREA in health.get("ready_areas", []):
                return health
        except URLError:
            pass
        sleep(0.25)
    raise RuntimeError("Dedicated loopback evaluation server did not start")


def server():
    return Popen(
        [
            executable,
            "-m",
            "uvicorn",
            "safetynavigation.api.app:app",
            "--host",
            "127.0.0.1",
            "--port",
            "8016",
            "--no-access-log",
        ],
        env={**environ, "SAFETYNAV_EXPANDED": "1"},
        stdout=DEVNULL,
        stderr=DEVNULL,
    )


def compare(row, pairs, check=True):
    origin, destination = pairs[row["id"]]["positions"]
    time, body = request(
        BASE,
        COMPARE,
        {
            "area_id": AREA,
            "origin": origin,
            "destination": destination,
            "scenario": "late_night",
            "departure": STAMP,
            "max_detour_pct": row["cap"],
            "automatic_options": True,
        },
    )
    if time["status"] == 200:
        assert abs(body["routes"][0]["distance_m"] - row["fastest_m"]) < 1e-5
        assert list(body["option_labels"]) == row["shown"]
        assert body["illumination_winner"] is None
    elif check:
        raise ValueError(time["status"])
    else:
        assert time["status"] == 503
        assert body["error"]["code"] == "service_busy"
    return {"id": row["id"], "fastest_m": row["fastest_m"], **time}


def concurrent(rows, pairs):
    barrier = Barrier(len(rows))

    def work(row):
        barrier.wait(timeout=10)
        return compare(row, pairs, check=False)

    with ThreadPoolExecutor(len(rows)) as pool:
        return list(pool.map(work, rows))


def main():
    data = read(OUT / "evaluation.json")
    pairs = {r["id"]: r for r in read(FIXTURE)["pairs"]}
    rows = sorted((r for r in data["rows"] if r["cap"] == 30), key=lambda r: r["fastest_m"])
    sample = [rows[round(q * (len(rows) - 1) / 11)] for q in range(12)]
    cold = []
    for target in (sample[1], sample[6], sample[-1]):
        start = perf_counter()
        with server() as worker:
            try:
                ready = wait_readiness(worker)
                ready_ms = 1000 * (perf_counter() - start)
                cold.append(
                    {
                        "process_ready_ms": ready_ms,
                        "asset_s": ready["startup_seconds"],
                        "first": compare(target, pairs),
                        "repeat": compare(target, pairs),
                    }
                )
            finally:
                worker.terminate()
                worker.wait(timeout=20)
    with server() as worker:
        try:
            wait_readiness(worker)
            warm = [compare(row, pairs) for row in sample for _ in range(2)]
            load = {
                str(count): [concurrent(sample[-count:], pairs) for _ in range(4)]
                for count in (2, 4)
            }
        finally:
            worker.terminate()
            worker.wait(timeout=20)
    write(OUT / "http.json", {"cold": cold, "warm": warm, "concurrent": load})


if __name__ == "__main__":
    main()
