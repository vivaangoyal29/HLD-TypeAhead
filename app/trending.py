"""Recency-aware scoring (exponential decay).

Each query carries a "recent activity" score that decays exponentially over
time. On each search we decay the stored score to `now` and add the number of
searches. Because every search's contribution decays continuously, a query that
was hot for a short burst loses its boost automatically once activity stops --
this is how we avoid permanently over-ranking flash-in-the-pan queries, with no
manual windowing.

Final ranking score blends all-time popularity with recent activity:
    score = count + RECENCY_WEIGHT * decayed_recent_score
Basic mode ignores the second term (sorts by count only).

The decay is also expressed in SQL (see store.py) so the UPSERT can update
`recent_score` in one statement; these Python helpers are used for re-ranking
and trending math in the app.
"""
from __future__ import annotations

import math

from . import config

# score halves every RECENCY_HALF_LIFE_SECONDS
LAMBDA = math.log(2) / config.RECENCY_HALF_LIFE_SECONDS


def decay(score: float, dt_seconds: float) -> float:
    if score <= 0:
        return 0.0
    if dt_seconds <= 0:
        return score
    return score * math.exp(-LAMBDA * dt_seconds)


def current_recent(recent_score: float, last_seen: float, now: float) -> float:
    """Recent-activity score evaluated at time `now` (epoch seconds)."""
    return decay(recent_score, now - last_seen)


def recency_score(count: int, recent_score: float, last_seen: float, now: float) -> float:
    return count + config.RECENCY_WEIGHT * current_recent(recent_score, last_seen, now)
