"""ALPHA rules engine: turns each stock's nightly fundamentals into a BUY / WATCH / REJECT verdict.

Reads   data/fundamentals/<TICKER>.json  (written by fetch.py from SEC filings + prices)
Writes  data/reports/<TICKER>.json       (what the dashboard shows)
Appends data/journal.csv                 (one row whenever a stock's verdict changes: the track record)

Same rulebook as the alpha-stock-analyst skill. No AI and no guessing: every number comes from the
fundamentals file, and a rule with no data is UNAVAILABLE (never a pass).

Run with:  python pipeline/score.py            (all tickers in config/tickers.txt)
"""

import csv
import json
import math
import os
import sys
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FUND_DIR = os.path.join(ROOT, "data", "fundamentals")
REPORT_DIR = os.path.join(ROOT, "data", "reports")
JOURNAL = os.path.join(ROOT, "data", "journal.csv")
TICKERS = os.path.join(ROOT, "config", "tickers.txt")
JOURNAL_COLS = ["date", "ticker", "verdict", "score", "price", "main_reason", "trigger",
                "return_since_call", "sp500_return_since_call", "returns_updated"]

PE_LIMIT = 35.0

# id, name, type, metric key, operator, threshold, weight, why it matters
RULES = [
    ("H1", "P/E ratio (TTM)", "hard", "pe_ttm", "<", 35.0, None, "Caps what you pay per dollar of earnings."),
    ("H2", "GAAP net income, latest qtr and TTM", "hard", None, ">", 0.0, None, "Profitable now, not just promising."),
    ("H3", "Free cash flow (TTM)", "hard", "free_cash_flow_ttm", ">", 0.0, None, "Earnings are backed by cash."),
    ("S1", "Revenue growth (YoY)", "soft", "revenue_growth_yoy", ">", 15.0, 20, "The business is expanding fast."),
    ("S2", "EPS growth (YoY)", "soft", "eps_growth_yoy", ">", 15.0, 15, "Profits per share are growing fast."),
    ("S3", "ROIC", "soft", "roic", ">", 15.0, 20, "Earns well on the capital it invests."),
    ("S4", "Operating margin", "soft", "operating_margin", ">", 20.0, 15, "Pricing power and cost control."),
    ("S5", "Net debt / EBITDA", "soft", "net_debt_to_ebitda", "<", 2.0, 10, "Low debt risk."),
    ("S6", "P/E vs own 5-year average", "soft", None, "<", None, 10, "Is it cheap compared with its own history?"),
    ("S7", "P/E vs peer median", "soft", None, "<", None, 10, "Is it cheap compared with similar companies?"),
]
NOT_BUILT = "Not calculated by the ALPHA pipeline yet; excluded from the score, never counted as a pass."


# ---------------------------------------------------------------- formatting

def money(v):
    a = abs(v)
    s = f"${a / 1e12:.2f}T" if a >= 1e12 else f"${a / 1e9:.2f}B" if a >= 1e9 else f"${a / 1e6:.1f}M"
    return ("-" if v < 0 else "") + s


def show(v, unit):
    if v is None:
        return "—"
    if unit == "x":
        return f"{v:.1f}x"
    if unit == "%":
        return f"{v:.1f}%"
    if unit == "USD":
        return money(v)
    return f"{v:g}"


def source_label(m, fund):
    s = (m or {}).get("source") or {}
    filing = f"SEC {s.get('form')} filed {s.get('filed')}" if s.get("form") else f"SEC filings to {fund.get('latest_quarter_end')}"
    kind = "Reported" if s.get("type") == "reported" else "Derived"
    return f"{kind} · {filing} via ALPHA pipeline"


# ---------------------------------------------------------------- rules

def evaluate(fund: dict) -> list[dict]:
    """Apply every stock rule to a fundamentals file. Returns rule rows in the dashboard's format."""
    m = fund.get("metrics", {})
    out = []
    for rid, name, rtype, key, op, thr, weight, why in RULES:
        row = {"id": rid, "name": name, "type": rtype, "operator": op}
        if weight:
            row["weight"] = weight
        if rid == "H2":
            q = (m.get("net_income_latest_quarter") or {}).get("value")
            t = (m.get("net_income_ttm") or {}).get("value")
            row.update(actual=f"{show(q, 'USD')} / {show(t, 'USD')}", threshold="0", actual_value=None, threshold_value=0,
                       source=source_label(m.get("net_income_latest_quarter"), fund))
            if q is None or t is None:
                result = "UNAVAILABLE"
            else:
                result = "PASS" if q > 0 and t > 0 else "FAIL"
        elif key is None:
            row.update(actual="—", threshold="average" if rid == "S6" else "peer median", actual_value=None,
                       threshold_value=None, source="—")
            result = "UNAVAILABLE"
            why = why + " " + NOT_BUILT
        else:
            mm = m.get(key) or {}
            v = mm.get("value")
            unit = mm.get("unit", "")
            row.update(actual=show(v, unit), threshold=show(thr, unit) if unit != "USD" else "0",
                       actual_value=round(v / 1e9, 3) if (v is not None and unit == "USD") else (round(v, 3) if v is not None else None),
                       threshold_value=thr, source=source_label(mm, fund) + (f" · {mm['period']}" if mm.get("period") else ""))
            if v is None:
                result = "UNAVAILABLE"
                why = why + f" No data: {mm.get('reason') or 'not available'}."
            else:
                result = "PASS" if (v < thr if op == "<" else v > thr) else "FAIL"
        row["result"] = result
        row["why"] = why
        if rtype == "hard":
            row["effect"] = {"PASS": "Must-have rule met",
                             "FAIL": "Blocks BUY; verdict becomes WATCH" if rid == "H1" else "Dealbreaker: verdict is REJECT",
                             "UNAVAILABLE": "Missing must-have data: verdict at best WATCH"}[result]
        else:
            row["effect"] = {"PASS": f"+{weight} points", "FAIL": "+0 points",
                             "UNAVAILABLE": "Excluded from score"}[result]
        out.append(row)
    return out


