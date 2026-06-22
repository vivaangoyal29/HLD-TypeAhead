# Performance Report

> **How to fill this in.** Bring the stack up (`docker compose up --build`), then
> run `python bench/benchmark.py` on the host and paste the output into the tables
> below. The numbers depend on your machine, so they should be **your** measured
> values — and you'll want to be able to explain them in the viva.

Reproduce:
```bash
docker compose up --build          # terminal 1
python bench/benchmark.py          # terminal 2
#   or: BASE=http://localhost:8000 N=15000 SEARCHES=8000 python bench/benchmark.py
```

---

## 1. Suggestion latency

Server-side `/suggest` processing time (from `/metrics`, pure compute):

| percentile | latency (ms) |
|---|---|
| p50 | _your value_ |
| p95 | _your value_ |
| p99 | _your value_ |

Client-observed (includes the localhost HTTP round-trip):

| metric | value |
|---|---|
| throughput | _your value_ req/s |
| p50 | _your value_ ms |
| p95 | _your value_ ms |
| p99 | _your value_ ms |

**What to expect & why.** With Redis in front, hits are a single in-memory GET
over a local socket, so p95 is typically **low single-digit milliseconds**
end-to-end. Misses add one Postgres index range scan. Because the cache absorbs
~85–90% of traffic (Zipf prefix mix), p95 is dominated by hits. (This Redis +
Postgres version has slightly higher absolute latency than an all-in-process
prototype would, due to the network hops — that's the cost of a genuinely
distributed, durable design, and it's exactly why the cache matters.)

---

## 2. Cache effectiveness

| metric | value |
|---|---|
| hit rate | _your value_ (expect ~85–90%) |
| store reads (cache misses) | _your value_ |

**Even load across nodes** (consistent hashing + virtual nodes + avalanche hash) —
per-node key counts from `/metrics → cache.perNode`:

| node | keys |
|---|---|
| cache-0 | _your value_ |
| cache-1 | _your value_ |
| cache-2 | _your value_ |

These should each own roughly a third (no hot node). The ring balance and
minimal-remapping properties are also asserted in
[`tests/test_logic.py`](../tests/test_logic.py):

```
3-node load     -> ~31–35% per node         (ideal 1/3 = 33%)
add 4th node    -> ~26% of keys remapped     (ideal 1/4 = 25%)
```
A naive `hash % N` would remap ~100% of keys on the same change.

---

## 3. Batch write reduction

From `/metrics → batch`:

| metric | value |
|---|---|
| searches received | _your value_ |
| batched flushes | _your value_ |
| row-writes performed | _your value_ |
| writes avoided | _your value_ |
| **reduction factor** | _your value_ × |

**What to expect.** Without batching, *N* searches = *N* Postgres writes. With
buffer + aggregation, the same load collapses to a handful of UPSERTs (one per
flush). With hot, repeated queries the reduction factor is typically **tens to
hundreds×**. The factor scales with traffic skew: more repeats per flush window →
higher reduction.

**Failure trade-off:** the in-memory buffer means a crash between flushes loses at
most `FLUSH_INTERVAL_SECONDS` (~2s) of un-flushed increments; committed batches
are durable in Postgres. See ARCHITECTURE §7.

---

## 4. Ranking quality: basic vs trending

Demonstrate the difference live (prefix `java`):

```bash
# baseline
curl "http://localhost:8000/suggest?q=java&mode=basic"

# make a low-count query surge
for i in $(seq 1 60); do
  curl -s -X POST http://localhost:8000/search \
       -H "Content-Type: application/json" -d '{"query":"java course"}' >/dev/null
done
sleep 3   # let the batch flush + cache invalidate

curl "http://localhost:8000/suggest?q=java&mode=basic"      # count-ranked
curl "http://localhost:8000/suggest?q=java&mode=trending"   # recency-boosted
```

Expected: in `trending` mode the recently-surged "java course" ranks above an
all-time-more-popular query; as activity stops, its decayed recency score falls
and it returns toward its all-time position over a few half-lives (10 min each).
Paste your before/after lists here.

---

## 5. Methodology notes

- The benchmark is single-client and sequential, so throughput reflects
  per-request cost, not max server concurrency.
- Prefixes are deliberately skewed toward popular ones (as real typing is) — this
  is what makes the cache effective; a uniform-random mix would show a lower hit
  rate and isn't representative.
- First run includes cold caches and the one-time dataset load into Postgres;
  measure steady-state on a second run if you want clean numbers.
```
