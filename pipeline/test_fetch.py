"""Tests for the ALPHA data pipeline's calculations, using a small made-up company.

Run with:  python -m unittest pipeline/test_fetch.py
No network needed: the SEC data and prices are fixtures defined below.
"""

import unittest

from unittest import mock

import fetch
from fetch import clean_closes, compute, quarterly_series, ttm


def q(start, end, val, form="10-Q", filed=None, fy=None):
    return {"start": start, "end": end, "val": val, "form": form, "filed": filed or end, "accn": f"acc-{end}"}


def i(end, val, form="10-Q"):
    return {"end": end, "val": val, "form": form, "filed": end, "accn": f"acc-{end}"}


# Revenue: 3-month quarters plus an annual total (no YTD columns) -> Q4 = annual - Q1..Q3
REVENUE = [
    q("2024-01-01", "2024-03-31", 80), q("2024-04-01", "2024-06-30", 85), q("2024-07-01", "2024-09-30", 95),
    q("2024-01-01", "2024-12-31", 360, "10-K"),
    q("2025-01-01", "2025-03-31", 100), q("2025-04-01", "2025-06-30", 110), q("2025-07-01", "2025-09-30", 120),
    q("2025-01-01", "2025-12-31", 460, "10-K"),
    q("2026-01-01", "2026-03-31", 140), q("2026-04-01", "2026-06-30", 150), q("2026-07-01", "2026-09-30", 160),
]
# Operating cash flow: year-to-date only (3, 6, 9, 12 months), as cash-flow statements are reported
CFO = [
    q("2025-01-01", "2025-03-31", 30), q("2025-01-01", "2025-06-30", 70), q("2025-01-01", "2025-09-30", 110),
    q("2025-01-01", "2025-12-31", 160, "10-K"),
    q("2026-01-01", "2026-03-31", 45), q("2026-01-01", "2026-06-30", 95), q("2026-01-01", "2026-09-30", 150),
]
CAPEX = [
    q("2025-01-01", "2025-03-31", 5), q("2025-01-01", "2025-06-30", 10), q("2025-01-01", "2025-09-30", 15),
    q("2025-01-01", "2025-12-31", 20, "10-K"),
    q("2026-01-01", "2026-03-31", 6), q("2026-01-01", "2026-06-30", 12), q("2026-01-01", "2026-09-30", 18),
]
NET_INCOME = [  # quarterly + YTD columns, like a real 10-Q
    q("2024-10-01", "2024-12-31", 18), q("2025-01-01", "2025-03-31", 20), q("2025-04-01", "2025-06-30", 22),
    q("2025-07-01", "2025-09-30", 24), q("2025-01-01", "2025-12-31", 92, "10-K"),
    q("2026-01-01", "2026-03-31", 30), q("2026-01-01", "2026-06-30", 62), q("2026-01-01", "2026-09-30", 96),
    q("2024-01-01", "2024-03-31", 15), q("2024-04-01", "2024-06-30", 16), q("2024-07-01", "2024-09-30", 17),
]
OP_INCOME = [q("2025-10-01", "2025-12-31", 40), q("2026-01-01", "2026-03-31", 42), q("2026-04-01", "2026-06-30", 45),
             q("2026-07-01", "2026-09-30", 48)]
DNA = [q("2025-10-01", "2025-12-31", 5), q("2026-01-01", "2026-03-31", 5), q("2026-04-01", "2026-06-30", 5),
       q("2026-07-01", "2026-09-30", 5)]
INTEREST = [q("2025-10-01", "2025-12-31", 2), q("2026-01-01", "2026-03-31", 2), q("2026-04-01", "2026-06-30", 2),
            q("2026-07-01", "2026-09-30", 2)]
SHARES = [q("2026-07-01", "2026-09-30", 10.0), q("2025-07-01", "2025-09-30", 10.0)]

FACTS = {"facts": {
    "us-gaap": {
        "Revenues": {"units": {"USD": REVENUE}},
        "NetCashProvidedByUsedInOperatingActivities": {"units": {"USD": CFO}},
        "PaymentsToAcquirePropertyPlantAndEquipment": {"units": {"USD": CAPEX}},
        "NetIncomeLoss": {"units": {"USD": NET_INCOME}},
        "OperatingIncomeLoss": {"units": {"USD": OP_INCOME}},
        "DepreciationDepletionAndAmortization": {"units": {"USD": DNA}},
        "InterestExpense": {"units": {"USD": INTEREST}},
        "WeightedAverageNumberOfDilutedSharesOutstanding": {"units": {"shares": SHARES}},
        "StockholdersEquity": {"units": {"USD": [i("2025-12-31", 300, "10-K"), i("2026-09-30", 400)]}},
        "CashAndCashEquivalentsAtCarryingValue": {"units": {"USD": [i("2026-09-30", 50)]}},
        "LongTermDebt": {"units": {"USD": [i("2026-09-30", 150)]}},
    },
    "dei": {"EntityCommonStockSharesOutstanding": {"units": {"shares": [
        {"end": "2026-10-20", "val": 10.0, "form": "10-Q", "filed": "2026-10-25", "accn": "acc-x"}]}}},
}}
PRICES = [("2026-12-04", 400.0), ("2026-12-07", 410.0)]