def verdict(rules: list[dict]) -> tuple[str, int, int, str]:
    """Score and verdict, applied in the rulebook's order. Returns (verdict, score, coverage %, deciding reason)."""
    soft = [r for r in rules if r["type"] == "soft"]
    hard = {r["id"]: r for r in rules if r["type"] == "hard"}
    available = sum(r["weight"] for r in soft if r["result"] in ("PASS", "FAIL"))
    passed = sum(r["weight"] for r in soft if r["result"] == "PASS")
    total = sum(r["weight"] for r in soft)
    score = round(passed / available * 100) if available else 0
    coverage = round(available / total * 100) if total else 0

    for rid in ("H2", "H3"):
        if hard[rid]["result"] == "FAIL":
            return "REJECT", score, coverage, f"{hard[rid]['name']} not above zero ({hard[rid]['actual']})"
    if available < 60:
        return "REJECT", score, coverage, f"Not enough data: only {available} of {total} soft points available"
    if score < 50:
        return "REJECT", score, coverage, f"Score {score} below 50"
    if hard["H1"]["result"] == "FAIL":
        return "WATCH", score, coverage, f"P/E {hard['H1']['actual']} above {PE_LIMIT:.0f}x limit"
    missing = [r["name"] for r in hard.values() if r["result"] == "UNAVAILABLE"]
    if missing:
        return "WATCH", score, coverage, f"Missing must-have data: {missing[0]}"
    if score < 70:
        return "WATCH", score, coverage, f"Score {score} between 50 and 69"
    return "BUY", score, coverage, f"All must-have rules pass; score {score}"


def yearly_volatility(history: list[dict]):
    """Annualised volatility (%) from monthly closes: stdev of monthly log returns x sqrt(12)."""
    closes = [h["close"] for h in history if h.get("close")]
    rets = [math.log(b / a) for a, b in zip(closes, closes[1:]) if a > 0 and b > 0]
    if len(rets) < 6:
        return None
    mean = sum(rets) / len(rets)
    var = sum((r - mean) ** 2 for r in rets) / (len(rets) - 1)
    return math.sqrt(var) * math.sqrt(12) * 100


# ---------------------------------------------------------------- report

