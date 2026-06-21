"""Central configuration.

Every tunable lives here so design choices are easy to find and justify. Values
come from environment variables (set in docker-compose.yml) with sensible
local-dev defaults.
"""
from __future__ import annotations

import os


def _int(name: str, default: int) -> int:
    return int(os.getenv(name, default))


def _float(name: str, default: float) -> float:
    return float(os.getenv(name, default))


# ---- HTTP ----
PORT = _int("PORT", 8000)

# ---- Dataset ----
DATASET_CSV = os.getenv("DATASET_CSV", "data/dataset.csv")

# ---- Postgres (primary store) ----
# Either a full DSN, or assembled from parts (compose sets the parts).
DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql://typeahead:typeahead@localhost:5432/typeahead",
)

# ---- Redis distributed cache ----
# Comma-separated "id@host:port" entries. Each is one logical cache node placed
# on the consistent-hash ring.
REDIS_NODES = os.getenv(
    "REDIS_NODES",
    "cache-0@localhost:6379,cache-1@localhost:6380,cache-2@localhost:6381,cache-3@localhost:6382",
)
CACHE_VNODES = _int("CACHE_VNODES", 150)        # virtual nodes per physical node
CACHE_TTL_SECONDS = _int("CACHE_TTL_SECONDS", 30)  # suggestion entry expiry

# ---- Suggestions ----
MAX_SUGGESTIONS = _int("MAX_SUGGESTIONS", 10)
# For recency re-ranking we pull a slightly larger candidate pool from the store
# (top-N by count) and re-rank it in the app.
RERANK_POOL = _int("RERANK_POOL", 50)
# Cache invalidation touches prefixes up to this length on a flush.
PREFIX_INVALIDATE_DEPTH = _int("PREFIX_INVALIDATE_DEPTH", 6)

# ---- Trending / recency ----
RECENCY_HALF_LIFE_SECONDS = _float("RECENCY_HALF_LIFE_SECONDS", 600.0)  # 10 min
RECENCY_WEIGHT = _float("RECENCY_WEIGHT", 50000.0)
TRENDING_SIZE = _int("TRENDING_SIZE", 10)
# Only rows touched within this window are considered for trending (keeps the
# query bounded instead of scanning the whole table).
TRENDING_WINDOW_SECONDS = _float("TRENDING_WINDOW_SECONDS", 3600.0)

# ---- Batch writes ----
BATCH_SIZE = _int("BATCH_SIZE", 200)            # flush when buffer hits this many distinct queries
FLUSH_INTERVAL_SECONDS = _float("FLUSH_INTERVAL_SECONDS", 2.0)


def redis_nodes() -> list[tuple[str, str, int]]:
    """Parse REDIS_NODES into (id, host, port) tuples."""
    out: list[tuple[str, str, int]] = []
    for entry in REDIS_NODES.split(","):
        entry = entry.strip()
        if not entry:
            continue
        node_id, _, hostport = entry.partition("@")
        host, _, port = hostport.partition(":")
        out.append((node_id, host, int(port or 6379)))
    return out
