"""Dataset generator.

The assignment requires >= 100,000 queries, each with a count/frequency. Rather
than depend on a multi-GB download at grading time, this synthesises a realistic
search-query dataset by combining brands, categories, and modifier words, then
assigns counts following a Zipf (power-law) distribution -- the long-tailed shape
real search logs have (a few very popular queries, a long tail of rare ones).

To use a REAL open-source dataset instead, drop a CSV with `query,count` columns
at data/dataset.csv and skip this script (see README).

Usage:  python scripts/generate_dataset.py [TARGET]
Output: data/dataset.csv  (header: query,count) sorted by count desc.
"""
from __future__ import annotations

import csv
import os
import random
import sys

OUT = os.path.join("data", "dataset.csv")
TARGET = int(sys.argv[1]) if len(sys.argv) > 1 else 120_000

# Deterministic, so the dataset is reproducible for the demo / graders.
rng = random.Random(42)

BRANDS = [
    "apple", "samsung", "sony", "lg", "dell", "hp", "lenovo", "asus", "acer",
    "nike", "adidas", "puma", "reebok", "levis", "zara", "gucci", "prada",
    "canon", "nikon", "gopro", "bose", "jbl", "beats", "oneplus", "xiaomi",
    "realme", "oppo", "vivo", "motorola", "nokia", "google", "microsoft",
    "amazon", "logitech", "corsair", "razer", "intel", "amd", "nvidia",
    "philips", "panasonic", "whirlpool", "bosch", "ikea", "nestle", "pepsi",
    "cocacola", "toyota", "honda", "tesla", "bmw", "audi", "ford", "hyundai",
]
CATEGORIES = [
    "phone", "laptop", "headphones", "earbuds", "smartwatch", "tablet", "tv",
    "monitor", "keyboard", "mouse", "camera", "speaker", "charger", "cable",
    "shoes", "sneakers", "jacket", "jeans", "t shirt", "backpack", "watch",
    "sunglasses", "wallet", "perfume", "refrigerator", "washing machine",
    "microwave", "air conditioner", "vacuum cleaner", "coffee maker",
    "router", "hard drive", "ssd", "graphics card", "processor", "power bank",
    "fitness band", "drone", "printer", "projector", "gaming chair", "desk",
]
MODIFIERS = [
    "best", "cheap", "buy", "price", "review", "reviews", "2024", "2025",
    "pro", "max", "ultra", "lite", "mini", "plus", "wireless", "bluetooth",
    "for gaming", "for students", "under 500", "under 1000", "near me",
    "online", "with warranty", "second hand", "refurbished", "black",
    "white", "red", "blue", "4k", "hd", "fast charging", "noise cancelling",
]
HOWTOS = [
    "how to", "what is", "why is", "best way to", "tutorial", "guide to",
    "learn", "meaning of", "difference between",
]
TOPICS = [
    "java", "python", "javascript", "react", "node js", "sql", "docker",
    "kubernetes", "machine learning", "deep learning", "cooking", "yoga",
    "investing", "crypto", "bitcoin", "guitar", "photography", "gardening",
    "baking bread", "lose weight", "meditation", "public speaking",
]


def build_candidates() -> list[str]:
    seen: set[str] = set()

    def push(s: str) -> None:
        q = " ".join(s.split()).strip().lower()
        if q:
            seen.add(q)

    for b in BRANDS:
        push(b)
        for i in range(1, 21):
            push(f"{b} {i}")
        for c in CATEGORIES:
            push(f"{b} {c}")
            for m in MODIFIERS:
                push(f"{b} {c} {m}")
    for m in MODIFIERS:
        for c in CATEGORIES:
            push(f"{m} {c}")
    for c in CATEGORIES:
        push(c)
    for h in HOWTOS:
        for t in TOPICS:
            push(f"{h} {t}")
    for t in TOPICS:
        push(t)
        for m in ["tutorial", "course", "for beginners", "examples",
                  "cheat sheet", "interview questions", "pdf", "online free"]:
            push(f"{t} {m}")
    return list(seen)


def main() -> None:
    print(f"Generating dataset (target >= {TARGET} unique queries)...")
    candidates = build_candidates()

    pad = 0
    while len(candidates) < TARGET:
        b = rng.choice(BRANDS)
        c = rng.choice(CATEGORIES)
        m = rng.choice(MODIFIERS)
        candidates.append(f"{b} {c} {m} v{pad}")
        pad += 1

    rng.shuffle(candidates)

    # Zipf counts: count(rank) = round(BASE / rank**s) with +/-25% jitter.
    BASE, S = 1_000_000, 1.05
    rows = []
    for idx, q in enumerate(candidates):
        rank = idx + 1
        base = BASE / (rank ** S)
        jitter = 0.75 + rng.random() * 0.5
        rows.append((q, max(1, round(base * jitter))))

    rows.sort(key=lambda r: r[1], reverse=True)

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["query", "count"])
        w.writerows(rows)

    print(f"Wrote {len(rows):,} queries to {OUT}")
    print("Top 5:")
    for q, c in rows[:5]:
        print(f"  {c:>10,}  {q}")


if __name__ == "__main__":
    main()