def build_report(fund: dict, today: str) -> dict:
    m = fund["metrics"]
    rules = evaluate(fund)
    v, score, coverage, reason = verdict(rules)
    by = {r["id"]: r for r in rules}
    price = (m.get("price") or {}).get("value")
    pe = (m.get("pe_ttm") or {}).get("value")
    eps = (m.get("eps_diluted_ttm") or {}).get("value")

    passed = [r for r in rules if r["result"] == "PASS" and r["type"] != "info"]
    failed = [r for r in rules if r["result"] == "FAIL"]
    strengths = [f"{r['name']} {r['actual']}" for r in sorted(passed, key=lambda r: -(r.get("weight") or 0))][:3]
    weaknesses = [f"{r['name']} {r['actual']} (limit {r['operator']} {r['threshold']})" for r in failed][:3]
    if len(weaknesses) < 3:
        weaknesses += [f"{r['name']}: no data yet" for r in rules if r["result"] == "UNAVAILABLE"][:3 - len(weaknesses)]

    n_pass, n_fail = len(passed), len(failed)
    n_na = sum(1 for r in rules if r["result"] == "UNAVAILABLE")
    summary = (f"{fund['name']} scores {score}/100 on ALPHA's rulebook and the verdict is {v}: {reason[0].lower() + reason[1:]}. "
               f"{n_pass} rules pass, {n_fail} fail and {n_na} have no data ({coverage}% of the scoring weight is covered). "
               f"Every figure comes from SEC filings to {fund.get('latest_quarter_end')} and the latest price, computed by the ALPHA pipeline; "
               f"the verdict is calculated by code, not written by AI.")

    buy_conditions = None
    if v == "WATCH" and by["H1"]["result"] == "FAIL" and price and pe and eps:
        target = price * PE_LIMIT / pe
        need = (pe / PE_LIMIT - 1) * 100
        buy_conditions = [f"Price falls to ${target:,.2f} or below (P/E 35x at current earnings)",
                          f"Or TTM EPS grows {need:.1f}%, from ${eps:.2f} to ${eps * pe / PE_LIMIT:.2f}, at today's price"]
    elif v == "WATCH":
        buy_conditions = [f"{reason}; the verdict improves when this changes"]

    allocation = None
    if v == "BUY":
        vol = yearly_volatility(fund.get("price_history_monthly") or [])
        size = 1.5 if (vol is not None and vol > 40) else 3.0
        vol_txt = f"1-year volatility {vol:.0f}%" if vol is not None else "volatility unknown"
        allocation = f"Suggested starting size: {size:g}% of portfolio ({vol_txt}; halved above 40%, never above 5%). Rule of thumb, not advice."

    risks = []
    if fund.get("possibly_behind"):
        risks.append("A newer quarter may have been announced but not yet filed with the SEC; figures could be one quarter old.")
    if by["S6"]["result"] == "UNAVAILABLE" or by["S7"]["result"] == "UNAVAILABLE":
        risks.append("Valuation is only checked against the 35x cap; comparisons with its own history and with peers are not built yet.")
    risks.append("Growth and ROIC use the last 12 months only; one strong year can flatter a cyclical business.")
    if by["S3"]["result"] != "UNAVAILABLE":
        risks.append("ROIC assumes a 21% tax rate rather than the company's actual rate.")

    src = fund.get("sources") or {}
    sources = [{"title": f"SEC EDGAR company facts: {fund['name']}", "url": src["fundamentals"]}] if src.get("fundamentals") else []
    if src.get("filings"):
        sources.append({"title": f"SEC filings list: {fund['name']}", "url": src["filings"]})

    return {
        "ticker": fund["ticker"], "name": fund["name"], "type": "stock", "sector": "",
        "analyzed_at": today, "price": price, "price_date": (m.get("price") or {}).get("period"),
        "verdict": v, "score": score, "coverage": coverage,
        "summary": summary, "strengths": strengths, "weaknesses": weaknesses, "rules": rules,
        "buy_conditions": buy_conditions, "next_review": "Next quarterly filing (checked nightly)",
        "allocation": allocation, "risks": risks[:3], "sources": sources,
        "main_reason": reason, "generated_by": "ALPHA rules engine (pipeline/score.py)",
    }


# ---------------------------------------------------------------- journal

def read_journal(path=JOURNAL) -> list[dict]:
    if not os.path.exists(path):
        return []
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def journal_row_if_changed(rows: list[dict], report: dict):
    """A new journal row when this ticker's verdict differs from its last logged one (or it has none)."""
    last = [r for r in rows if r["ticker"] == report["ticker"]]
    if last and last[-1]["verdict"] == report["verdict"]:
        return None
    if report["price"] is None or not report["price_date"]:
        return None  # a call without a price can't be tracked
    row = {c: "" for c in JOURNAL_COLS}
    row.update(date=report["price_date"], ticker=report["ticker"], verdict=report["verdict"], score=str(report["score"]),
               price=f"{report['price']:.2f}", main_reason=report["main_reason"][:80], trigger="nightly")
    return row


def append_journal(new_rows: list[dict], path=JOURNAL):
    exists = os.path.exists(path) and os.path.getsize(path) > 0
    with open(path, "a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=JOURNAL_COLS, quoting=csv.QUOTE_MINIMAL)
        if not exists:
            w.writeheader()
        for r in new_rows:
            w.writerow(r)


def main(argv: list[str]) -> int:
    tickers = argv or [t.split("#")[0].strip().upper() for t in open(TICKERS) if t.split("#")[0].strip()]
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    os.makedirs(REPORT_DIR, exist_ok=True)
    journal = read_journal()
    new_rows, failed = [], []
    for t in tickers:
        path = os.path.join(FUND_DIR, f"{t}.json")
        if not os.path.exists(path):
            print(f"{t}: no fundamentals file, skipped", file=sys.stderr)
            continue
        try:  # one broken file never stops the other stocks from being scored and saved
            rep = build_report(json.load(open(path)), today)
            text = json.dumps(rep, indent=1, allow_nan=False)  # refuses NaN/infinity, which would break the dashboard
        except Exception as e:
            failed.append(t)
            print(f"::warning::{t}: not scored ({type(e).__name__}: {e}); previous report kept")
            continue
        with open(os.path.join(REPORT_DIR, f"{t}.json"), "w") as f:
            f.write(text + "\n")
        row = journal_row_if_changed(journal + new_rows, rep)
        if row:
            new_rows.append(row)
        print(f"{t}: {rep['verdict']} {rep['score']} ({rep['main_reason']})")
    if new_rows:
        append_journal(new_rows)
    print(f"journal: {len(new_rows)} new row(s)")
    return 1 if tickers and len(failed) == len(tickers) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
