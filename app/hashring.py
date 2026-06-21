"""Consistent-hashing ring.

Maps a cache key (a suggestion prefix) to one of N logical Redis cache nodes.
Each physical node is placed at many points on a 2^32 ring via "virtual nodes"
so load spreads evenly and, crucially, adding/removing a node only remaps the
keys near that node's points (~1/N of keys) instead of reshuffling all of them
(which a naive `hash % N` would do, wiping the whole cache on a topology change).
"""
from __future__ import annotations

import bisect

_MASK = 0xFFFFFFFF


def _fmix32(h: int) -> int:
    """murmur3 finalizer -- thoroughly avalanches the bits."""
    h ^= h >> 16
    h = (h * 0x85EBCA6B) & _MASK
    h ^= h >> 13
    h = (h * 0xC2B2AE35) & _MASK
    h ^= h >> 15
    return h & _MASK


def fnv1a(s: str) -> int:
    """FNV-1a 32-bit, then an fmix32 avalanche step.

    FNV-1a alone correlates bits across near-identical strings (our vnode labels
    "cache-0#0", "cache-0#1", ...), which makes a node's ring points bunch
    together and skews load badly. The fmix32 finalizer scatters them so even
    sequential labels land uniformly -> even load across nodes.
    """
    h = 0x811C9DC5
    for ch in s.encode("utf-8"):
        h ^= ch
        h = (h * 0x01000193) & _MASK
    return _fmix32(h)


class ConsistentHashRing:
    def __init__(self, node_ids: list[str] | None = None, vnodes: int = 150) -> None:
        self.vnodes = vnodes
        self.nodes: set[str] = set()
        self._hashes: list[int] = []      # sorted ring point hashes
        self._owners: list[str] = []      # owner node id parallel to _hashes
        for nid in node_ids or []:
            self.add_node(nid, _resort=False)
        self._resort()

    def _resort(self) -> None:
        pairs = sorted(zip(self._hashes, self._owners))
        self._hashes = [h for h, _ in pairs]
        self._owners = [o for _, o in pairs]

    def add_node(self, node_id: str, _resort: bool = True) -> bool:
        if node_id in self.nodes:
            return False
        self.nodes.add(node_id)
        for v in range(self.vnodes):
            self._hashes.append(fnv1a(f"{node_id}#{v}"))
            self._owners.append(node_id)
        if _resort:
            self._resort()
        return True

    def remove_node(self, node_id: str) -> bool:
        if node_id not in self.nodes:
            return False
        self.nodes.discard(node_id)
        kept = [(h, o) for h, o in zip(self._hashes, self._owners) if o != node_id]
        self._hashes = [h for h, _ in kept]
        self._owners = [o for _, o in kept]
        return True

    def get_node(self, key: str) -> str | None:
        """Owning node for a key: first ring point clockwise from hash(key)."""
        if not self._hashes:
            return None
        h = fnv1a(key)
        idx = bisect.bisect_left(self._hashes, h)
        if idx == len(self._hashes):  # wrap around
            idx = 0
        return self._owners[idx]

    def describe(self, key: str) -> dict:
        return {"key": key, "hash": fnv1a(key), "node_id": self.get_node(key)}

    def node_ids(self) -> list[str]:
        return sorted(self.nodes)
