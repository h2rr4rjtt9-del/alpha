"""ALPHA factor lab (backtest plan, step 1).

Question it answers: if you hold the US stock market and tilt toward well-known
"factors" (small companies, cheap companies, profitable companies, conservative
investers, recent winners), which tilts actually helped, and does the winning
mix still work on years it has never seen?

Data: Kenneth R. French Data Library, free monthly factor returns (Reported):
  - Fama/French 5 factors (2x3): Mkt-RF, SMB, HML, RMW, CMA, RF
  - Momentum factor: Mom
Values are monthly percent returns.

Method (kept deliberately simple so it can be explained in one breath):
  1. A "mix" = the market return plus an equal-weight average of the chosen
     long-short factor tilts. "Market only" is the benchmark.
  2. On the TRAINING years (1963-07 to 2010-12) only:
       - measure each factor on its own (average return, t-stat);
       - start from all five tilts, remove one at a time, and record how much
         the Sharpe ratio, yearly return and worst drop change (leave-one-out);
       - keep a factor only if removing it hurts the Sharpe ratio AND its own
         t-stat is above 3.0 (Harvey, Liu & Zhu 2016).
  3. Test the kept mix ONCE on the TEST years (2011-01 to the latest month)
     against market only. That second number is the one to trust.

Limits (written into the output too): the factors are paper long-short
portfolios with no trading costs, fees or taxes, so real-world results would be
lower. Published factors tend to weaken after publication (McLean & Pontiff 2016).

Runs on GitHub Actions (see .github/workflows/factor-lab.yml); the Claude
workspace cannot reach the French data site. Standard library only.
Output: data/factor-lab.json
"""

from __future__ import annotations

import csv
import io
import json
import math
import sys
import urllib.request
import zipfile
from datetime import datetime, timezone
from itertools import combinations
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT_FILE = ROOT / "data" / "factor-lab.json"

BASE_URL = "https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/"
FF5_FILE = "F-F_Research_Data_5_Factors_2x3_CSV.zip"
MOM_FILE = "F-F_Momentum_Factor_CSV.zip"
SOURCE_PAGE = "https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/data_library.html"

TRAIN = ("196307", "201012")
TEST_START = "201101"
T_STAT_BAR = 3.0

# Plain-language names shown on the dashboard.
FACTORS = {
    "SMB": "Size (small beats big)",
    "HML": "Value (cheap beats expensive)",
    "RMW": "Profitability (profitable beats weak)",
    "CMA": "Investment (conservative beats aggressive)",
    "Mom": "Momentum (recent winners keep winning)",
}


# ---------------------------------------------------------------- download + parse

