"""
Benchmark: mini-redis vs real Redis, official `redis-benchmark` tool se.

    python bench.py                 # default: 100k requests, 50 clients
    python bench.py -n 200000 -c 100

Needs `redis-server` and `redis-benchmark` installed (sudo apt install redis-server).
Output: markdown table jo seedha README mein paste ho sakti hai.
"""

import argparse
import csv
import io
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).parent
TESTS = "set,get,incr"


def wait_port(port: int) -> None:
    for _ in range(100):
        if subprocess.run(["redis-cli", "-p", str(port), "PING"], capture_output=True).stdout.strip() == b"PONG":
            return
        time.sleep(0.05)
    raise RuntimeError(f"server on {port} did not start")


def run_bench(port: int, n: int, c: int, pipeline: int) -> dict:
    out = subprocess.run(["redis-benchmark", "-p", str(port), "-t", TESTS, "-n", str(n), "-c", str(c),
                          "-P", str(pipeline), "--csv"], capture_output=True, text=True, check=True).stdout
    rows = list(csv.reader(io.StringIO(out)))
    header, data = rows[0], rows[1:]
    i_rps, i_p99 = header.index("rps"), header.index("p99_latency_ms")
    return {r[0]: (float(r[i_rps]), float(r[i_p99])) for r in data}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("-n", type=int, default=100_000)
    ap.add_argument("-c", type=int, default=50)
    args = ap.parse_args()
    if not shutil.which("redis-benchmark"):
        sys.exit("redis-benchmark not found: sudo apt install redis-server")

    tmp = Path(tempfile.mkdtemp())
    configs = [
        ("real Redis", ["redis-server", "--port", "6400", "--save", "", "--appendonly", "no"], 6400),
        ("mini-redis", [sys.executable, "-m", "mini_redis", "--port", "6401"], 6401),
        ("mini-redis + uvloop", [sys.executable, "-m", "mini_redis", "--port", "6403", "--uvloop"], 6403),
        ("mini-redis + AOF (everysec)", [sys.executable, "-m", "mini_redis", "--port", "6402",
                                         "--aof", str(tmp / "b.aof")], 6402),
    ]
    results = {}
    for name, cmd, port in configs:
        p = subprocess.Popen(cmd, cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            wait_port(port)
            results[name] = {pl: run_bench(port, args.n, args.c, pl) for pl in (1, 16)}
        finally:
            p.kill()
            p.wait()

    print(f"\n{args.n:,} requests, {args.c} clients\n")
    print("| Server | Pipeline | " + " | ".join(f"{t.upper()} ops/s (p99 ms)" for t in TESTS.split(",")) + " |")
    print("| --- | --- |" + " --- |" * len(TESTS.split(",")))
    for name, by_pl in results.items():
        for pl, res in by_pl.items():
            cells = [f"{res[t.upper()][0]:,.0f} ({res[t.upper()][1]:.2f})" for t in TESTS.split(",")]
            print(f"| {name} | {pl} | " + " | ".join(cells) + " |")
    base = results["real Redis"][1]["SET"][0]
    mine = results["mini-redis"][1]["SET"][0]
    print(f"\nmini-redis SET throughput = {mine / base * 100:.0f}% of real Redis (no pipelining)")


if __name__ == "__main__":
    main()
