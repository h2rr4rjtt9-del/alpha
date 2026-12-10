"""ALPHA data pipeline.

Pulls official reported figures from SEC EDGAR (XBRL "company facts") and the
latest daily closing price, computes the metrics ALPHA's rulebook needs, and
writes one JSON file per ticker to data/fundamentals/<TICKER>.json.

Every metric records how it was calculated and which filing it came from, so a
report can always say where a number came from. Anything that cannot be
computed is written as null with a reason, never guessed.

Runs nightly on GitHub Actions (see .github/workflows/nightly-data.yml).
Standard library only, so there is nothing to install.
"""

from __future__ import annotations

import csv
import io
import json
import math
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "data" / "fundamentals"
TICKER_FILE = ROOT / "config" / "tickers.txt"
REPORT_DIR = ROOT / "data" / "reports"

# The SEC asks every automated client to identify itself with a name and email.
USER_AGENT = os.environ.get("SEC_USER_AGENT", "ALPHA research project alpha-stock-analyst@inkboxmail.com")
TAX_RATE = 0.21  # US federal statutory rate, used only for the ROIC estimate

# XBRL tags to try, in order, for each figure. Companies don't all use the same tag.
TAGS = {
    "revenue": ["RevenueFromContractWithCustomerExcludingAssessedTax", "Revenues", "SalesRevenueNet",
                "RevenueFromContractWithCustomerIncludingAssessedTax"],
    "gross_profit": ["GrossProfit"],
    "operating_income": ["OperatingIncomeLoss"],
    "pretax_income": ["IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
                      "IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments"],
    "net_income": ["NetIncomeLoss", "ProfitLoss"],
    "diluted_shares": ["WeightedAverageNumberOfDilutedSharesOutstanding", "WeightedAverageNumberOfShareOutstandingBasicAndDiluted"],
    "cfo": ["NetCashProvidedByUsedInOperatingActivities",
            "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations"],
    "capex": ["PaymentsToAcquirePropertyPlantAndEquipment", "PaymentsToAcquireProductiveAssets",
              "PaymentsToAcquireOtherPropertyPlantAndEquipment"],
    "cost_of_revenue": ["CostOfGoodsAndServicesSold", "CostOfRevenue", "CostOfGoodsSold"],
    "dna": ["DepreciationDepletionAndAmortization", "DepreciationAndAmortization",
            "DepreciationAmortizationAndAccretionNet", "Depreciation"],
    "interest": ["InterestExpense", "InterestExpenseNonoperating", "InterestExpenseDebt"],
    # balance sheet (point-in-time)
    "equity": ["StockholdersEquity", "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest"],
    "cash": ["CashAndCashEquivalentsAtCarryingValue",
             "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents"],
    "short_investments": ["ShortTermInvestments", "MarketableSecuritiesCurrent",
                          "AvailableForSaleSecuritiesDebtSecuritiesCurrent"],
    "debt_total": ["LongTermDebt", "DebtLongtermAndShorttermCombinedAmount"],
    "debt_noncurrent": ["LongTermDebtNoncurrent"],
    "debt_current": ["LongTermDebtCurrent", "DebtCurrent"],
    "commercial_paper": ["CommercialPaper", "ShortTermBorrowings"],
}
FLOW_KEYS = ["revenue", "gross_profit", "cost_of_revenue", "operating_income", "pretax_income", "net_income", "cfo", "capex", "dna", "interest"]
INSTANT_KEYS = ["equity", "cash", "short_investments", "debt_total", "debt_noncurrent", "debt_current", "commercial_paper"]


# ---------------------------------------------------------------- fetching

def http_get(url: str, tries: int = 3) -> bytes:
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept-Encoding": "identity"})
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.read()
        except urllib.error.HTTPError as e:  # report status and reason, never the URL (it may hold a key)
            body = e.read()[:150].decode("utf-8", "replace")
            if e.code in (401, 402, 403, 404):
                raise RuntimeError(f"HTTP {e.code}: {body}") from None
            last = f"HTTP {e.code}"
            time.sleep(1.5 * (i + 1))
        except Exception as e:  # network hiccup: wait and retry
            last = e
            time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"GET failed for {url.split('?')[0]}: {last}")


