# Architecture & Design

This explains every major design choice and its trade-offs — the material to be
able to defend in the viva.

The system is a small distributed application: a **FastAPI** app server, a
**PostgreSQL** primary store, and **three Redis** cache nodes, all orchestrated by
**Docker Compose**. Each is a separate container; the app routes cache traffic
across the Redis nodes using consistent hashing.

---

## 1. Two hot paths

- **Read (`GET /suggest`)** — must be very low latency. Served from the Redis
  cache (consistent-hash routed); on a miss it falls through to a Postgres prefix
  query and the result is cached.
- **Write (`POST /search`)** — must absorb high volume. Buffered and aggregated
  in the app, then flushed to Postgres as one batched UPSERT.

---

## 2. Why these components

- **Why Docker Compose?** The system genuinely has 5 processes (app + Postgres +
  3 Redis). Running those by hand locally is painful and error-prone; Compose
  brings them all up with one command, on one network, with the right
  dependencies and config. This is exactly the "distributed cache across multiple
  nodes" the assignment asks for, made real instead of simulated.
- **Why Postgres for the store?** Query counts are the durable system of record.
  A relational table with a B-tree gives us (a) durable counts, (b) a real prefix
  index, and (c) atomic batched UPSERTs — and it gives honest DB read/write
  counts to report.
- **Why Redis (×4) for the cache?** Redis is the standard low-latency cache:
  in-memory, with built-in TTL expiry and LRU eviction. Four independent nodes
  make the cache a *distributed* tier, which is the point of the consistent-hash
  requirement.
- **Why FastAPI?** Async I/O fits a service that mostly waits on Redis/Postgres;
  little boilerplate; easy to read and defend line-by-line.

---

## 3. Dataset

- Format: CSV `query,count`, ≥ 100,000 rows. The generator
  ([`scripts/generate_dataset.py`](../scripts/generate_dataset.py)) produces
  **120,000** unique queries from brands × categories × modifiers + informational
  templates.
- **Counts follow a Zipf (power-law) distribution** — `count(rank) ≈ BASE /
  rank^1.05` with ±25% jitter. This mirrors real search logs (a few head queries,
  a long tail) and is what makes caching effective: popular prefixes dominate
  traffic, so hit rates are high.
- A fixed PRNG seed makes it reproducible. It's generated at Docker build time so
  the image is self-contained. To use a **real** dataset, replace
  `data/dataset.csv` (header `query,count`); aggregate duplicates if it lacks
  counts.

---

## 4. Primary store (PostgreSQL)

[`app/store.py`](../app/store.py)

Table:
```sql
queries(query TEXT PRIMARY KEY, count BIGINT, recent_score DOUBLE PRECISION, last_seen DOUBLE PRECISION)
```

### Prefix index — the key design choice
Suggestions need "queries starting with `<prefix>`, ranked". We turn a prefix
match into a **half-open range** `[prefix, prefix⁺)` where `prefix⁺` is the prefix
with its last character incremented (`app` → `apq`). Then:

```sql
WHERE query COLLATE "C" >= 'app' AND query COLLATE "C" < 'apq'
ORDER BY count DESC LIMIT 10
```

- The index is `CREATE INDEX ... ON queries (query COLLATE "C")`. The **C
  collation** means byte-order comparison, so the range is a clean index scan.
- **Why a range instead of `LIKE 'app%'`?** A *parameterized* `LIKE $1` usually
  can't use the index — Postgres can't prove at plan time that the bound
  parameter is a left-anchored prefix, so it falls back to a sequential scan. The
  explicit range with a C-collation index is index-friendly **even with bound
  parameters**, which is what asyncpg uses. (This is the kind of subtlety the
  viva may probe.)
- For short prefixes the range still matches many rows; the `ORDER BY count DESC
  LIMIT 10` top-N sort handles that, and the Redis cache absorbs repeats.
- Alternative considered: an **in-memory trie** in the app. Lower miss latency,
  but it isn't durable, must be rebuilt on restart, and doesn't survive across
  multiple app replicas. Postgres + cache is the more honest distributed design;
  the trie is a possible miss-latency optimization noted for completeness.

### Batched UPSERT with in-SQL recency decay
A flush applies an aggregated `{query: delta}` map as **one statement** using
`unnest` arrays:

```sql
INSERT INTO queries (query, count, recent_score, last_seen)
SELECT q, d, d, :now FROM unnest(:queries, :deltas) AS t(q, d)
ON CONFLICT (query) DO UPDATE SET
  count        = queries.count + EXCLUDED.count,
  recent_score = queries.recent_score * exp(-:lambda * (:now - queries.last_seen))
               + EXCLUDED.recent_score,
  last_seen    = EXCLUDED.last_seen
```

The recency decay (see §6) is done **inside** the UPSERT, so we never read a row
before writing it — one atomic round-trip per batch.

---

## 5. Distributed cache + consistent hashing

[`app/cache.py`](../app/cache.py), [`app/hashring.py`](../app/hashring.py)

### Why cache
A prefix's suggestion list is identical for many users in a short window (Zipf
traffic → the same head prefixes are typed constantly). Caching per prefix turns
most `/suggest` calls into a single Redis GET and skips the Postgres query.

### Per-node behaviour — handled by Redis
Each Redis container runs with `--maxmemory 256mb --maxmemory-policy
allkeys-lru`, so **TTL expiry** (`SET ... EX 30`) and **LRU eviction** are
provided by Redis itself. The app layer only routes, (de)serializes JSON, and
invalidates.

### Routing — consistent hashing
The cache key is `"<mode>:<prefix>"`. A consistent-hash ring maps each key to one
node, so a prefix always hits the same Redis instance (affinity, no duplication).

