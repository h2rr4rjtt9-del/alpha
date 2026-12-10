"""ALPHA track record: fills in how each logged call has done versus the S&P 500.

For every row in data/journal.csv that is at least MIN_AGE_DAYS old, writes:
  return_since_call        stock price change since the call date, in %
  sp500_return_since_call  S&P 500 index change over the same days, in %
  returns_updated          the date of the latest close used

Both returns are price-only (no dividends) and come from the same source, Yahoo Finance daily closes
(split-adjusted), measured from the close on the call date (or the closest earlier trading day) to the
latest close. A row whose prices can't be found is left unchanged; nothing is ever estimated.
Only those three columns are touched: no rows are added, removed or reordered.

Run with:  python pipeline/returns.py      (runs in GitHub Actions; needs internet and yfinance)
"""

import csv
import os
import sys
from datetime import date, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
JOURNAL = os.path.join(ROOT, "data", "journal.csv")
MIN_AGE_DAYS = 28
SP500 = "^GSPC"


def close_on_or_before(series: list[tuple[str, float]], day: str):
    """The close on `day`, or on the closest earlier trading day. `series` is sorted oldest first."""
    best = None
    for d, c in series:
        if d > day:
            break
        best = (d, c)
    return best


def fill_returns(rows: list[dict], closes: dict, today: str, min_age_days: int = MIN_AGE_DAYS) -> int:
    """Fill the three return columns in place. `closes` maps ticker (and ^GSPC) to [(date, close), ...].
    Returns the number of rows updated."""
    cutoff = (date.fromisoformat(today) - timedelta(days=min_age_days)).isoformat()
    spx = closes.get(SP500) or []
    updated = 0
    for r in rows:
        if not r.get("date") or r["date"] > cutoff:
            continue
        stock = closes.get(r["ticker"]) or []
        if not stock or not spx:
            continue
        s0, s1 = close_on_or_before(stock, r["date"]), stock[-1]
        m0, m1 = close_on_or_before(spx, r["date"]), spx[-1]
        if not (s0 and m0) or s0[1] <= 0 or m0[1] <= 0:
            continue
        if (date.fromisoformat(r["date"]) - date.fromisoformat(s0[0])).days > 5:
            continue  # no close near the call date: don't guess
        r["return_since_call"] = f"{(s1[1] / s0[1] - 1) * 100:.1f}"
        r["sp500_return_since_call"] = f"{(m1[1] / m0[1] - 1) * 100:.1f}"
        r["returns_updated"] = min(s1[0], m1[0])
        updated += 1
    return updated


def yahoo_closes(ticker: str, start: str) -> list[tuple[str, float]]:
    import yfinance as yf  # imported here so the tests don't need it installed
    from fetch import clean_closes, drop_unfinished_day
    first = (date.fromisoformat(start) - timedelta(days=10)).isoformat()
    hist = yf.Ticker(ticker.replace(".", "-")).history(start=first, interval="1d", auto_adjust=False)
    if hist is None or hist.empty:
        return []
    rows = [(i.strftime("%Y-%m-%d"), c) for i, c in hist["Close"].items()]
    return drop_unfinished_day(clean_closes(rows, keep=None))


def main() -> int:
    if not os.path.exists(JOURNAL):
        print("no journal yet")
        return 0
    with open(JOURNAL, newline="") as f:
        reader = csv.DictReader(f)
        cols, rows = reader.fieldnames, list(reader)
    today = date.today().isoformat()
    cutoff = (date.today() - timedelta(days=MIN_AGE_DAYS)).isoformat()
    due = [r for r in rows if r.get("date") and r["date"] <= cutoff]
    if not due:
        print(f"journal: {len(rows)} call(s), none {MIN_AGE_DAYS}+ days old yet; nothing to fill")
        return 0
    start = min(r["date"] for r in due)
    closes = {}
    for t in sorted({r["ticker"] for r in due} | {SP500}):
        try:
            closes[t] = yahoo_closes(t, start)
        except Exception as e:  # one missing ticker never blocks the others
            print(f"::warning::{t}: no prices ({type(e).__name__}: {e}); its rows left unchanged")
    n = fill_returns(rows, closes, today)
    with open(JOURNAL, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        w.writerows(rows)
    print(f"journal: returns filled for {n} of {len(due)} call(s) old enough")
    return 0


if __name__ == "__main__":
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    sys.exit(main())