def download(name: str) -> str:
    """Fetch one zipped CSV from the French library and return its text."""
    req = urllib.request.Request(BASE_URL + name, headers={"User-Agent": "ALPHA research project"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        raw = resp.read()
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        inner = zf.namelist()[0]
        return zf.read(inner).decode("latin-1")


def parse_monthly(text: str) -> dict[str, dict[str, float]]:
    """Read the MONTHLY block of a French CSV.

    The files have a few lines of notes, a header row whose first cell is empty,
    rows like "196307,  -0.39, ...", then an "Annual Factors" block we skip.
    Returns {"YYYYMM": {"Mkt-RF": -0.0039, ...}} as decimals (percent / 100).
    Missing values (-99.99 or -999) are left out.
    """
    rows = list(csv.reader(io.StringIO(text)))
    header = None
    out: dict[str, dict[str, float]] = {}
    for row in rows:
        cells = [c.strip() for c in row]
        if header is None:
            if len(cells) > 1 and cells[0] == "" and all(cells[1:]):
                header = cells[1:]
            continue
        if not cells or not cells[0]:
            if out:
                break  # blank line after the monthly block
            continue
        key = cells[0]
        if not (len(key) == 6 and key.isdigit()):
            if out:
                break  # reached the annual block
            continue
        values = {}
        for name, val in zip(header, cells[1:]):
            try:
                num = float(val)
            except ValueError:
                continue
            if num <= -99.99:
                continue
            values[name] = num / 100.0
        out[key] = values
    if not out:
        raise ValueError("No monthly rows found; the file layout may have changed.")
    return out


def merge(ff5: dict, mom: dict) -> list[dict]:
    """Join the two files on month; keep only months that have every series."""
    needed = ["Mkt-RF", "RF", *FACTORS]
    months = []
    for ym in sorted(set(ff5) & set(mom)):
        row = {"ym": ym, **ff5[ym], **mom[ym]}
        if all(k in row for k in needed):
            months.append(row)
    return months


# ---------------------------------------------------------------- statistics

def mix_returns(months: list[dict], tilts: tuple[str, ...]) -> list[float]:
    """Total monthly return of: market + equal-weight average of the chosen tilts."""
    out = []
    for m in months:
        r = m["RF"] + m["Mkt-RF"]
        if tilts:
            r += sum(m[f] for f in tilts) / len(tilts)
        out.append(r)
    return out


def mean(xs):
    return sum(xs) / len(xs)


def stdev(xs):
    mu = mean(xs)
    return math.sqrt(sum((x - mu) ** 2 for x in xs) / (len(xs) - 1))


def t_stat(xs) -> float:
    """t-stat of the average monthly return being above zero."""
    sd = stdev(xs)
    return mean(xs) / (sd / math.sqrt(len(xs))) if sd > 0 else 0.0


def summarize(returns: list[float], rf: list[float]) -> dict:
    """Yearly return (CAGR), volatility, Sharpe ratio, worst drop, growth of $1."""
    growth = 1.0
    peak = 1.0
    worst = 0.0
    for r in returns:
        growth *= 1 + r
        peak = max(peak, growth)
        worst = min(worst, growth / peak - 1)
    years = len(returns) / 12
    excess = [r - f for r, f in zip(returns, rf)]
    sd = stdev(excess)
    return {
        "cagr": round(growth ** (1 / years) - 1, 4),
        "volatility": round(stdev(returns) * math.sqrt(12), 4),
        "sharpe": round(mean(excess) / sd * math.sqrt(12), 3) if sd > 0 else None,
        "max_drawdown": round(worst, 4),
        "growth_of_1": round(growth, 2),
        "months": len(returns),
    }


def run(months: list[dict]) -> dict:
    train = [m for m in months if TRAIN[0] <= m["ym"] <= TRAIN[1]]
    test = [m for m in months if m["ym"] >= TEST_START]
    if len(train) < 120 or len(test) < 24:
        raise ValueError(f"Not enough data: {len(train)} training months, {len(test)} test months.")
    rf_tr = [m["RF"] for m in train]
    rf_te = [m["RF"] for m in test]
    all_tilts = tuple(FACTORS)

    # 1. Each factor on its own (training years only)
    single = {}
    for f, label in FACTORS.items():
        xs = [m[f] for m in train]
        single[f] = {
            "label": label,
            "avg_monthly_premium": round(mean(xs), 5),
            "yearly_premium": round(mean(xs) * 12, 4),
            "t_stat": round(t_stat(xs), 2),
            "passes_t_bar": t_stat(xs) > T_STAT_BAR,
        }

    # 2. Leave one out, starting from all five tilts
    market_tr = summarize(mix_returns(train, ()), rf_tr)
    full_tr = summarize(mix_returns(train, all_tilts), rf_tr)
    loo = {}
    for f in all_tilts:
        rest = tuple(x for x in all_tilts if x != f)
        s = summarize(mix_returns(train, rest), rf_tr)
        loo[f] = {
            "label": FACTORS[f],
            "without_it": s,
            "sharpe_change_if_removed": round(s["sharpe"] - full_tr["sharpe"], 3),
            "cagr_change_if_removed": round(s["cagr"] - full_tr["cagr"], 4),
            "drawdown_change_if_removed": round(s["max_drawdown"] - full_tr["max_drawdown"], 4),
        }
    ranking = sorted(all_tilts, key=lambda f: loo[f]["sharpe_change_if_removed"])
    kept = tuple(f for f in all_tilts
                 if loo[f]["sharpe_change_if_removed"] < 0 and single[f]["passes_t_bar"])

    # Every combination, for the future "what if" page (training years)
    combos = []
    for k in range(0, len(all_tilts) + 1):
        for c in combinations(all_tilts, k):
            combos.append({"tilts": list(c), **summarize(mix_returns(train, c), rf_tr)})
    best_by_sharpe = max(combos, key=lambda c: c["sharpe"] or -9)

    # 3. One look at the unseen years
    market_te = summarize(mix_returns(test, ()), rf_te)
    kept_te = summarize(mix_returns(test, kept), rf_te)

    return {
        "train": {
            "period": f"{train[0]['ym']}–{train[-1]['ym']}",
            "single_factor": single,
            "market_only": market_tr,
            "all_five_tilts": full_tr,
            "leave_one_out": loo,
            "most_important_first": ranking,
            "kept_tilts": list(kept),
            "kept_mix": summarize(mix_returns(train, kept), rf_tr),
            "all_combinations": combos,
            "best_combination_by_sharpe": best_by_sharpe["tilts"],
        },
        "test": {
            "period": f"{test[0]['ym']}–{test[-1]['ym']}",
            "market_only": market_te,
            "kept_mix": kept_te,
            "beat_market_on_sharpe": (kept_te["sharpe"] or 0) > (market_te["sharpe"] or 0),
            "beat_market_on_cagr": kept_te["cagr"] > market_te["cagr"],
        },
    }


# ---------------------------------------------------------------- main

def main() -> int:
    print("Downloading Fama/French 5 factors and momentum...")
    ff5 = parse_monthly(download(FF5_FILE))
    mom = parse_monthly(download(MOM_FILE))
    months = merge(ff5, mom)
    print(f"{len(months)} months: {months[0]['ym']} to {months[-1]['ym']}")
    result = run(months)
    report = {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "source": {
            "name": "Kenneth R. French Data Library",
            "url": SOURCE_PAGE,
            "files": [FF5_FILE, MOM_FILE],
            "label": "Reported (factor returns); everything else Derived",
            "last_month": months[-1]["ym"],
        },
        "method": ("Mix = market + equal-weight average of chosen factor tilts. Tilts kept only if "
                   f"removing them lowers the training Sharpe ratio and their t-stat > {T_STAT_BAR}. "
                   "Chosen on training years, tested once on later years."),
        "limits": [
            "Factor portfolios are on paper: no trading costs, fees or taxes.",
            "Long-short factors need shorting, which most individual investors can't do cheaply.",
            "Published factors earn less after publication (McLean & Pontiff 2016).",
            "Past results do not predict future results. Research, not financial advice.",
        ],
        **result,
    }
    OUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    OUT_FILE.write_text(json.dumps(report, indent=2) + "\n")
    tr, te = result["train"], result["test"]
    print("Most important (training):", ", ".join(tr["most_important_first"]))
    print("Kept:", tr["kept_tilts"] or "none")
    print(f"Test {te['period']}: kept mix Sharpe {te['kept_mix']['sharpe']} "
          f"vs market {te['market_only']['sharpe']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