class QuarterTests(unittest.TestCase):
    def test_q4_from_annual_minus_three_quarters(self):
        qs = quarterly_series(REVENUE)
        self.assertEqual(qs["2025-12-31"]["val"], 130)      # 460 - 100 - 110 - 120
        self.assertTrue(qs["2025-12-31"]["derived"])
        self.assertEqual(qs["2024-12-31"]["val"], 100)      # 360 - 80 - 85 - 95

    def test_quarters_from_year_to_date(self):
        qs = quarterly_series(CFO)
        self.assertEqual([qs[e]["val"] for e in sorted(qs)], [30, 40, 40, 50, 45, 50, 55])

    def test_ttm(self):
        self.assertEqual(ttm(quarterly_series(REVENUE))["val"], 580)            # 130+140+150+160
        self.assertEqual(ttm(quarterly_series(REVENUE), offset=4)["val"], 430)  # 100+100+110+120

    def test_restated_value_wins(self):
        items = [q("2026-01-01", "2026-03-31", 10, filed="2026-04-30"), q("2026-01-01", "2026-03-31", 12, filed="2026-08-01")]
        self.assertEqual(quarterly_series(items)["2026-03-31"]["val"], 12)


class MetricTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = compute("TEST", 1, "Test Co", FACTS, PRICES)["metrics"]

    def v(self, k):
        return self.m[k]["value"]

    def test_growth_and_margins(self):
        self.assertAlmostEqual(self.v("revenue_growth_yoy"), (580 / 430 - 1) * 100, places=4)
        self.assertAlmostEqual(self.v("operating_margin"), 175 / 580 * 100, places=4)

    def test_eps_and_pe(self):
        # NI TTM = Q4'25 (92-20-22-24=26) + 30 + 32 + 34 = 122 ; shares 10 -> EPS 12.2
        self.assertAlmostEqual(self.v("net_income_ttm"), 122)
        self.assertAlmostEqual(self.v("eps_diluted_ttm"), 12.2)
        self.assertAlmostEqual(self.v("pe_ttm"), 410 / 12.2, places=4)
        # prior NI TTM = 18+20+22+24 = 84 -> EPS 8.4
        self.assertAlmostEqual(self.v("eps_growth_yoy"), (12.2 / 8.4 - 1) * 100, places=4)
        self.assertAlmostEqual(self.v("net_income_latest_quarter"), 34)

    def test_cash_flow_and_debt(self):
        self.assertAlmostEqual(self.v("free_cash_flow_ttm"), (50 + 45 + 50 + 55) - (5 + 6 + 6 + 6))
        self.assertAlmostEqual(self.v("net_debt"), 100)
        self.assertAlmostEqual(self.v("ebitda_ttm"), 175 + 20)
        self.assertAlmostEqual(self.v("net_debt_to_ebitda"), 100 / 195, places=6)
        self.assertAlmostEqual(self.v("interest_coverage"), 175 / 8)
        self.assertAlmostEqual(self.v("roic"), 175 * 0.79 / (150 + 400 - 50) * 100, places=4)

    def test_price_and_market_cap(self):
        self.assertEqual(self.v("price"), 410.0)
        self.assertAlmostEqual(self.v("market_cap"), 4100.0)

    def test_every_metric_has_value_or_reason(self):
        for k, x in self.m.items():
            self.assertTrue(x["value"] is not None or x["reason"], k)


class SturdinessTest(unittest.TestCase):
    def test_metric_turns_nan_and_infinity_into_unavailable(self):
        for bad in (float("nan"), float("inf"), float("-inf")):
            m = fetch.metric(bad, "x", None, "test", None)
            self.assertIsNone(m["value"])
            self.assertTrue(m["reason"])

    def test_unfinished_trading_day_is_dropped(self):
        from datetime import datetime, timezone
        rows = [("2026-12-09", 100.0), ("2026-12-10", 101.0)]
        during = datetime(2026, 12, 10, 20, 0, tzinfo=timezone.utc)   # 15:00 New York, market open
        after = datetime(2026, 12, 10, 21, 45, tzinfo=timezone.utc)   # 16:45 New York, market closed
        night = datetime(2026, 12, 11, 3, 17, tzinfo=timezone.utc)    # 22:17 New York, nightly run
        self.assertEqual(fetch.drop_unfinished_day(rows, during), [("2026-12-09", 100.0)])
        self.assertEqual(fetch.drop_unfinished_day(rows, after), rows)
        self.assertEqual(fetch.drop_unfinished_day(rows, night), rows)


class PriceFallbackTest(unittest.TestCase):
    def test_clean_closes_sorts_and_drops_bad_rows(self):
        rows = clean_closes([("2026-12-09", 101.5), ("2026-12-08", "100"), ("2026-12-10", float("nan")),
                             ("2026-12-07", None), ("2026-12-06", 0), ("2026-12-05 00:00:00", 99)])
        self.assertEqual(rows, [("2026-12-05", 99.0), ("2026-12-08", 100.0), ("2026-12-09", 101.5)])

    def test_clean_closes_keeps_last_260_days(self):
        rows = clean_closes((f"2025-{m:02d}-{d:02d}", 1 + d) for m in range(1, 13) for d in range(1, 29))
        self.assertEqual(len(rows), 260)
        self.assertEqual(rows[-1][0], "2025-12-28")

    def test_yahoo_used_when_fmp_blocks_ticker(self):
        def fmp_blocked(t):
            raise RuntimeError("HTTP 402: Premium Query Parameter")
        with mock.patch.object(fetch, "_fmp", fmp_blocked), \
             mock.patch.object(fetch, "_yahoo", lambda t: [("2026-12-09", 350.0)]):
            rows, provider, errors = fetch.load_prices("AVGO")
        self.assertEqual(rows, [("2026-12-09", 350.0)])
        self.assertEqual(provider, "Yahoo Finance (yfinance)")
        self.assertEqual(len(errors), 1)
        self.assertIn("402", errors[0])


if __name__ == "__main__":
    unittest.main()
