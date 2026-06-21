"""Load benchmark for the typeahead system (stdlib only, no extra installs).

Measures:
  - /suggest latency (p50/p95/p99) under a realistic prefix mix
  - cache hit rate
  - batch write-reduction (searches received vs actual DB writes)

Run the stack first (docker compose up --build), then on the host:
    python bench/benchmark.py
    BASE=http://localhost:8000 N=15000 SEARCHES=8000 python bench/benchmark.py
"""
from __future__ import annotations

import json
import os
import random
import time
import urllib.request

BASE = os.getenv("BASE", "http://localhost:8000")
N = int(os.getenv("N", 15000))
SEARCHES = int(os.getenv("SEARCHES", 8000))

rng = random.Random(7)
LETTERS = "abcdefghijklmnopqrstuvwxyz"
SEEDS = [
    "a", "ap", "app", "appl", "sa", "sam", "sams", "nik", "nike", "java",
    "best", "che", "how", "phon", "lap", "lapt", "head", "sony", "lg", "dell",
    "python", "react", "docker", "b", "c", "p", "s", "n", "whir", "gucci",
]


def pick_prefix() -> str:
    if rng.random() < 0.8:
        return rng.choice(SEEDS)
    return "".join(rng.choice(LETTERS) for _ in range(rng.randint(1, 3)))


def get_json(path: str):
    with urllib.request.urlopen(BASE + path, timeout=10) as r:
        return json.load(r)


def post_search(query: str):
    data = json.dumps({"query": query}).encode()
    req = urllib.request.Request(
        BASE + "/search", data=data, headers={"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.load(r)


def pct(sorted_list, p):
    return sorted_list[min(len(sorted_list) - 1, int(p / 100 * len(sorted_list)))]


def main() -> None:
    print(f"Benchmark against {BASE}")
    print(f"  {N} /suggest requests, {SEARCHES} /search submissions\n")
    get_json("/healthz")

    # ---- suggest latency + cache behaviour ----
    latencies = []
    hit = miss = 0
    t0 = time.time()
    for _ in range(N):
        p = pick_prefix()
        s = time.perf_counter()
        r = get_json(f"/suggest?q={urllib.request.quote(p)}")
        latencies.append((time.perf_counter() - s) * 1000)
        if r.get("source") == "HIT":
            hit += 1
        elif r.get("source") == "MISS":
            miss += 1
    wall = time.time() - t0
    latencies.sort()

    print("--- /suggest latency (client-observed, incl. HTTP) ---")
    print(f"  requests   : {N}")
    print(f"  throughput : {N / wall:.0f} req/s")
    print(f"  p50        : {pct(latencies, 50):.3f} ms")
    print(f"  p95        : {pct(latencies, 95):.3f} ms")
    print(f"  p99        : {pct(latencies, 99):.3f} ms")
    print(f"  max        : {latencies[-1]:.3f} ms")
    tot = hit + miss
    print(f"  cache      : {hit} hits / {miss} misses = {100 * hit / tot:.1f}% hit rate\n")

    # ---- batch write reduction ----
    hot = SEEDS + ["java tutorial", "best laptop", "nike shoes", "apple phone"]
    for _ in range(SEARCHES):
        post_search(rng.choice(hot))
    time.sleep(2.5)  # let the final time-based flush happen

    after = get_json("/metrics")
    b = after["batch"]
    print("--- batch write reduction ---")
    print(f"  searches received : {b['searchesReceived']}")
    print(f"  batched flushes   : {b['flushes']}")
    print(f"  row-writes done   : {b['queriesFlushed']}")
    print(f"  writes avoided    : {b['writesAvoided']}")
    print(f"  reduction factor  : {b['reductionFactor']}x  (searches per row-write)\n")

    print("--- server-side cache (cumulative) ---")
    print(f"  hit rate          : {after['cache']['hitRate'] * 100:.1f}%")
    print(f"  store reads (miss) : {after['store']['store_reads']}")
    pernode = after["cache"]["perNode"]
    print("  per-node keys     : " + "  ".join(f"{k}:{v.get('keys')}" for k, v in pernode.items()))
    print(f"\n--- server-side /suggest latency tracker ---\n  {after['suggestLatencyMs']}")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # noqa: BLE001
        print(f"Benchmark failed: {e}")
        print("Is the stack running?  ->  docker compose up --build")
        raise SystemExit(1)