def load_cik_map() -> dict:
    data = json.loads(http_get("https://www.sec.gov/files/company_tickers.json"))
    return {row["ticker"].upper(): (int(row["cik_str"]), row["title"]) for row in data.values()}


def load_company_facts(cik: int) -> dict:
    time.sleep(0.15)  # stay well under the SEC's 10 requests/second limit
    return json.loads(http_get(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"))


def _fmp(ticker: str) -> list[tuple[str, float]]:
    """Financial Modeling Prep end-of-day prices (official API, needs FMP_API_KEY)."""
    key = os.environ.get("FMP_API_KEY")
    if not key:
        raise RuntimeError("FMP_API_KEY not set")
    url = f"https://financialmodelingprep.com/stable/historical-price-eod/light?symbol={ticker.upper()}&apikey={key}"
    data = json.loads(http_get(url))
    if isinstance(data, dict):  # error message instead of a list
        raise RuntimeError(str(data)[:120])
    rows = sorted((r["date"][:10], float(r.get("price", r.get("close")))) for r in data
                  if r.get("price", r.get("close")) is not None)
    return rows[-260:]


def clean_closes(pairs, keep: int | None = 260) -> list[tuple[str, float]]:
    """Turn (date, close) pairs into sorted (YYYY-MM-DD, float) rows, dropping blanks, NaN and non-positive closes.
    Keeps the latest `keep` rows (all rows if None)."""
    rows = {}
    for d, c in pairs:
        try:
            c = float(c)
        except (TypeError, ValueError):
            continue
        if c != c or c <= 0:  # c != c is True only for NaN
            continue
        rows[str(d)[:10]] = round(c, 4)
    out = sorted(rows.items())
    return out[-keep:] if keep else out


def _yahoo(ticker: str) -> list[tuple[str, float]]:
    """Yahoo Finance daily closes via the free yfinance library (split-adjusted, not dividend-adjusted)."""
    import yfinance as yf  # imported here so the tests don't need it installed
    hist = yf.Ticker(ticker.upper().replace(".", "-")).history(period="13mo", interval="1d", auto_adjust=False)
    if hist is None or hist.empty or "Close" not in hist:
        raise RuntimeError("no rows returned")
    return clean_closes((idx.strftime("%Y-%m-%d"), c) for idx, c in hist["Close"].items())


def _stooq(ticker: str) -> list[tuple[str, float]]:
    sym = ticker.lower().replace(".", "-") + ".us"
    raw = http_get(f"https://stooq.com/q/d/l/?s={sym}&i=d").decode("utf-8", "replace")
    rows = []
    for r in csv.DictReader(io.StringIO(raw)):
        try:
            rows.append((r["Date"], float(r["Close"])))
        except (KeyError, ValueError, TypeError):
            continue
    if not rows:
        raise RuntimeError(f"no rows returned ({raw[:60]!r})")
    return rows


def drop_unfinished_day(rows: list[tuple[str, float]], now_utc: datetime | None = None) -> list[tuple[str, float]]:
    """Remove today's row while the US market is still open (before 16:30 New York), so a run during
    trading hours never records an intraday price as a daily close."""
    ny = (now_utc or datetime.now(timezone.utc)).astimezone(ZoneInfo("America/New_York"))
    if (ny.hour, ny.minute) >= (16, 30):
        return rows
    today = ny.strftime("%Y-%m-%d")
    return [r for r in rows if r[0] < today]


def load_prices(ticker: str) -> tuple[list[tuple[str, float]], str | None, list[str]]:
    """Daily closes (oldest first), the provider used, and errors from providers that failed."""
    errors = []
    for name, fn in (("Financial Modeling Prep", _fmp), ("Yahoo Finance (yfinance)", _yahoo), ("stooq.com", _stooq)):
        try:
            rows = drop_unfinished_day(fn(ticker))
            if rows:
                return rows, name, errors
            errors.append(f"{name}: empty")
        except Exception as e:
            errors.append(f"{name}: {str(e).split('apikey=')[0]}")  # never log the key
    return [], None, errors


# ---------------------------------------------------------------- XBRL helpers

def _days(a: str, b: str) -> int:
    return (date.fromisoformat(b) - date.fromisoformat(a)).days


def pick_tag(facts: dict, candidates: list[str], unit_hint: str | None = None):
    """Return (tag, unit, list_of_facts) for the first candidate tag with data, preferring the most recent data."""
    best = None
    for tag in candidates:
        node = facts.get("us-gaap", {}).get(tag)
        if not node:
            continue
        for unit, items in node.get("units", {}).items():
            if unit_hint and unit != unit_hint:
                continue
            if not items:
                continue
            latest_end = max(i["end"] for i in items)
            if best is None or latest_end > best[3]:
                best = (tag, unit, items, latest_end)
    return (best[0], best[1], best[2]) if best else (None, None, [])


def dedupe_latest(items: list[dict]) -> dict:
    """One value per (start, end): keep the most recently filed (restatements win)."""
    out = {}
    for it in items:
        if it.get("form", "").startswith(("10-K", "10-Q", "20-F", "40-F", "10-KT", "10-QT")) is False:
            continue
        key = (it.get("start"), it["end"])
        if key not in out or it.get("filed", "") > out[key].get("filed", ""):
            out[key] = it
    return out


def quarterly_series(items: list[dict], additive: bool = True) -> dict:
    """Build {quarter_end: fact} for ~3-month periods.

    Companies report cash flows year-to-date (3, 6, 9 months) and often give only
    an annual figure for Q4. For additive figures we derive missing quarters by
    differencing: Q = YTD(n) - YTD(n-1) for periods sharing a start date.
    Per-share figures (EPS) are not additive, so only directly reported quarters are used.
    """
    facts = dedupe_latest([i for i in items if i.get("start")])
    quarters = {}
    for (start, end), f in facts.items():
        d = _days(start, end)
        if 80 <= d <= 100:
            quarters[end] = {**f, "derived": False}
    if additive:
        by_start = {}
        for (start, end), f in facts.items():
            by_start.setdefault(start, []).append(f)
        for start, group in by_start.items():
            group.sort(key=lambda f: f["end"])
            for prev, cur in zip(group, group[1:]):
                d = _days(prev["end"], cur["end"])
                if 80 <= d <= 100 and cur["end"] not in quarters:
                    quarters[cur["end"]] = {**cur, "start": prev["end"], "val": cur["val"] - prev["val"], "derived": True}
        # Fallback: annual figure minus the three reported quarters inside it gives Q4.
        for (start, end), f in facts.items():
            if 350 <= _days(start, end) <= 380 and end not in quarters:
                inside = [quarters[e] for e in sorted(quarters) if start < e < end]
                inside = [q for q in inside if q["start"] >= start]
                if len(inside) == 3:
                    first_start = inside[0]["start"]
                    quarters[end] = {**f, "start": inside[-1]["end"], "val": f["val"] - sum(q["val"] for q in inside),
                                     "derived": True}
                    if first_start != start:  # quarters must cover the year from its first day
                        del quarters[end]
    return quarters


def last_n_quarters(quarters: dict, n: int, offset: int = 0) -> list[dict] | None:
    """The n most recent consecutive quarters (each ~3 months apart), skipping `offset` quarters."""
    ends = sorted(quarters)
    if len(ends) < n + offset:
        return None
    chosen = ends[len(ends) - n - offset: len(ends) - offset]
    for a, b in zip(chosen, chosen[1:]):
        if not (80 <= _days(a, b) <= 100):
            return None
    return [quarters[e] for e in chosen]


def ttm(quarters: dict, offset: int = 0):
    q = last_n_quarters(quarters, 4, offset)
    if not q:
        return None
    return {"val": sum(x["val"] for x in q), "end": q[-1]["end"], "start": q[0]["start"],
            "filed": max(x.get("filed", "") for x in q), "form": q[-1].get("form"), "accn": q[-1].get("accn"),
            "derived_quarters": sum(1 for x in q if x.get("derived"))}


def latest_instant(items: list[dict]):
    pts = [i for i in items if not i.get("start") and i.get("form", "").startswith(("10-K", "10-Q", "20-F", "40-F"))]
    if not pts:
        return None
    end = max(p["end"] for p in pts)
    same = [p for p in pts if p["end"] == end]
    return max(same, key=lambda p: p.get("filed", ""))


def shares_outstanding(facts: dict):
    node = facts.get("dei", {}).get("EntityCommonStockSharesOutstanding", {}).get("units", {}).get("shares", [])
    if node:
        end = max(i["end"] for i in node)
        latest = {}
        for i in node:  # several share classes may be listed on the same date
            if i["end"] == end:
                latest[(i.get("accn"), i.get("frame"), i["val"])] = i
        filings = {}
        for i in latest.values():
            filings.setdefault(i.get("accn"), []).append(i)
        newest = max(filings.values(), key=lambda g: g[0].get("filed", ""))
        return {"val": sum(i["val"] for i in newest), "end": end, "filed": newest[0].get("filed"),
                "form": newest[0].get("form"), "accn": newest[0].get("accn"), "tag": "dei:EntityCommonStockSharesOutstanding"}
    return None


# ---------------------------------------------------------------- metrics

def src(f, tag, kind="reported"):
    if not f:
        return None
    return {"type": kind, "tag": tag, "form": f.get("form"), "filed": f.get("filed"), "accn": f.get("accn"),
            "period_end": f.get("end")}


def metric(value, unit, period, formula, source, reason=None):
    if value is not None and not math.isfinite(value):  # NaN or infinity would break the JSON and the dashboard
        value, reason = None, (reason or "calculation not finite")
    return {"value": None if value is None else round(value, 6), "unit": unit, "period": period,
            "formula": formula, "source": source, "reason": None if value is not None else (reason or "not available")}


def compute(ticker: str, cik: int, name: str, facts_json: dict, prices: list[tuple[str, float]],
            price_provider: str | None = "test", price_errors: list[str] | None = None) -> dict:
    facts = facts_json.get("facts", {})
    warnings = []
    flows, flow_tags = {}, {}
    for k in FLOW_KEYS:
        tag, _, items = pick_tag(facts, TAGS[k], "USD")
        flow_tags[k] = tag
        flows[k] = quarterly_series(items) if tag else {}
    sh_tag, _, sh_items = pick_tag(facts, TAGS["diluted_shares"], "shares")
    sh_facts = dedupe_latest([i for i in sh_items if i.get("start")])

    def diluted_shares_at(end):
        """Diluted weighted-average shares for the period ending `end` (quarter preferred)."""
        cands = [f for (st, en), f in sh_facts.items() if en == end]
        if not cands:
            return None
        return min(cands, key=lambda f: abs(_days(f["start"], f["end"]) - 91))
    inst, inst_tags = {}, {}
    for k in INSTANT_KEYS:
        tag, _, items = pick_tag(facts, TAGS[k], "USD")
        inst_tags[k] = tag
        inst[k] = latest_instant(items) if tag else None

    t = {k: ttm(flows[k]) for k in FLOW_KEYS}
    t_prev = {k: ttm(flows[k], offset=4) for k in ("revenue", "net_income")}
    latest_q = {k: (flows[k][max(flows[k])] if flows[k] else None) for k in ("net_income",)}
    for k, v in t.items():
        if v and v.get("derived_quarters"):
            warnings.append(f"{k}: {v['derived_quarters']} of 4 quarters derived from year-to-date or annual figures")

    price = prices[-1] if prices else None
    if not price:
        warnings.append("price: no closing price available (" + "; ".join(price_errors or []) + ")")
    shares = shares_outstanding(facts)

    def val(x):
        return None if x is None else x["val"]

    m = {}
    rev, rev_prev = val(t["revenue"]), val(t_prev["revenue"])
    ni = val(t["net_income"])
    sh_now = diluted_shares_at(t["net_income"]["end"]) if t["net_income"] else None
    sh_prev = diluted_shares_at(t_prev["net_income"]["end"]) if t_prev["net_income"] else None
    eps = ni / sh_now["val"] if ni is not None and sh_now and sh_now["val"] else None
    eps_prev = val(t_prev["net_income"]) / sh_prev["val"] if t_prev["net_income"] and sh_prev and sh_prev["val"] else None
    eps_period = f"TTM to {t['net_income']['end']}" if t["net_income"] else None
    opi = val(t["operating_income"])
    opi_note = "Operating income"
    if opi is None and val(t["pretax_income"]) is not None:
        opi = val(t["pretax_income"]) + (val(t["interest"]) or 0)
        opi_note = "EBIT proxy: pre-tax income + interest expense (no operating-income line reported)"
        warnings.append("operating_income: not reported; using pre-tax income + interest expense as EBIT")
        t["operating_income"] = t["pretax_income"]
    period = f"TTM to {t['revenue']['end']}" if t["revenue"] else None

    m["price"] = metric(price[1] if price else None, "USD", price[0] if price else None, "Latest daily close",
                        {"type": "market", "provider": price_provider, "date": price[0]} if price else None)
    m["revenue_ttm"] = metric(rev, "USD", period, "Sum of last 4 quarters", src(t["revenue"], flow_tags["revenue"]))
    m["revenue_growth_yoy"] = metric((rev / rev_prev - 1) * 100 if rev and rev_prev else None, "%", period,
                                     "Revenue TTM / prior-year TTM - 1", src(t["revenue"], flow_tags["revenue"], "derived"),
                                     "needs 8 quarters of revenue")
    m["eps_diluted_ttm"] = metric(eps, "USD/share", eps_period,
                                  "Net income TTM / diluted weighted-average shares (latest quarter)",
                                  src(t["net_income"], flow_tags["net_income"], "derived"),
                                  "net income or diluted share count missing")
    m["eps_growth_yoy"] = metric((eps / eps_prev - 1) * 100 if eps is not None and eps_prev and eps_prev > 0 else None, "%",
                                 eps_period, "EPS TTM / prior-year EPS TTM - 1", {"type": "derived"},
                                 "needs 8 quarters with positive prior-year EPS")
    m["pe_ttm"] = metric(price[1] / eps if price and eps and eps > 0 else None, "x", eps_period,
                         "Price / diluted EPS TTM", {"type": "derived"}, "EPS missing or not positive")
    m["net_income_ttm"] = metric(ni, "USD", period, "Sum of last 4 quarters", src(t["net_income"], flow_tags["net_income"]))
    m["net_income_latest_quarter"] = metric(val(latest_q["net_income"]), "USD",
                                            latest_q["net_income"]["end"] if latest_q["net_income"] else None,
                                            "Most recent quarter", src(latest_q["net_income"], flow_tags["net_income"]))
    m["operating_margin"] = metric(opi / rev * 100 if opi is not None and rev else None, "%", period,
                                   opi_note + " TTM / revenue TTM", src(t["operating_income"], flow_tags["operating_income"], "derived"))
    gp, gp_note, gp_src = val(t["gross_profit"]), "Gross profit TTM / revenue TTM", src(t["gross_profit"], flow_tags["gross_profit"], "derived")
    if gp is None and rev and val(t["cost_of_revenue"]) is not None:
        gp, gp_note = rev - val(t["cost_of_revenue"]), "(Revenue - cost of sales) TTM / revenue TTM"
        gp_src = src(t["cost_of_revenue"], flow_tags["cost_of_revenue"], "derived")
    m["gross_margin"] = metric(gp / rev * 100 if gp is not None and rev else None, "%", period, gp_note, gp_src)
    cfo, capex = val(t["cfo"]), val(t["capex"])
    if t["cfo"] and t["capex"] and t["capex"]["end"] != t["cfo"]["end"]:
        warnings.append("free cash flow: capex and operating cash flow cover different periods; FCF not computed")
        capex = None
    m["free_cash_flow_ttm"] = metric(cfo - capex if cfo is not None and capex is not None else None, "USD",
                                     f"TTM to {t['cfo']['end']}" if t["cfo"] else None,
                                     "Operating cash flow TTM - capital expenditure TTM", src(t["cfo"], flow_tags["cfo"], "derived"))

    # balance sheet
    def iv(k):
        return inst[k]["val"] if inst[k] else None
    debt = iv("debt_total")
    debt_note = "LongTermDebt (incl. current portion)"
    if debt is None and (iv("debt_noncurrent") is not None or iv("debt_current") is not None):
        debt = (iv("debt_noncurrent") or 0) + (iv("debt_current") or 0)
        debt_note = "Noncurrent + current long-term debt"
    if debt is not None and iv("commercial_paper"):
        debt += iv("commercial_paper")
        debt_note += " + short-term borrowings"
    if debt is None and inst_tags["debt_total"] is None and inst_tags["debt_noncurrent"] is None:
        debt = 0.0
        debt_note = "No debt tags reported; treated as 0"
        warnings.append("debt: company reports no debt tags; treated as zero (check leases)")
    cash = (iv("cash") or 0) + (iv("short_investments") or 0) if iv("cash") is not None else None
    equity = iv("equity")
    bs_src = src(inst["equity"] or inst["cash"], inst_tags["equity"] or inst_tags["cash"])
    m["total_debt"] = metric(debt, "USD", inst["equity"]["end"] if inst["equity"] else None, debt_note + " (leases excluded)", bs_src)
    m["cash_and_short_investments"] = metric(cash, "USD", bs_src["period_end"] if bs_src else None, "Cash + short-term investments", bs_src)
    m["book_equity"] = metric(equity, "USD", bs_src["period_end"] if bs_src else None, "Stockholders' equity", src(inst["equity"], inst_tags["equity"]))
    dna = val(t["dna"])
    ebitda = opi + dna if opi is not None and dna is not None else None
    m["ebitda_ttm"] = metric(ebitda, "USD", period, "Operating income TTM + depreciation & amortization TTM",
                             src(t["dna"], flow_tags["dna"], "derived"))
    net_debt = debt - cash if debt is not None and cash is not None else None
    m["net_debt"] = metric(net_debt, "USD", bs_src["period_end"] if bs_src else None, "Total debt - cash and short-term investments", bs_src)
    nde = None
    if net_debt is not None and ebitda is not None:
        nde = net_debt / ebitda if ebitda > 0 else (float("-inf") if net_debt <= 0 else None)
    m["net_debt_to_ebitda"] = metric(None if nde in (None, float("-inf")) else nde, "x", period, "Net debt / EBITDA TTM",
                                     {"type": "derived"}, "net cash with non-positive EBITDA" if nde == float("-inf") else "EBITDA not positive or missing")
    if nde == float("-inf"):
        m["net_debt_to_ebitda"]["note"] = "net cash"
    intr = val(t["interest"])
    m["interest_coverage"] = metric(opi / intr if opi is not None and intr else None, "x", period,
                                    "Operating income TTM / interest expense TTM", src(t["interest"], flow_tags["interest"], "derived"),
                                    "no interest expense reported" if not intr else None)
    invested = (debt or 0) + equity - (cash or 0) if equity is not None else None
    m["roic"] = metric(opi * (1 - TAX_RATE) / invested * 100 if opi is not None and invested and invested > 0 else None, "%", period,
                       f"Operating income TTM x (1 - {TAX_RATE:.0%} assumed tax) / (debt + equity - cash)", {"type": "derived"},
                       "invested capital not positive or missing")
    m["shares_outstanding"] = metric(shares["val"] if shares else None, "shares", shares["end"] if shares else None,
                                     "Cover-page shares outstanding (all classes)", src(shares, shares["tag"]) if shares else None)
    m["market_cap"] = metric(price[1] * shares["val"] if price and shares else None, "USD", price[0] if price else None,
                             "Price x shares outstanding", {"type": "derived"})

    # one-year monthly closes for charts
    monthly = {}
    for d, c in prices[-260:]:
        monthly[d[:7]] = (d, c)
    history = [{"date": d, "close": c} for d, c in list(monthly.values())[-13:]]

    latest_filed = max((x.get("filed", "") for x in t.values() if x), default=None)
    latest_period = t["revenue"]["end"] if t["revenue"] else None
    behind = False
    if latest_period:
        p_age = (date.today() - date.fromisoformat(latest_period)).days
        # Companies usually announce results 3-6 weeks after a quarter ends but file the
        # official 10-Q/10-K (the source of this data) up to ~6 weeks after, sometimes later.
        if p_age > 100:
            behind = True
            warnings.append(f"possibly_behind: latest quarter in SEC data ended {latest_period} ({p_age} days ago); "
                            "a newer quarter may already be announced but not yet filed")
    if latest_filed:
        age = (date.today() - date.fromisoformat(latest_filed)).days
        if age > 120:
            warnings.append(f"stale: latest filing is {age} days old")

    diagnostics = {}
    keywords = {"operating_income": ["OperatingIncome", "IncomeLossFromContinuingOperationsBefore"],
                "capex": ["PaymentsToAcquire", "PropertyPlant"], "cfo": ["NetCashProvidedBy"],
                "dna": ["Depreciation", "Amortization"], "interest": ["InterestExpense"],
                "gross_profit": ["GrossProfit", "CostOfRevenue", "CostOfGoods"], "revenue": ["Revenue", "Sales"]}
    for k in FLOW_KEYS:
        if t.get(k) is None:
            present = [tg for tg in facts.get("us-gaap", {}) if any(w in tg for w in keywords.get(k, [k]))]
            diagnostics[k] = {"tried": TAGS[k], "chosen": flow_tags[k],
                              "quarters_found": sorted(flows[k])[-6:], "similar_tags_in_filing": sorted(present)[:25]}
    for k in ("equity", "cash", "debt_total"):
        if inst[k] is None:
            diagnostics[k] = {"tried": TAGS[k], "chosen": inst_tags[k]}

    return {
        "ticker": ticker, "cik": cik, "name": name,
        "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "latest_filing": latest_filed,
        "latest_quarter_end": latest_period,
        "possibly_behind": behind,
        "metrics": m, "price_history_monthly": history, "warnings": warnings, "diagnostics": diagnostics,
        "sources": {"fundamentals": f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json",
                    "filings": f"https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={cik}&type=10-&dateb=&owner=include&count=40",
                    "prices": price_provider},
    }


# ---------------------------------------------------------------- main

def tickers_to_run() -> list[str]:
    names = set()
    if TICKER_FILE.exists():
        for line in TICKER_FILE.read_text().splitlines():
            line = line.split("#")[0].strip().upper()
            if line:
                names.add(line)
    if REPORT_DIR.exists():  # every ticker ALPHA has reported on stays fresh too
        names.update(p.stem.upper() for p in REPORT_DIR.glob("*.json"))
    return sorted(names)


def main(argv: list[str]) -> int:
    tickers = [a.upper() for a in argv] or tickers_to_run()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    cik_map = load_cik_map()
    summary = []
    for tk in tickers:
        try:
            if tk not in cik_map:
                summary.append((tk, "skipped: not an SEC filer (ETF or foreign issuer?)"))
                continue
            cik, name = cik_map[tk]
            facts = load_company_facts(cik)
            prices, provider, perrs = load_prices(tk)
            for e in perrs:
                print(f"{tk}: price source failed: {e}", file=sys.stderr)
            out = compute(tk, cik, name, facts, prices, provider, perrs)
            (OUT_DIR / f"{tk}.json").write_text(json.dumps(out, indent=2) + "\n")
            pe = out["metrics"]["pe_ttm"]["value"]
            summary.append((tk, f"ok  P/E {pe:.1f}" if pe else "ok  P/E n/a"))
        except Exception as e:  # one bad ticker never stops the others
            summary.append((tk, f"ERROR {e}"))
    for tk, s in summary:
        print(f"{tk:8s} {s}")
    index = {"updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
             "tickers": sorted(p.stem for p in OUT_DIR.glob("*.json") if p.stem != "index")}
    (OUT_DIR / "index.json").write_text(json.dumps(index, indent=2) + "\n")
    errors = [(tk, s) for tk, s in summary if s.startswith("ERROR")]
    for tk, s in errors:  # shows as a yellow warning on the GitHub Actions run page
        print(f"::warning::{tk}: {s}")
    # fail the job (and skip saving) only if every ticker failed; one bad ticker never blocks the rest
    return 1 if summary and len(errors) == len(summary) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
