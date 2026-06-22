"""Unit tests for the pure-logic pieces (no Postgres/Redis needed).

Run with:   python -m pytest tests        (if pytest is installed)
       or:  python tests/test_logic.py     (plain assertions, prints OK)

These cover the parts most worth defending: consistent-hashing balance &
minimal remapping, the recency decay math, and the prefix range bounds.
"""
from __future__ import annotations

import os
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.hashring import ConsistentHashRing  # noqa: E402
from app import trending  # noqa: E402


def test_ring_balanced():
    r = ConsistentHashRing(["cache-0", "cache-1", "cache-2"], 150)
    c = Counter(r.get_node("basic:" + format(i, "x")) for i in range(120_000))
    shares = [v / 120_000 for v in c.values()]
    # every node should own a fair-ish share (~1/3) -- no skew like the
    # pre-avalanche bug, where one node owned ~45%.
    assert len(c) == 3
    assert max(shares) < 0.42, shares
    assert min(shares) > 0.25, shares


def test_ring_minimal_remap_on_add():
    r = ConsistentHashRing(["cache-0", "cache-1", "cache-2"], 150)
    keys = ["basic:" + format(i, "x") for i in range(50_000)]
    before = [r.get_node(k) for k in keys]
    r.add_node("cache-3")
    moved = sum(1 for k, b in zip(keys, before) if r.get_node(k) != b)
    frac = moved / len(keys)
    # consistent hashing: adding the 4th node should remap ~1/4 of keys, not all
    assert 0.18 < frac < 0.33, frac


def test_ring_same_key_same_node():
    r = ConsistentHashRing(["a", "b", "c"], 100)
    assert r.get_node("basic:iphone") == r.get_node("basic:iphone")


def test_decay_halves_over_half_life():
    hl = 600.0  # default half-life seconds
    after = trending.decay(10.0, hl)
    assert abs(after - 5.0) < 0.05, after


def test_decay_monotonic_and_floor():
    assert trending.decay(0.0, 100) == 0.0
    assert trending.decay(5.0, 0) == 5.0
    assert trending.decay(5.0, 100) < 5.0


def test_recency_score_blends_count_and_recency():
    # a low-count query with strong recent activity can outrank a higher-count one
    now = 1000.0
    cold = trending.recency_score(1000, 0.0, 0.0, now)          # popular, no recency
    hot = trending.recency_score(100, 50.0, now, now)           # niche, very recent
    assert hot > cold


def _prefix_upper_bound(prefix: str) -> str:
    return prefix[:-1] + chr(ord(prefix[-1]) + 1)


def test_prefix_range_bounds():
    lo, hi = "app", _prefix_upper_bound("app")
    assert lo <= "app" < hi          # prefix itself matches
    assert lo <= "apple" < hi        # longer completion matches
    assert not (lo <= "apq" < hi)    # next sibling excluded
    assert not (lo <= "ap" < hi)     # shorter string excluded


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    for fn in fns:
        fn()
        print(f"  ok  {fn.__name__}")
    print(f"\nAll {len(fns)} tests passed.")
