# API Reference

Base URL: `http://localhost:8000`

---

## `GET /suggest`

Up to 10 prefix-matching suggestions, ranked.

**Query params**
| param | required | default | notes |
|---|---|---|---|
| `q` | yes | — | typed prefix (case-insensitive, trimmed) |
| `mode` | no | `basic` | `basic` = sort by all-time count; `trending` = recency-aware |

**Response**
```json
{
  "query": "app",
  "mode": "basic",
  "source": "MISS",
  "node": "cache-2",
  "tookMs": 1.83,
  "suggestions": [
    { "query": "apple earbuds wireless v533", "count": 4177, "score": 4177 }
  ]
}
```
- `source`: `HIT` (from Redis), `MISS` (from Postgres, then cached), or `BYPASS`
  (empty prefix).
- `node`: the Redis node that owns this prefix key (consistent-hash routed).
- Empty / no-match prefixes return `suggestions: []`.

```bash
curl "http://localhost:8000/suggest?q=java&mode=trending"
```

---

## `POST /search`

Records a search and returns the dummy response. The count update is **buffered
and applied asynchronously** by the batch writer.

**Body** (`application/json`) — or `?q=`
```json
{ "query": "java tutorial" }
```
**Response**
```json
{ "message": "Searched", "query": "java tutorial" }
```
```bash
curl -X POST http://localhost:8000/search \
  -H "Content-Type: application/json" -d '{"query":"java tutorial"}'
```

---

## `GET /trending`

Top-N queries by current (decayed) recent-activity score.
```json
{ "trending": [ { "query": "java course", "count": 73, "recent": 58.4, "score": 2920073 } ] }
```

---

## `GET /cache/debug`

How a prefix routes through the consistent-hash ring and whether it's cached.

**Params:** `prefix` (required), `mode` (default `basic`).
```json
{
  "prefix": "app", "mode": "basic", "cacheKey": "basic:app",
  "keyHash": 3020923244, "ownerNode": "cache-0",
  "state": "HIT", "ttlRemainingSeconds": 24,
  "ring": { "nodes": ["cache-0","cache-1","cache-2","cache-3"], "vnodesPerNode": 150 }
}
```
```bash
curl "http://localhost:8000/cache/debug?prefix=app"
```

---

## `GET /metrics`

Latency percentiles, cache hit rate + per-node key counts, store read/write
counts, and batch write-reduction.
```json
{
  "dataset": { "queries": 120000 },
  "suggestLatencyMs": { "count": 5000, "p50": 0.4, "p95": 1.1, "p99": 2.0, "max": 9.3 },
  "cache": { "hits": 13450, "misses": 1550, "hitRate": 0.892,
             "perNode": { "cache-0": { "keys": 465 } } },
  "store": { "store_reads": 1550, "writes": 3, "queries_written": 102, "rows_loaded": 120000 },
  "batch": { "searchesReceived": 12000, "flushes": 3, "queriesFlushed": 102,
             "writesAvoided": 11898, "reductionFactor": 117.65 },
  "config": { "cacheNodes": ["cache-0","cache-1","cache-2","cache-3"], "cacheTtlSeconds": 30 }
}
```

---

## `POST /admin/flush`  ·  `GET /healthz`

| endpoint | purpose |
|---|---|
| `POST /admin/flush` | force an immediate batch flush (handy for demos) |
| `GET /healthz` | liveness + dataset size |
