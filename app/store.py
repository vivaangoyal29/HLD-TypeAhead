"""Primary store backed by PostgreSQL.

Postgres is the system of record for query counts and the prefix index:
  - table `queries(query PK, count, recent_score, last_seen)`
  - a `text_pattern_ops` B-tree index on `query` turns `query LIKE 'app%'` into
    an index range scan -> fast prefix lookups (this IS the "prefix index").
  - a `last_seen` index bounds the trending scan to recently-active rows.

The read path (`suggest`) is only hit on a cache MISS; the Redis layer in front
absorbs the hot prefixes. Writes arrive as aggregated batches and are applied as
a single multi-row UPSERT, with the recency decay computed inside the statement.
"""
from __future__ import annotations

import asyncio
import csv
import os
import time

import asyncpg

from . import config, trending


def _now() -> float:
    return time.time()


def _prefix_upper_bound(prefix: str) -> str:
    """Smallest string strictly greater than every string starting with `prefix`.

    Used to turn a prefix match into a half-open range `[prefix, upper)` so the
    query can be an index range scan: increment the last character's codepoint.
    e.g. "app" -> "apq", "az" -> "a{". Our queries are ASCII, so this is safe.
    """
    return prefix[:-1] + chr(ord(prefix[-1]) + 1)


class PostgresStore:
    def __init__(self) -> None:
        self.pool: asyncpg.Pool | None = None
        self.metrics = {
            "store_reads": 0,     # suggestion lookups that fell through to the DB (cache misses)
            "writes": 0,          # batched write operations (flushes)
            "queries_written": 0, # distinct query rows upserted across all writes
            "rows_loaded": 0,
        }

    # ---- lifecycle ----

    async def connect(self) -> None:
        # Postgres may not be ready the instant the app starts (compose timing).
        last_err: Exception | None = None
        for attempt in range(30):
            try:
                self.pool = await asyncpg.create_pool(
                    dsn=config.DATABASE_URL, min_size=2, max_size=10
                )
                break
            except Exception as e:  # noqa: BLE001
                last_err = e
                print(f"[store] waiting for postgres... ({attempt + 1}/30)")
                await asyncio.sleep(1.0)
        if self.pool is None:
            raise RuntimeError(f"could not connect to postgres: {last_err}")

        await self._ensure_schema()
        await self._load_dataset_if_empty()

    async def close(self) -> None:
        if self.pool:
            await self.pool.close()

    async def _ensure_schema(self) -> None:
        assert self.pool
        async with self.pool.acquire() as conn:
            await conn.execute(
                """
                CREATE TABLE IF NOT EXISTS queries (
                    query        TEXT PRIMARY KEY,
                    count        BIGINT NOT NULL DEFAULT 0,
                    recent_score DOUBLE PRECISION NOT NULL DEFAULT 0,
                    last_seen    DOUBLE PRECISION NOT NULL DEFAULT 0
                );
                -- prefix index: a C-collation B-tree so a half-open range
                -- [prefix, upper) is served as an index range scan (works even
                -- with bound parameters, unlike a parameterized LIKE 'x%').
                CREATE INDEX IF NOT EXISTS idx_queries_prefix
                    ON queries (query COLLATE "C");
                -- bounds the trending scan to recently-active rows
                CREATE INDEX IF NOT EXISTS idx_queries_last_seen
                    ON queries (last_seen);
                """
            )

    async def _load_dataset_if_empty(self) -> None:
        assert self.pool
        async with self.pool.acquire() as conn:
            n = await conn.fetchval("SELECT count(*) FROM queries")
            if n and n > 0:
                print(f"[store] queries table already has {n:,} rows; skipping load")
                self.metrics["rows_loaded"] = n
                return

            if not os.path.exists(config.DATASET_CSV):
                raise FileNotFoundError(
                    f"Dataset not found at {config.DATASET_CSV}. Produce it first on the host:\n"
                    f"    python scripts/load_wikipedia_dataset.py\n"
                    f"(it is mounted into the container via docker-compose.yml)."
                )

            t0 = time.time()

            def records():
                with open(config.DATASET_CSV, newline="", encoding="utf-8") as f:
                    reader = csv.reader(f)
                    header = next(reader, None)
                    for row in reader:
                        if len(row) < 2:
                            continue
                        q = row[0].strip().lower()
                        try:
                            c = int(row[1])
                        except ValueError:
                            continue
                        if q:
                            yield (q, c, 0.0, 0.0)

            count = await conn.copy_records_to_table(
                "queries",
                records=records(),
                columns=["query", "count", "recent_score", "last_seen"],
            )
            loaded = await conn.fetchval("SELECT count(*) FROM queries")
            self.metrics["rows_loaded"] = loaded
            print(f"[store] loaded {loaded:,} queries from CSV in {time.time() - t0:.1f}s ({count})")

    # ---- reads ----

    async def suggest(self, prefix: str, mode: str = "basic", now: float | None = None,
                      limit: int = config.MAX_SUGGESTIONS) -> list[dict]:
        assert self.pool
        now = now if now is not None else _now()
        p = (prefix or "").lower().strip()
        if not p:
            return []
        self.metrics["store_reads"] += 1
        lo, hi = p, _prefix_upper_bound(p)

        async with self.pool.acquire() as conn:
            if mode == "trending":
                rows = await conn.fetch(
                    """
                    SELECT query, count, recent_score, last_seen
                    FROM queries
                    WHERE query COLLATE "C" >= $1 AND query COLLATE "C" < $2
                    ORDER BY count DESC
                    LIMIT $3
                    """,
                    lo, hi, config.RERANK_POOL,
                )
                scored = [
                    {
                        "query": r["query"],
                        "count": r["count"],
                        "score": trending.recency_score(
                            r["count"], r["recent_score"], r["last_seen"], now
                        ),
                    }
                    for r in rows
                ]
                scored.sort(key=lambda x: (x["score"], x["count"]), reverse=True)
                return scored[:limit]

            # basic: rank purely by all-time count, done in SQL
            rows = await conn.fetch(
                """
                SELECT query, count
                FROM queries
                WHERE query COLLATE "C" >= $1 AND query COLLATE "C" < $2
                ORDER BY count DESC
                LIMIT $3
                """,
                lo, hi, limit,
            )
            return [{"query": r["query"], "count": r["count"], "score": r["count"]} for r in rows]

    async def trending(self, now: float | None = None, limit: int = config.TRENDING_SIZE) -> list[dict]:
        assert self.pool
        now = now if now is not None else _now()
        cutoff = now - config.TRENDING_WINDOW_SECONDS
        async with self.pool.acquire() as conn:
            # Decayed recent score computed in SQL; the last_seen filter keeps the
            # scan bounded to recently-active rows.
            rows = await conn.fetch(
                """
                SELECT query, count, recent_score, last_seen,
                       recent_score * exp(-$1::double precision * ($2::double precision - last_seen)) AS recent
                FROM queries
                WHERE last_seen > $3::double precision
                ORDER BY recent DESC
                LIMIT $4::int
                """,
                trending.LAMBDA, now, cutoff, limit,
            )
        out = []
        for r in rows:
            if r["recent"] is None or r["recent"] <= 1e-6:
                continue
            out.append({
                "query": r["query"],
                "count": r["count"],
                "recent": float(r["recent"]),
                "score": r["count"] + config.RECENCY_WEIGHT * float(r["recent"]),
            })
        return out

    # ---- writes ----

    async def flush(self, aggregated: dict[str, int], now: float | None = None) -> list[str]:
        """Apply one batched write as a single multi-row UPSERT.

        Recency decay happens inside the statement: existing rows have their
        stored recent_score decayed from their last_seen to `now` before the new
        activity is added. Returns the affected query list (for cache invalidation).
        """
        assert self.pool
        if not aggregated:
            return []
        now = now if now is not None else _now()
        queries = list(aggregated.keys())
        deltas = [aggregated[q] for q in queries]

        async with self.pool.acquire() as conn:
            await conn.execute(
                """
                INSERT INTO queries (query, count, recent_score, last_seen)
                SELECT q, d, d::double precision, $3::double precision
                FROM unnest($1::text[], $2::bigint[]) AS t(q, d)
                ON CONFLICT (query) DO UPDATE SET
                    count        = queries.count + EXCLUDED.count,
                    recent_score = queries.recent_score
                                     * exp(-$4::double precision * ($3::double precision - queries.last_seen))
                                   + EXCLUDED.recent_score,
                    last_seen    = EXCLUDED.last_seen
                """,
                queries, deltas, now, trending.LAMBDA,
            )

        self.metrics["writes"] += 1
        self.metrics["queries_written"] += len(queries)
        return queries

    async def size(self) -> int:
        assert self.pool
        async with self.pool.acquire() as conn:
            return await conn.fetchval("SELECT count(*) FROM queries")
