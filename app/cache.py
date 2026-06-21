"""Distributed cache cluster backed by multiple Redis nodes.

Each logical cache node is a SEPARATE Redis container (see docker-compose.yml).
The consistent-hash ring decides which node owns a given prefix key, so the same
prefix always routes to the same Redis instance (cache affinity), and adding or
removing a node only disturbs ~1/N of keys.

Redis itself provides the per-node TTL (via SET ... EX) and LRU eviction (via
`maxmemory-policy allkeys-lru`, set on the containers), so this layer only does
routing, (de)serialization, and invalidation.
"""
from __future__ import annotations

import json

from redis.asyncio import Redis

from . import config
from .hashring import ConsistentHashRing


class RedisCacheCluster:
    def __init__(self) -> None:
        self.nodes: dict[str, Redis] = {}
        self._addr: dict[str, tuple[str, int]] = {}
        node_ids = []
        for node_id, host, port in config.redis_nodes():
            self.nodes[node_id] = Redis(
                host=host, port=port, decode_responses=True,
                socket_connect_timeout=2, socket_timeout=2,
            )
            self._addr[node_id] = (host, port)
            node_ids.append(node_id)
        self.ring = ConsistentHashRing(node_ids, config.CACHE_VNODES)
        self.ttl = config.CACHE_TTL_SECONDS
        # App-side counters (Redis INFO stats are per-server and noisier).
        self.stats = {"hits": 0, "misses": 0, "sets": 0, "invalidations": 0}

    async def connect(self) -> None:
        for node_id, client in self.nodes.items():
            try:
                await client.ping()
            except Exception as e:  # noqa: BLE001
                host, port = self._addr[node_id]
                print(f"[cache] WARN cannot reach {node_id} at {host}:{port}: {e}")

    async def close(self) -> None:
        for client in self.nodes.values():
            await client.aclose()

    @staticmethod
    def key(prefix: str, mode: str = "basic") -> str:
        return f"{mode}:{(prefix or '').lower().strip()}"

    def _client_for(self, key: str) -> tuple[str, Redis]:
        node_id = self.ring.get_node(key)
        return node_id, self.nodes[node_id]

    async def get(self, key: str):
        node_id, client = self._client_for(key)
        raw = await client.get(key)
        if raw is None:
            self.stats["misses"] += 1
            return node_id, None
        self.stats["hits"] += 1
        return node_id, json.loads(raw)

    async def set(self, key: str, value) -> str:
        node_id, client = self._client_for(key)
        await client.set(key, json.dumps(value), ex=self.ttl)
        self.stats["sets"] += 1
        return node_id

    async def invalidate(self, key: str) -> None:
        _, client = self._client_for(key)
        await client.delete(key)

    async def invalidate_query_prefixes(self, query: str,
                                        depth: int = config.PREFIX_INVALIDATE_DEPTH) -> int:
        """Invalidate cached entries for every prefix of `query` (both modes).

        A ranking change to `query` can affect any prefix of it. We invalidate up
        to a bounded depth to keep flush cost low; deeper prefixes expire via TTL.
        Deletes are grouped per owning node to minimise round-trips.
        """
        q = (query or "").lower().strip()
        by_node: dict[str, list[str]] = {}
        seen: set[str] = set()
        for length in range(1, min(len(q), depth) + 1):
            pre = q[:length]
            for mode in ("basic", "trending"):
                k = self.key(pre, mode)
                if k in seen:
                    continue
                seen.add(k)
                node_id = self.ring.get_node(k)
                by_node.setdefault(node_id, []).append(k)
        n = 0
        for node_id, keys in by_node.items():
            if keys:
                await self.nodes[node_id].delete(*keys)
                n += len(keys)
        self.stats["invalidations"] += n
        return n

    async def debug(self, prefix: str, mode: str = "basic") -> dict:
        key = self.key(prefix, mode)
        desc = self.ring.describe(key)
        node_id, client = self._client_for(key)
        ttl = await client.ttl(key)          # -2 = missing, -1 = no expiry, >=0 seconds
        present = ttl is not None and ttl >= 0
        return {
            "prefix": prefix,
            "mode": mode,
            "cacheKey": key,
            "keyHash": desc["hash"],
            "ownerNode": node_id,
            "state": "HIT" if present else "MISS",
            "ttlRemainingSeconds": ttl if present else 0,
            "ring": {"nodes": self.ring.node_ids(), "vnodesPerNode": self.ring.vnodes},
        }

    async def node_stats(self) -> dict:
        per_node = {}
        for node_id, client in self.nodes.items():
            try:
                per_node[node_id] = {"keys": await client.dbsize()}
            except Exception:  # noqa: BLE001
                per_node[node_id] = {"keys": None, "reachable": False}
        total = self.stats["hits"] + self.stats["misses"]
        return {
            **self.stats,
            "hitRate": round(self.stats["hits"] / total, 4) if total else 0,
            "perNode": per_node,
        }
