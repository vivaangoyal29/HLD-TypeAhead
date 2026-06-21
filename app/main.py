"""FastAPI application: wires the data system together and exposes the API.

  GET /suggest  -> Redis cache (consistent-hash routed)
                     HIT  -> return cached list
                     MISS -> Postgres prefix query -> cache.set -> return
  POST /search  -> batch writer buffer (aggregate) -> periodic flush
                     -> Postgres UPSERT -> invalidate affected cache prefixes
"""
from __future__ import annotations

import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Query
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import config
from .batch import BatchWriter
from .cache import RedisCacheCluster
from .store import PostgresStore


class LatencyTracker:
    """Keeps recent samples for p50/p95/p99 reporting."""

    def __init__(self, max_samples: int = 5000) -> None:
        self.samples: list[float] = []
        self.max = max_samples

    def add(self, ms: float) -> None:
        self.samples.append(ms)
        if len(self.samples) > self.max:
            self.samples.pop(0)

    def percentiles(self) -> dict:
        if not self.samples:
            return {"count": 0}
        s = sorted(self.samples)
        def at(p: float) -> float:
            return s[min(len(s) - 1, int(p / 100 * len(s)))]
        return {
            "count": len(s),
            "p50": round(at(50), 3),
            "p95": round(at(95), 3),
            "p99": round(at(99), 3),
            "max": round(s[-1], 3),
        }


store = PostgresStore()
cache = RedisCacheCluster()
suggest_latency = LatencyTracker()


async def _flush_fn(aggregated: dict, now: float) -> None:
    affected = await store.flush(aggregated, now)
    for q in affected:
        await cache.invalidate_query_prefixes(q)


batch = BatchWriter(_flush_fn)


@asynccontextmanager
async def lifespan(app: FastAPI):
    await store.connect()
    await cache.connect()
    batch.start()
    n = await store.size()
    print(f"\n  Search Typeahead ready | {n:,} queries | "
          f"cache nodes: {cache.ring.node_ids()} | "
          f"flush: {config.FLUSH_INTERVAL_SECONDS}s / {config.BATCH_SIZE}\n")
    try:
        yield
    finally:
        await batch.stop()
        await cache.close()
        await store.close()


app = FastAPI(title="Search Typeahead", lifespan=lifespan)


class SearchBody(BaseModel):
    query: str | None = None


@app.get("/suggest")
async def suggest(q: str = Query(default=""), mode: str = Query(default="basic")):
    t0 = time.perf_counter()
    mode = "trending" if mode == "trending" else "basic"
    norm = (q or "").lower().strip()
    if not norm:
        return {"query": q, "mode": mode, "source": "BYPASS", "node": None, "suggestions": []}

    key = RedisCacheCluster.key(norm, mode)
    node_id, cached = await cache.get(key)
    if cached is not None:
        suggestions, source = cached, "HIT"
    else:
        suggestions = await store.suggest(norm, mode=mode)
        await cache.set(key, suggestions)
        source = "MISS"

    took_ms = (time.perf_counter() - t0) * 1000
    suggest_latency.add(took_ms)
    return {
        "query": q, "mode": mode, "source": source, "node": node_id,
        "tookMs": round(took_ms, 3), "suggestions": suggestions,
    }


@app.post("/search")
async def search(body: SearchBody | None = None, q: str = Query(default="")):
    query = (body.query if body and body.query else q) or ""
    norm = query.lower().strip()
    if not norm:
        return JSONResponse(status_code=400, content={"message": "query is required"})
    await batch.record(norm)  # buffered + aggregated; flushed asynchronously
    return {"message": "Searched", "query": norm}


@app.get("/trending")
async def trending():
    return {"trending": await store.trending(time.time())}


@app.get("/cache/debug")
async def cache_debug(prefix: str = Query(default=""), mode: str = Query(default="basic")):
    mode = "trending" if mode == "trending" else "basic"
    return await cache.debug(prefix, mode)


@app.get("/metrics")
async def metrics():
    return {
        "dataset": {"queries": await store.size()},
        "suggestLatencyMs": suggest_latency.percentiles(),
        "cache": await cache.node_stats(),
        "store": store.metrics,
        "batch": batch.write_reduction(),
        "config": {
            "cacheNodes": cache.ring.node_ids(),
            "cacheTtlSeconds": config.CACHE_TTL_SECONDS,
            "batchSize": config.BATCH_SIZE,
            "flushIntervalSeconds": config.FLUSH_INTERVAL_SECONDS,
            "recencyHalfLifeSeconds": config.RECENCY_HALF_LIFE_SECONDS,
            "recencyWeight": config.RECENCY_WEIGHT,
        },
    }


@app.post("/admin/flush")
async def admin_flush():
    return await batch.flush("manual")


@app.get("/healthz")
async def healthz():
    return {"ok": True, "queries": await store.size()}


# Serve the frontend (public/) at the root. Mounted last so the API routes above
# take precedence.
app.mount("/", StaticFiles(directory="public", html=True), name="static")
