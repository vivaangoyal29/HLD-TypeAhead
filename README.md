# Search Typeahead System

A search-as-you-type suggestion system — like the autocomplete in search engines
and e-commerce sites. It serves the **top 10 prefix suggestions ranked by search
count**, records searches, supports **trending (recency-aware) ranking**, and is
built as a small **distributed system** you bring up with one command:

- **FastAPI** app server (Python)
- **PostgreSQL** — the primary store for query counts + the prefix index
- **4 independent Redis nodes** — the distributed cache, with the app routing each
  prefix to a node via **consistent hashing**
- **Docker Compose** orchestrates all of it

> Focus of the project is the backend data system: how query-count data is
> stored, how suggestions are served with low latency, how the cache is
> distributed, and how write pressure is reduced.

---

## Quick start (Docker — recommended)

You need **Docker Desktop** running and **Python 3** (only to fetch the dataset).

> ⚠️ **You MUST run the dataset loader before `docker compose up`.** The dataset
> CSV is not committed to the repo — it's produced by the loader script and
> mounted into the app container at runtime. If you skip this step the app will
> start but exit with a clear "Dataset not found" error.

**Step 1 (required first) — get the dataset** (real Wikimedia pageview data →
`data/dataset.csv`):

```bash
python scripts/load_wikipedia_dataset.py
```

**Step 2 — start everything** (app + Postgres + 4 Redis cache nodes):

```bash
docker compose up --build
```

On first boot the app bulk-loads the CSV into Postgres. When you see
`Search Typeahead ready | NNN,NNN queries ...`, open:

**http://localhost:8000**

> Dataset source, license, and full loading details: **[docs/DATASET.md](docs/DATASET.md)**.
> No internet at grading time? Use the synthetic fallback:
> `python scripts/generate_dataset.py` (see DATASET.md).

Stop everything:

```bash
docker compose down          # keep the data
docker compose down -v       # also wipe the Postgres volume (fresh load next time)
```

### Benchmark it (stack must be running)

```bash
python bench/benchmark.py
```

### Run the logic tests (no services needed)

```bash
python tests/test_logic.py        # or: python -m pytest tests
```

---

## What it does (mapped to the requirements)

| Requirement | Where |
|---|---|
| Top-10 suggestions sorted by count | [`app/store.py`](app/store.py) `suggest()` (Postgres prefix range scan) |
| UI for searching + suggestions | [`public/`](public/) (vanilla JS: debounced, keyboard nav) |
| Dummy `/search` returning `{ "message": "Searched" }` | [`app/main.py`](app/main.py) |
| Query-count updates on submit | [`app/batch.py`](app/batch.py) → Postgres UPSERT |
| Caching for low latency | [`app/cache.py`](app/cache.py) (Redis) |
| Distributed cache via **consistent hashing** | [`app/hashring.py`](app/hashring.py) + 4 Redis nodes |
| Trending searches (recency-aware) | [`app/trending.py`](app/trending.py) + in-SQL decay |
| Batch writes | [`app/batch.py`](app/batch.py) |
| Cache routing debug endpoint | `GET /cache/debug` |
| Latency / hit-rate / write-reduction metrics | `GET /metrics`, [`bench/benchmark.py`](bench/benchmark.py) |

Full design write-up: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) ·
API reference: [docs/API.md](docs/API.md) ·
Performance: [docs/PERFORMANCE.md](docs/PERFORMANCE.md).

---

## Architecture at a glance

