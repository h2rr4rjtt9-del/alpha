"""Backtest step 2a: which stocks were in the S&P 500 on a given date.

Using the index *as it was* on each date (not today's list) means companies
that later shrank, were bought or went bust are still tested. That avoids
"survivorship bias": only testing the winners that are still around.

Source: github.com/fja05680/sp500, file
"S&P 500 Historical Components & Changes (Updated).csv" (one row per change
date: date, comma-separated tickers). Downloaded at run time; not stored.
"""

import csv
import io
import json
import sys
import urllib.request
from bisect import bisect_right
from datetime import date

SOURCE_URL = ("https://raw.githubusercontent.com/fja05680/sp500/master/"
              "S%26P%20500%20Historical%20Components%20%26%20Changes%20(Updated).csv")


def parse_history(text):
    """CSV text -> sorted list of (iso_date, frozenset of tickers)."""
    rows = []
    for r in csv.DictReader(io.StringIO(text)):
        d = (r.get("date") or "").strip()
        t = (r.get("tickers") or "").strip()
        if not d or not t:
            continue
        date.fromisoformat(d)  # raises on a bad date, so bad files fail loudly
        rows.append((d, frozenset(x.strip().upper() for x in t.split(",") if x.strip())))
    rows.sort(key=lambda x: x[0])
    if not rows:
        raise ValueError("membership file had no rows")
    return rows


def members_on(history, day):
    """Tickers in the index on `day` (iso string): the last change on or before it."""
    i = bisect_right([d for d, _ in history], day)
    if i == 0:
        raise ValueError(f"no membership data on or before {day}")
    return sorted(history[i - 1][1])


def test_dates(start_year, end_day, months=(3, 6, 9, 12), day_of_month=15):
    """Quarterly test dates (the 15th of Mar/Jun/Sep/Dec) from start_year up to end_day."""
    out = []
    for y in range(start_year, int(end_day[:4]) + 1):
        for m in months:
            d = date(y, m, day_of_month).isoformat()
            if d <= end_day:
                out.append(d)
    return out


def build_universe(history, dates):
    """Members per test date, plus every ticker that appears at least once."""
    snaps = {d: members_on(history, d) for d in dates}
    ever = sorted(set().union(*snaps.values())) if snaps else []
    return {"dates": snaps, "all_tickers": ever}


def main(start_year=2011):
    with urllib.request.urlopen(SOURCE_URL, timeout=60) as r:
        hist = parse_history(r.read().decode("utf-8"))
    last = hist[-1][0]
    u = build_universe(hist, test_dates(start_year, last))
    counts = [len(v) for v in u["dates"].values()]
    today = set(hist[-1][1])
    gone = [t for t in u["all_tickers"] if t not in today]
    summary = {
        "source": "github.com/fja05680/sp500 (Reported membership; counts Derived)",
        "membership_data_to": last,
        "test_dates": len(u["dates"]),
        "first_test_date": min(u["dates"]),
        "last_test_date": max(u["dates"]),
        "members_per_date_min": min(counts),
        "members_per_date_max": max(counts),
        "tickers_ever_in_index": len(u["all_tickers"]),
        "tickers_no_longer_in_index": len(gone),
    }
    json.dump(summary, sys.stdout, indent=1)
    print()
    return u, summary


if __name__ == "__main__":
    main()
