"""Tests for the track-record returns (returns.py), with made-up prices. No network needed.

Run with:  python -m unittest pipeline/test_returns.py
"""

import unittest

from returns import close_on_or_before, fill_returns

SPX = [("2026-10-01", 5000.0), ("2026-10-02", 5050.0), ("2026-11-30", 5250.0), ("2026-12-09", 5500.0)]
ABC = [("2026-10-01", 100.0), ("2026-10-02", 102.0), ("2026-12-09", 120.0)]


def row(ticker="ABC", day="2026-10-01"):
    return {"date": day, "ticker": ticker, "verdict": "BUY", "score": "90", "price": "100.00", "main_reason": "x",
            "trigger": "nightly", "return_since_call": "", "sp500_return_since_call": "", "returns_updated": ""}


class ReturnsTest(unittest.TestCase):
    def test_return_and_sp500_over_same_days(self):
        rows = [row()]
        self.assertEqual(fill_returns(rows, {"ABC": ABC, "^GSPC": SPX}, "2026-12-10"), 1)
        self.assertEqual(rows[0]["return_since_call"], "20.0")         # 120 / 100 - 1
        self.assertEqual(rows[0]["sp500_return_since_call"], "10.0")   # 5500 / 5000 - 1
        self.assertEqual(rows[0]["returns_updated"], "2026-12-09")

    def test_weekend_call_uses_previous_trading_day(self):
        self.assertEqual(close_on_or_before(ABC, "2026-10-04"), ("2026-10-02", 102.0))

    def test_calls_younger_than_28_days_are_left_empty(self):
        rows = [row(day="2026-11-30")]
        self.assertEqual(fill_returns(rows, {"ABC": ABC, "^GSPC": SPX}, "2026-12-10"), 0)
        self.assertEqual(rows[0]["return_since_call"], "")

    def test_missing_prices_leave_row_unchanged(self):
        rows = [row(ticker="XYZ")]
        self.assertEqual(fill_returns(rows, {"ABC": ABC, "^GSPC": SPX}, "2026-12-10"), 0)
        rows = [row()]
        self.assertEqual(fill_returns(rows, {"ABC": ABC}, "2026-12-10"), 0)  # no S&P 500 data
        self.assertEqual(rows[0]["sp500_return_since_call"], "")

    def test_no_close_near_call_date_is_not_guessed(self):
        rows = [row(day="2026-11-20")]  # nearest earlier ABC close is 2026-10-02, 49 days before
        self.assertEqual(fill_returns(rows, {"ABC": ABC, "^GSPC": SPX}, "2026-12-30"), 0)

    def test_other_columns_never_change(self):
        rows = [row()]
        before = {k: v for k, v in rows[0].items() if "return" not in k}
        fill_returns(rows, {"ABC": ABC, "^GSPC": SPX}, "2026-12-10")
        self.assertEqual(before, {k: v for k, v in rows[0].items() if "return" not in k})


if __name__ == "__main__":
    unittest.main()
