"""Batch writer.

Instead of writing to Postgres on every /search, submissions are buffered and
aggregated in memory, then flushed as a single batched UPSERT either:
  - periodically (every FLUSH_INTERVAL_SECONDS), or
  - when the buffer reaches BATCH_SIZE distinct queries.

Aggregation is the key win: 1,000 searches for "iphone" in a window collapse into
one (iphone, +1000) row-write instead of 1,000 writes.

Failure trade-off: the buffer is in memory, so a crash between flushes loses at
most FLUSH_INTERVAL_SECONDS of un-flushed searches. Committed batches are durable
in Postgres. We trade a small, bounded durability window for a large reduction in
write amplification; a write-through-per-search design would remove the window but
defeat batching. The app also flushes on graceful shutdown.
"""
from __future__ import annotations

import asyncio
import time
from typing import Awaitable, Callable

from . import config

FlushFn = Callable[[dict, float], Awaitable]


class BatchWriter:
    def __init__(self, flush_fn: FlushFn) -> None:
        self.flush_fn = flush_fn
        self.buffer: dict[str, int] = {}
        self._task: asyncio.Task | None = None
        self._lock = asyncio.Lock()
        self._stop = asyncio.Event()
        self.metrics = {
            "searches_received": 0,
            "flushes": 0,
            "queries_flushed": 0,
            "max_buffer_size": 0,
        }

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        self._stop.set()
        if self._task:
            await self._task
        await self.flush(reason="shutdown")

    async def _run(self) -> None:
        while not self._stop.is_set():
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=config.FLUSH_INTERVAL_SECONDS)
            except asyncio.TimeoutError:
                pass
            await self.flush(reason="interval")

    async def record(self, query: str, weight: int = 1) -> None:
        q = (query or "").lower().strip()
        if not q:
            return
        size = 0
        async with self._lock:
            self.buffer[q] = self.buffer.get(q, 0) + weight
            self.metrics["searches_received"] += weight
            self.metrics["max_buffer_size"] = max(self.metrics["max_buffer_size"], len(self.buffer))
            size = len(self.buffer)
        if size >= config.BATCH_SIZE:
            await self.flush(reason="size")

    async def flush(self, reason: str = "manual") -> dict:
        async with self._lock:
            if not self.buffer:
                return {"flushed": 0, "reason": reason}
            batch = self.buffer
            self.buffer = {}
        now = time.time()
        distinct = len(batch)
        await self.flush_fn(batch, now)
        self.metrics["flushes"] += 1
        self.metrics["queries_flushed"] += distinct
        return {"flushed": distinct, "reason": reason}

    def write_reduction(self) -> dict:
        m = self.metrics
        qf = m["queries_flushed"]
        return {
            "searchesReceived": m["searches_received"],
            "flushes": m["flushes"],
            "queriesFlushed": qf,
            "writesAvoided": max(0, m["searches_received"] - qf),
            "reductionFactor": round(m["searches_received"] / qf, 2) if qf else 0,
            "bufferPending": len(self.buffer),
        }