```
            ┌────────────────────────── Browser UI (public/) ──────────────────────────┐
            │  debounced typeahead · keyboard nav · trending list · loading/error states │
            └───────────────┬───────────────────────────────────┬────────────────────────┘
                 GET /suggest│                       POST /search │
                            ▼                                    ▼
   ┌──────────────────────────────────────┐     ┌────────────────────────────────────┐
   │           FastAPI app                 │     │  Batch Writer (in-app)              │
   │  consistent-hash ring                 │     │  buffer aggregates by query;        │
   │  key "mode:prefix" ──► one Redis node │     │  flush every 2s or 200 keys         │
   └───┬───────────┬───────────┬───────────┘     └──────────────┬──────────────────────┘
       │           │           │   miss                          │ one batched UPSERT
       ▼           ▼           ▼                                  ▼
   ┌────────┐ ┌────────┐ ┌────────┐ ┌────────┐     ┌────────────────────────────────────┐
   │cache-0 │ │cache-1 │ │cache-2 │ │cache-3 │     │  PostgreSQL (primary store)         │
   │ Redis  │ │ Redis  │ │ Redis  │ │ Redis  │     │  queries(query PK, count,           │
   │ TTL+LRU│ │ TTL+LRU│ │ TTL+LRU│ │ TTL+LRU│     │  recent_score, last_seen)           │
   └────────┘ └────────┘ └────────┘ └────────┘     │  + C-collation prefix index         │
        ▲ cache miss falls through to Postgres ───►│  + last_seen index (trending)       │
                                                    └────────────────────────────────────┘
        on flush: invalidate affected cache prefixes ◄── batched write
```

Every box except the UI is a **separate container** in `docker-compose.yml`.

---

## Running without Docker (optional, advanced)

You can run the app directly if you have a local Postgres and 4 Redis instances:

```bash
pip install -r requirements.txt
python scripts/generate_dataset.py
# point the app at your services:
export DATABASE_URL=postgresql://user:pass@localhost:5432/typeahead
export REDIS_NODES=cache-0@localhost:6379,cache-1@localhost:6380,cache-2@localhost:6381,cache-3@localhost:6382
uvicorn app.main:app --port 8000
```

Docker is far easier — this is only here for completeness.

---

## Dataset

The primary dataset is **real, open-source Wikimedia pageview data** (page titles
+ actual hourly view counts, CC0 public domain). The loader filters to English
Wikipedia, cleans titles into search-like queries, aggregates duplicate counts,
and writes `data/dataset.csv` (> 100,000 queries).

```bash
python scripts/load_wikipedia_dataset.py            # default dump, top 150,000
python scripts/load_wikipedia_dataset.py --date 20250620 --hour 18 --top 200000
```

Full source citation, license, cleaning method, and loading instructions:
**[docs/DATASET.md](docs/DATASET.md)**.

To use a *different* dataset, just drop your own `data/dataset.csv` (header
`query,count`; aggregate duplicates if it has no counts) — no rebuild needed, it's
mounted at runtime.

---

## Configuration

All knobs live in [`app/config.py`](app/config.py) and are overridable via env
vars in [`docker-compose.yml`](docker-compose.yml):

| Var | Default | Meaning |
|---|---|---|
| `REDIS_NODES` | 4 nodes | cache nodes on the hash ring (`id@host:port,...`) |
| `CACHE_TTL_SECONDS` | 30 | suggestion cache entry lifetime |
| `BATCH_SIZE` | 200 | flush when buffer reaches this many distinct queries |
| `FLUSH_INTERVAL_SECONDS` | 2 | flush at least this often |
| `RECENCY_HALF_LIFE_SECONDS` | 600 | recency score half-life (10 min) |
| `RECENCY_WEIGHT` | 50000 | weight of recent activity in trending rank |

---

## Project layout

```
app/
  config.py        all tunables
  main.py          FastAPI app + routes + lifespan wiring
  hashring.py      consistent-hash ring (FNV-1a + fmix32 avalanche)
  cache.py         Redis cache cluster, routed by the ring
  store.py         Postgres store: schema, load, suggest, flush, trending
  batch.py         buffer + aggregate + flush writer
  trending.py      exponential-decay recency scoring
public/            UI (index.html, styles.css, app.js)
scripts/
  load_wikipedia_dataset.py   real dataset loader (Wikimedia pageviews)
  generate_dataset.py         synthetic fallback generator
bench/benchmark.py            latency / hit-rate / write-reduction benchmark
tests/test_logic.py           unit tests for ring + decay + range logic
Dockerfile  docker-compose.yml  requirements.txt
docs/              DATASET, ARCHITECTURE, API, PERFORMANCE
```