- **Why not `hash % N`?** Changing the node count with modulo remaps *almost every*
  key → a full cache wipe. With a ring, adding/removing a node only remaps keys in
  the arcs next to that node — **~1/N**. Verified in
  [`tests/test_logic.py`](../tests/test_logic.py): adding a 4th node remaps ~26%.
- **Virtual nodes (150/node):** spread each physical node across the ring so load
  is even and no node owns one big arc.
- **Hash = FNV-1a + murmur3 `fmix32` avalanche.** FNV-1a alone, on the
  near-identical vnode labels (`cache-0#0`, `cache-0#1`, …), produces correlated
  bits → a node's ring points bunch together → badly skewed load (one node owned
  ~45% in an early test). The `fmix32` finalizer scatters them; measured per-node
  load is then ~31–35% across 3 nodes. This bug-and-fix is worth knowing for the
  viva.

### Invalidation when rankings change
On each flush, for every affected query we delete the cached entries for its
prefixes (both modes) up to a bounded depth (`invalidate_query_prefixes`), grouped
per owning node to minimize round-trips. Deeper prefixes fall back to **TTL
expiry**. Two-tier strategy: precise invalidation where it matters, TTL as the
catch-all. Trade-off: up to `CACHE_TTL_SECONDS` of staleness on deep prefixes,
versus invalidating thousands of keys per flush.

### `GET /cache/debug?prefix=`
Returns the owning node, key hash, HIT/MISS, remaining TTL, and ring membership —
direct evidence of consistent-hash routing.

---

## 6. Trending searches (recency-aware ranking)

[`app/trending.py`](../app/trending.py)

**Basic ranking (60% version):** `score = count` — historically popular first.

**Recency-aware ranking (+20% version):**

- **Tracking recent searches:** each row has an **exponentially-decayed**
  `recent_score`. On each batch we decay the stored value to `now` and add the
  batch's count: `recent_score = recent_score · e^(−λ·Δt) + delta`, with
  `λ = ln2 / HALF_LIFE` (default 10 min). One number per query, updated in the
  same UPSERT — no windows or ring buffers.
- **Effect on ranking:** `score = count + RECENCY_WEIGHT · decayed_recent_score`,
  with the decay evaluated at query time so it's always current. For `/suggest`,
  the store pulls the top-50 candidates **by count** for the prefix and re-ranks
  them by this blended score (recency math in Python).
- **Avoiding permanent over-ranking of short bursts:** because every search's
  contribution decays continuously, a query that was hot briefly loses its boost
  automatically once activity stops — it falls back toward its all-time rank, with
  no manual expiry. (Demonstrated: searching a low-count query ~60× makes it #1 in
  trending mode, then it decays back over the next few half-lives.)
- **Trade-offs (freshness vs latency vs complexity):**
  - The re-rank candidate pool is top-50 *by count*; a query surging in recency
    but still very low in all-time count could sit just outside the pool. In
    practice its count also rises as it's searched, pulling it in. We accept this
    edge case for a bounded, index-friendly query.
  - Decay is one `exp()` per row — negligible latency over basic mode.
- **Cache interaction:** trending results are cached under `trending:<prefix>` and
  invalidated on flush alongside basic entries, so a ranking change appears after
  the next flush (or TTL).

**`GET /trending`** returns the global top-N by current decayed `recent_score`,
computed in SQL with a `last_seen > cutoff` filter (indexed) so it only scans
recently-active rows, never the whole table.

---

## 7. Batch writes

[`app/batch.py`](../app/batch.py)

- Every `/search` is buffered into a `{query: delta}` dict that **aggregates
  repeats** (1,000 "iphone" searches → one `(iphone, +1000)` row-write).
- Flushes when the buffer hits `BATCH_SIZE` distinct queries **or** every
  `FLUSH_INTERVAL_SECONDS`, whichever first. The periodic flush is an asyncio
  background task started in the app lifespan.
- One flush = one batched UPSERT to Postgres. The benchmark shows a large
  reduction factor (searches ÷ row-writes).
- **Failure trade-off:** the buffer is in memory, so a crash *between flushes*
  loses at most `FLUSH_INTERVAL_SECONDS` (~2s) of un-flushed increments. Committed
  batches are durable in Postgres. We deliberately choose throughput: a
  write-through-per-search design removes the window but destroys the batching
  benefit (back to one write per search). The window is bounded and configurable,
  and the app flushes on graceful shutdown. For a suggestion-count system, losing
  ~2s of count increments on a hard crash is acceptable. A fully durable variant
  would put the buffer in a durable queue (Kafka/Redis Streams).

---

## 8. Request flows (end to end)

**Suggest:**
```
GET /suggest?q=app&mode=basic
  key "basic:app" → ring → cache-2 (Redis)
     HIT  → return cached JSON list
     MISS → Postgres range scan [app, apq) ORDER BY count DESC LIMIT 10
          → SET cache-2 "basic:app" (EX 30s) → return
```

**Search:**
```
POST /search {query:"java course"}
  → batch.record("java course")  (buffered, aggregated)  → {message:"Searched"}
  ... ≤2s or 200 keys later ...
  → batch.flush() → store.flush(aggregated)  (one UPSERT: counts += , recency decayed+bumped)
                 → cache.invalidate_query_prefixes(each query)
```

---

## 9. What a larger production version would change

- More Redis nodes / a managed Redis cluster (routing logic unchanged — just more
  entries in `REDIS_NODES`).
- Postgres read replicas; partition the `queries` table; consider a dedicated
  search index (Elasticsearch) for richer matching.
- Batch buffer → a durable queue so it survives crashes.
- Multiple app replicas behind a load balancer (already stateless except the
  in-memory buffer; they share the same Redis + Postgres).
