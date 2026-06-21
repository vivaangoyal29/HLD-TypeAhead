"""Load a real open-source dataset: Wikimedia pageview dumps.

Source : Wikimedia Foundation "pageviews" dumps
         https://dumps.wikimedia.org/other/pageviews/
License: the pageview data is published by the Wikimedia Foundation under
         CC0 1.0 (public domain).

Each hourly dump is a gzipped, space-separated file with one line per page:
    <domain_code> <page_title> <view_count> <total_bytes>
e.g.    en Albert_Einstein 4213 0

This script downloads ONE hourly English-Wikipedia dump, keeps desktop + mobile
English pages, cleans the titles into search-like queries (underscores -> spaces,
URL-decoded, lower-cased, namespaces removed), AGGREGATES duplicate titles by
summing their view counts, takes the top-N by count, and writes the project's
`data/dataset.csv` (header: query,count).

Usage:
    python scripts/load_wikipedia_dataset.py
    python scripts/load_wikipedia_dataset.py --date 20250115 --hour 12 --top 150000
    python scripts/load_wikipedia_dataset.py --file path/to/pageviews-*.gz   # offline

The view count IS the "count" column -- it is a real popularity signal (actual
hourly page views), not a synthetic number.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import os
import sys
import tempfile
import urllib.parse
import urllib.request

# English Wikipedia desktop ("en") and mobile ("en.m"). Aggregated together.
EN_DOMAINS = {"en", "en.m"}

# Namespace prefixes that are not article titles (we drop anything with a colon,
# which covers these and is simplest/cleanest).
UA = "typeahead-assignment-dataset-loader/1.0 (educational use)"


def dump_url(date: str, hour: str) -> str:
    year = date[:4]
    month = date[4:6]
    return (
        f"https://dumps.wikimedia.org/other/pageviews/"
        f"{year}/{year}-{month}/pageviews-{date}-{hour}0000.gz"
    )


def download(url: str) -> str:
    """Download to a temp .gz file, returning its path. Shows simple progress."""
    print(f"Downloading {url}")
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    fd, path = tempfile.mkstemp(suffix=".gz", prefix="pageviews-")
    os.close(fd)
    try:
        with urllib.request.urlopen(req, timeout=60) as resp, open(path, "wb") as out:
            total = int(resp.headers.get("Content-Length", 0))
            read = 0
            while True:
                chunk = resp.read(1 << 20)  # 1 MB
                if not chunk:
                    break
                out.write(chunk)
                read += len(chunk)
                if total:
                    pct = 100 * read / total
                    print(f"\r  {read/1e6:6.1f} / {total/1e6:.1f} MB ({pct:4.1f}%)", end="")
            print()
    except Exception:
        os.path.exists(path) and os.remove(path)
        raise
    return path


def clean_title(raw: str) -> str | None:
    """Turn a raw page title into a search-like query, or None to drop it."""
    title = urllib.parse.unquote(raw)
    title = title.replace("_", " ").strip().lower()
    if not title or title == "main page" or title == "-":
        return None
    if ":" in title:          # Special:, Wikipedia:, File:, Talk:, Category:, ...
        return None
    if len(title) < 2:
        return None
    if not any(c.isalnum() for c in title):
        return None
    return title


def parse(path: str) -> dict[str, int]:
    """Stream the gzip dump and aggregate English page-view counts by title."""
    counts: dict[str, int] = {}
    lines = kept = 0
    with gzip.open(path, "rt", encoding="utf-8", errors="replace") as f:
        for line in f:
            lines += 1
            parts = line.split(" ")
            if len(parts) < 3:
                continue
            domain, raw_title, raw_count = parts[0], parts[1], parts[2]
            if domain not in EN_DOMAINS:
                continue
            title = clean_title(raw_title)
            if title is None:
                continue
            try:
                c = int(raw_count)
            except ValueError:
                continue
            counts[title] = counts.get(title, 0) + c
            kept += 1
            if lines % 1_000_000 == 0:
                print(f"\r  scanned {lines:,} lines, kept {len(counts):,} distinct titles", end="")
    print(f"\r  scanned {lines:,} lines, kept {len(counts):,} distinct titles")
    return counts


def main() -> None:
    ap = argparse.ArgumentParser(description="Load Wikimedia pageviews into data/dataset.csv")
    ap.add_argument("--date", default="20250115", help="dump date YYYYMMDD (default 20250115)")
    ap.add_argument("--hour", default="12", help="dump hour HH UTC (default 12)")
    ap.add_argument("--top", type=int, default=150_000, help="keep top-N by count (default 150000)")
    ap.add_argument("--file", default=None, help="use a local .gz dump instead of downloading")
    ap.add_argument("--out", default=os.path.join("data", "dataset.csv"))
    args = ap.parse_args()

    tmp = None
    try:
        if args.file:
            src = args.file
            print(f"Using local dump: {src}")
        else:
            tmp = src = download(dump_url(args.date, args.hour))

        counts = parse(src)
    finally:
        if tmp and os.path.exists(tmp):
            os.remove(tmp)

    if len(counts) < 100_000:
        print(f"WARNING: only {len(counts):,} distinct titles (< 100,000). "
              f"Try a busier hour, or combine more hours.", file=sys.stderr)

    rows = sorted(counts.items(), key=lambda kv: kv[1], reverse=True)[: args.top]

    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["query", "count"])
        w.writerows(rows)

    print(f"\nWrote {len(rows):,} queries to {args.out}")
    print("Source: Wikimedia pageviews dump "
          f"({dump_url(args.date, args.hour) if not args.file else args.file})")
    print("Top 5:")
    for q, c in rows[:5]:
        print(f"  {c:>10,}  {q}")


if __name__ == "__main__":
    main()
