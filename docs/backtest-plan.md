# Backtest plan

Idea: test investing methods on past data, honestly, and show the result on the dashboard.

## Guardrails (apply to every step)
- Use only information that was public on each date.
- Require strong evidence (t-stat > 3.0, Harvey, Liu & Zhu 2016).
- Published signals earn less after publication (McLean & Pontiff 2016).
- Count and show everything we couldn't test, instead of quietly dropping it.

## Step 1: Factor lab (done, live 2026-12-09)
Kenneth French factor data. Picked styles on 1963–2010, tested once on 2011–2026. Kept Value, Investment, Momentum; small edge over the market before costs. Code: `pipeline/factor_lab.py`. Dashboard: "Factor lab" panel.

## Step 2: Rulebook backtest (started 2026-12-09)

**Question:** If ALPHA's rulebook had been run every quarter since 2011, would its BUY stocks have beaten the S&P 500 over the next 12 months, and would its REJECT stocks have lagged?

**Rules are frozen.** We test the rulebook as it stands on 2026-12-09 and don't change it to fit the results. Because nothing is tuned, the whole 2011–2026 period counts as an honest test. If we ever change a rule because of these results, the new rule only counts on data after the change.

**Choices (decided 2026-12-09):**
| What | Choice | Why |
|---|---|---|
| Stocks tested | S&P 500 members *as they were* on each test date | Includes companies that later left (bought, shrank, went bust); today's list would only test survivors |
| Membership source | github.com/fja05680/sp500 historical components (data to 2026-08-18 at first run) | Free, kept up to date, goes back to 1996 |
| Test dates | 15th of Mar, Jun, Sep, Dec, 2011 to latest (62 dates) | SEC XBRL data starts 2009; rules need 1 year of history for growth plus trailing 12 months |
| Company figures | SEC EDGAR company-facts, keeping only filings whose *filed* date is before the test date | Point-in-time: no peeking at numbers published later or at later restatements |
| Prices | Free source (Yahoo via `yfinance`) in GitHub Actions | Owner chose free first. Known gap: free sources often lack companies that left the index |
| Benchmark | S&P 500 total return (SPY) over the same 12 months | Same comparison as the live track record |
| Costs | None modelled; stated as a limit | Keep it simple; one trade per stock per quarter |

**Known biases, shown on the dashboard:**
1. *Missing departed companies.* Any stock we can't price or can't match to SEC is counted and shown (e.g. "212 of 819 tickers missing"). These are mostly companies that left, often after doing badly, so results will look somewhat better than reality.
2. *Old tickers.* Tickers get reused (a new company takes an old symbol). We match tickers to SEC company IDs and flag doubtful matches.
3. *Rules without data.* "P/E below own 5-year average" and "P/E below peer median" need extra history; when missing, the existing "available weight" rule handles it, as in live verdicts.
4. *Overlapping periods.* Quarterly dates with 12-month returns overlap, which inflates confidence. The t-stat uses one date per year (non-overlapping).

**Success bar (set before seeing results):** average 12-month return of BUY stocks minus S&P 500 > 0 with t-stat > 3.0 on non-overlapping years. REJECT minus S&P 500 < 0 counts as supporting evidence. Anything weaker is reported as "no reliable edge". That's still a result worth showing.

**Sessions (about 1 hour each):**
1. ✅ Universe: who was in the index on each test date (`pipeline/universe.py`, 6 tests). Result: 62 dates, 497–506 members each, 819 tickers in total, 323 no longer in the index.
2. Match tickers to SEC company IDs (CIK). Run in GitHub Actions; report how many matched.
3. Point-in-time figures from SEC filings for each stock and date.
4. Prices and 12-month returns; apply the rulebook → BUY/WATCH/REJECT per stock per date.
5. Results file + dashboard panel ("Rulebook backtest"), with the bias counts shown.

## Step 3: "What if" page
Choose a method and start year → growth vs S&P 500, worst drop. Reuses factor lab combinations and, later, backtest results.
