# Backtest and factor-ablation plan (next up)

Idea: test well-known investing methods on past data, remove one factor at a time to see which matters most, keep the best, and show a "what if" result.

## Guardrails
- Pick the winner on older data (1963–2010); test it once on unseen recent data (2011–2026). Trust only the second number.
- Published signals earn ~26% less out of sample and ~58% less after publication (McLean & Pontiff 2016).
- Require strong evidence (t-stat > 3.0, Harvey, Liu & Zhu 2016).
- Use only filings public on each date; note survivorship bias when using today's index list.

## Steps
1. **Factor lab**: Kenneth French data library (free monthly factor returns: market, size, value, profitability, investment, momentum). Combine factors, leave one out at a time, measure return and drawdown change. Runs in GitHub Actions (workspace can't reach the site).
2. **Rulebook backtest**: apply ALPHA's BUY/WATCH/REJECT rules to point-in-time SEC data across hundreds of stocks.
3. **"What if" page**: choose method, start year, amount → growth vs S&P 500, worst drop, most important factor.

Status (2026-12-09): step 1 code written and tested on fake data (`pipeline/factor_lab.py`, `pipeline/test_factor_lab.py`, `.github/workflows/factor-lab.yml`). Not yet committed or run on real data. Next: commit, run "Factor lab" from the Actions tab, review `data/factor-lab.json`, then add a dashboard panel.
