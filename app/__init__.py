"""Search Typeahead — FastAPI backend.

Packages:
  config     tunables
  hashring   consistent-hash ring used to route cache keys to Redis nodes
  trending   recency-aware scoring (exponential decay)
  cache      distributed Redis cache cluster (routed by the ring)
  store      Postgres primary store: counts, prefix index, batched upserts
  batch      buffer + aggregate + flush writer
  main       FastAPI app, routes, wiring
"""
