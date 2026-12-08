# ALPHA – AI investment research agent

ALPHA takes a stock or ETF ticker, gathers its financial data, scores it against a written rulebook and returns **BUY**, **WATCH** or **REJECT**, showing exactly which rules passed and failed. Every verdict is logged to a public journal, and returns are measured against the S&P 500, so the system is judged on its record.

**Live dashboard:** https://h2rr4rjtt9-del.github.io/alpha/ ([demo with sample data](https://h2rr4rjtt9-del.github.io/alpha/?demo=1#NWND))

Type any analyzed ticker into the dashboard to see its full report: verdict, score, every rule against its limit, what would change the verdict, and the agent's own counter-arguments.

## How it works

| Part | What it does |
| --- | --- |
| Rulebook | Hard rules (e.g. P/E below 35x, positive GAAP earnings and free cash flow) can block a BUY. Soft rules (revenue and EPS growth above 15%, ROIC above 15%, margins, debt, valuation vs history and peers) carry weights that add up to a 0–100 score. |
| Verdict logic | A failed dealbreaker gives REJECT. A fixable failure, such as valuation, gives WATCH, with a measurable condition (for example the price at which P/E reaches 35x). Otherwise the score decides: 70+ BUY, 50–69 WATCH, below 50 REJECT. |
| Data | Figures come from primary sources (SEC filings, company investor relations) with their period and date. Missing or conflicting data is marked UNAVAILABLE and never counts as a pass. |
| AI | Claude gathers sources, writes the explanation and runs a "challenge mode" that argues against its own conclusion. |
| Delivery | A weekday watchlist report and on-demand ticker checks by iMessage (via Inkbox), plus this dashboard. |
| Reports | `data/reports/<TICKER>.json` holds the latest full report for each analyzed ticker, rendered by the dashboard. |
| Journal | `data/journal.csv` records every call: date, ticker, verdict, score, price and main reason. A monthly job fills in the return since the call and the S&P 500's return over the same period. |

## Design principles

1. **Rules decide, AI explains.** The verdict follows a fixed, published rulebook, so the same inputs give the same answer.
2. **No invented numbers.** Every figure carries a source and date; unverifiable data is shown as unavailable.
3. **Self-challenge.** Each analysis lists the strongest reasons it could be wrong.
4. **Accountability.** Every call is logged and scored against the market, losses included.

## Roadmap

- [x] Rulebook and verdict logic
- [x] iMessage delivery and daily watchlist report
- [x] Public journal and dashboard
- [ ] Python rule engine with unit tests, replacing web-search figures with FMP and SEC EDGAR data
- [ ] Accuracy evaluation: ALPHA's figures vs SEC filings
- [ ] Price alerts for WATCH conditions; earnings-day re-checks
- [ ] ETF rulebook and industry templates (banks, REITs)

## Disclaimer

A personal research project, not financial advice. ALPHA never executes trades. Figures can be wrong or out of date, and past results do not predict future results.
