# Dataset — Source & Loading Instructions

## Source

**Wikimedia Foundation "pageviews" dumps.**

- Homepage / index: https://dumps.wikimedia.org/other/pageviews/
- A specific hourly file (the default this project uses):
  `https://dumps.wikimedia.org/other/pageviews/2025/2025-01/pageviews-20250115-120000.gz`
- **License:** the pageview counts are released by the Wikimedia Foundation under
  **CC0 1.0 (public domain)** — free to use without restriction.

Each hourly dump is a gzip file with one line per page, space-separated:

```
<domain_code> <page_title> <view_count> <total_response_bytes>
en Albert_Einstein 4213 0
en.m Taylor_Swift 30000 0
de Berlin 700 0
```

This directly matches the assignment's expected shape: **page titles** as the
queries, and a real **count** (actual hourly page views) per query.

## How the data maps to `query,count`

The loader ([`scripts/load_wikipedia_dataset.py`](../scripts/load_wikipedia_dataset.py))
does the following:

1. **Filter to English Wikipedia** — keep only `en` (desktop) and `en.m` (mobile)
   domain codes; drop all other languages/projects.
2. **Clean titles into search-like queries** — URL-decode (`C%2B%2B` → `c++`),
   replace underscores with spaces, lower-case, trim. Drop non-article pages
   (anything with a namespace colon: `Special:`, `File:`, `Talk:`, …), the
   `Main_Page`, and empty/punctuation-only titles.
3. **Aggregate counts** — sum the view counts of titles that normalise to the
   same query (e.g. desktop + mobile views of the same article). This is the
   "derive counts by aggregation" step the assignment mentions.
4. **Take the top-N by count** (default 150,000) and write `data/dataset.csv`
   with header `query,count`, sorted by count descending.

The resulting dataset has **> 100,000 queries** (default keeps 150,000), with a
natural long-tailed (Zipf-like) popularity distribution — exactly what a real
search log looks like.

## Loading instructions

Run on the **host** (needs Python 3, no extra packages — standard library only):

```bash
# default: 2025-01-15 12:00 UTC dump, top 150,000 queries
python scripts/load_wikipedia_dataset.py

# pick a different hour / size:
python scripts/load_wikipedia_dataset.py --date 20250620 --hour 18 --top 200000

# or, if you already downloaded a dump file, parse it offline:
python scripts/load_wikipedia_dataset.py --file path/to/pageviews-20250115-120000.gz
```

This writes `data/dataset.csv`. Then start the system:

```bash
docker compose up --build
```

The `data/` folder is mounted into the app container (read-only) by
`docker-compose.yml`, and on first boot the app bulk-loads the CSV into Postgres
(via `COPY`). Subsequent boots reuse the data already in the Postgres volume.

> **Picking a date:** any hourly file listed under the dumps index works. If a
> download 404s, the file for that exact date/hour may not exist yet (recent
> dates are published with a short delay) — choose an earlier date from
> https://dumps.wikimedia.org/other/pageviews/.

## Offline / fallback dataset

If you cannot download the dump (no internet at grading time), a **synthetic**
generator is included as a fallback — it produces a Zipf-distributed 120k-query
CSV in the same format:

```bash
python scripts/generate_dataset.py
```

This is clearly synthetic (combinations of brand/category/modifier words with
invented counts) and is only a convenience fallback; the **primary, cited dataset
is the Wikimedia pageviews data above.**
