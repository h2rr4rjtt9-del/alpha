"""Tests for the ALPHA rules engine (score.py), using made-up companies. No network needed.

Run with:  python -m unittest pipeline/test_score.py
"""

import copy
import unittest

from score import build_report, evaluate, journal_row_if_changed, verdict, yearly_volatility


def metric(v, unit):
    return {"value": v, "unit": unit, "period": "TTM to 2026-09-30", "formula": "test",
            "source": {"type": "derived"}, "reason": None if v is not None else "not available"}


GOOD = {
    "ticker": "TEST", "name": "Test Co", "latest_quarter_end": "2026-09-30", "possibly_behind": False,
    "sources": {"fundamentals": "https://data.sec.gov/api/xbrl/companyfacts/CIK0000000001.json"},
    "price_history_monthly": [{"date": f"2026-{m:02d}-28", "close": 100 + m} for m in range(1, 13)],
    "metrics": {
        "price": dict(metric(100.0, "USD"), period="2026-12-09"),
        "pe_ttm": metric(25.0, "x"), "eps_diluted_ttm": metric(4.0, "USD/share"),
        "net_income_latest_quarter": metric(5e9, "USD"), "net_income_ttm": metric(20e9, "USD"),
        "free_cash_flow_ttm": metric(18e9, "USD"),
        "revenue_growth_yoy": metric(20.0, "%"), "eps_growth_yoy": metric(25.0, "%"),
        "roic": metric(30.0, "%"), "operating_margin": metric(35.0, "%"), "net_debt_to_ebitda": metric(0.5, "x"),
    },
}


def with_metrics(**changes):
    f = copy.deepcopy(GOOD)
    for k, (v, unit) in changes.items():
        f["metrics"][k] = metric(v, unit)
    return f


def run(f):
    return verdict(evaluate(f))


class VerdictOrderTest(unittest.TestCase):
    def test_all_pass_is_buy_100_with_80pct_coverage(self):
        # S6 and S7 are not built yet: 80 of 100 soft points available, all passed
        self.assertEqual(run(GOOD)[:3], ("BUY", 100, 80))

    def test_negative_free_cash_flow_is_reject(self):
        v, *_ , reason = run(with_metrics(free_cash_flow_ttm=(-1e9, "USD")))
        self.assertEqual(v, "REJECT")
        self.assertIn("Free cash flow", reason)

    def test_quarterly_loss_is_reject_even_if_ttm_positive(self):
        self.assertEqual(run(with_metrics(net_income_latest_quarter=(-1e8, "USD")))[0], "REJECT")

    def test_high_pe_is_watch(self):
        v, score, _, reason = run(with_metrics(pe_ttm=(44.3, "x")))
        self.assertEqual((v, score), ("WATCH", 100))
        self.assertIn("44.3x", reason)

    def test_missing_pe_is_watch(self):
        self.assertEqual(run(with_metrics(pe_ttm=(None, "x")))[0], "WATCH")

    def test_too_little_data_is_reject(self):
        f = with_metrics(revenue_growth_yoy=(None, "%"), roic=(None, "%"))  # 80 - 20 - 20 = 40 < 60
        self.assertEqual(run(f)[0], "REJECT")

    def test_score_below_50_is_reject(self):
        f = with_metrics(revenue_growth_yoy=(5.0, "%"), roic=(10.0, "%"), operating_margin=(10.0, "%"))
        v, score, *_ = run(f)  # passed 15 + 10 = 25 of 80 -> 31
        self.assertEqual((v, score), ("REJECT", 31))

    def test_score_50_to_69_is_watch(self):
        f = with_metrics(revenue_growth_yoy=(5.0, "%"), operating_margin=(10.0, "%"))
        v, score, *_ = run(f)  # passed 15 + 20 + 10 = 45 of 80 -> 56
        self.assertEqual((v, score), ("WATCH", 56))

    def test_boundary_values_fail(self):
        # rules are strict: exactly 15% growth or exactly 35x does not pass
        rules = {r["id"]: r for r in evaluate(with_metrics(revenue_growth_yoy=(15.0, "%"), pe_ttm=(35.0, "x")))}
        self.assertEqual(rules["S1"]["result"], "FAIL")
        self.assertEqual(rules["H1"]["result"], "FAIL")


class ReportTest(unittest.TestCase):
    def test_watch_report_has_target_price(self):
        rep = build_report(with_metrics(pe_ttm=(50.0, "x")), "2026-12-10")
        self.assertEqual(rep["verdict"], "WATCH")
        self.assertIn("$70.00", rep["buy_conditions"][0])  # 100 x 35 / 50

    def test_buy_report_has_allocation_and_no_ai_claim(self):
        rep = build_report(GOOD, "2026-12-10")
        self.assertIn("3% of portfolio", rep["allocation"])
        self.assertIn("not written by AI", rep["summary"])
        self.assertEqual(len(rep["rules"]), 10)

    def test_volatility_needs_enough_months(self):
        self.assertIsNone(yearly_volatility([{"close": 1}, {"close": 2}]))
        self.assertAlmostEqual(yearly_volatility([{"close": 100}] * 12), 0.0)


class SturdinessTest(unittest.TestCase):
    DASHBOARD_KEYS = {"ticker", "name", "type", "sector", "analyzed_at", "price", "price_date", "verdict", "score",
                      "coverage", "summary", "strengths", "weaknesses", "rules", "buy_conditions", "next_review",
                      "allocation", "risks", "sources"}

    def test_reports_are_valid_strict_json_with_every_dashboard_field(self):
        import json
        for f in (GOOD, with_metrics(pe_ttm=(50.0, "x")), with_metrics(free_cash_flow_ttm=(-1e9, "USD"))):
            rep = build_report(f, "2026-12-10")
            self.assertTrue(self.DASHBOARD_KEYS <= set(rep))
            json.dumps(rep, allow_nan=False)  # raises if any NaN/infinity slipped in

    def test_file_with_no_metrics_is_reject_not_a_crash(self):
        f = copy.deepcopy(GOOD)
        f["metrics"] = {}
        rep = build_report(f, "2026-12-10")
        self.assertEqual(rep["verdict"], "REJECT")
        self.assertIn("Not enough data", rep["main_reason"])
        self.assertIsNone(journal_row_if_changed([], rep))  # no price, so nothing logged to the track record


class JournalTest(unittest.TestCase):
    def test_logs_first_call_then_only_changes(self):
        rep = build_report(GOOD, "2026-12-10")
        first = journal_row_if_changed([], rep)
        self.assertEqual((first["ticker"], first["verdict"], first["date"], first["trigger"]),
                         ("TEST", "BUY", "2026-12-09", "nightly"))
        self.assertIsNone(journal_row_if_changed([first], rep))
        changed = build_report(with_metrics(pe_ttm=(50.0, "x")), "2026-12-11")
        self.assertEqual(journal_row_if_changed([first], changed)["verdict"], "WATCH")


if __name__ == "__main__":
    unittest.main()
