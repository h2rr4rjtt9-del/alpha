# ALPHA – stock research agent with a public track record

ALPHA scores stocks against a fixed, published rulebook and returns **BUY**, **WATCH** or **REJECT**, showing exactly which rules passed and failed. Every verdict is logged to a public journal and measured against the S&P 500, so the system is judged on its record, losses included.

**Live dashboard:** https://h2rr4rjtt9-del.github.io/alpha/ ([demo with sample data](https://h2rr4rjtt9-del.github.io/alpha/?demo=1#NWND))

## How it works

Every weekday night a GitHub Actions job runs the whole pipeline:

1. **Fetch** (`pipeline/fetch.py`): pulls each company's filings from the SEC EDGAR XBRL API and its latest closing price (Financial Modeling Prep, with Yahoo Finance and stooq as fallbacks). Builds trailing-12-month figures from quarterly data and computes P/E, growth, ROIC, margins, free cash flow and leverage. Each figure keeps its source filing, period and formula.
2. **Score** (`pipeline/score.py`): applies the rulebook in code and writes a full report per stock plus a journal row whenever a verdict changes. Same inputs, same answer, every time.
3. **Publish**: the results are committed to this repository, and the static dashboard (`index.html`) reads them directly.

| Part | What it does |
| --- | --- |
| Rulebook | Hard rules (P/E below 35x, positive GAAP earnings and free cash flow) can block a BUY. Soft rules (revenue and EPS growth above 15%, ROIC above 15%, operating margin above 20%, net debt/EBITDA below 2x, valuation vs history and peers) carry weights that add up to a 0–100 score. |
| Verdict logic | A failed dealbreaker gives REJECT. A fixable failure, such as valuation, gives WATCH with a measurable condition (for example the price at which P/E reaches 35x). Otherwise the score decides: 70+ BUY, 50–69 WATCH, below 50 REJECT. |
| Missing data | A figure that can't be computed is marked UNAVAILABLE and never counts as a pass. |
| Reports | `data/reports/<TICKER>.json`: latest verdict, every rule against its limit, sources. |
| Journal | `data/journal.csv`: every call with date, price and main reason; returns vs the S&P 500 are filled in over time. |
| Delivery | A weekday watchlist summary by iMessage (a Claude scheduled task that reads the published reports), plus this dashboard. Any other ticker can be checked on demand in a Claude chat using the same rulebook. |
| Factor lab | `pipeline/factor_lab.py`: tests which academic factors (Fama/French + momentum) would have improved a market portfolio since 1963, picked on 1963–2010 and tested once on 2011–today. |

## Design principles

1. **Code decides, AI assists.** Verdicts come from tested code, not from a language model. AI helps build the project and analyzes stocks outside the watchlist on request, clearly labelled as AI analysis.
2. **No invented numbers.** Every figure carries a source and date; unverifiable data is shown as unavailable.
3. **Self-challenge.** Each report lists the main ways its verdict could be wrong.
4. **Accountability.** Every call is logged and scored against the market.

## Tests

52 unit tests cover the SEC data handling, the rules engine, the track record, the factor lab and the backtest universe. They run before every nightly update:

```
python -m unittest discover -s pipeline -p "test_*.py"
```

## Roadmap (Version 1)

- [x] Rulebook and verdict logic
- [x] Nightly SEC + price pipeline with tests
- [x] Rules engine in code, verdicts published nightly
- [x] Dashboard and daily iMessage summary
- [x] Factor lab
- [x] Track record: returns vs the S&P 500 filled automatically every night once a call is 4 weeks old
- [ ] Backtest of the rulebook on S&P 500 members, 2011 to today
- [ ] Rules for P/E vs own 5-year average and vs peers
- [ ] "How it works" methodology page

## Disclaimer

A personal research project, not financial advice. ALPHA never executes trades. Figures can be wrong or out of date, and past results do not predict future results.
