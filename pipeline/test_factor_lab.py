"""Tests for the factor lab, using small made-up files in the French library's layout.

Run with:  python -m unittest discover -s pipeline -p "test_*.py"
No network needed.
"""

import random
import unittest

from factor_lab import FACTORS, merge, parse_monthly, run, summarize, t_stat

FF5_TEXT = """This file was created using the 202610 CRSP database.
The 1-month TBill rate data until 202405 are from Ibbotson Associates.

,Mkt-RF,SMB,HML,RMW,CMA,RF
196307,  -0.39,  -0.48,  -0.81,   0.64,  -1.15,   0.27
196308,   5.07,  -0.80,   1.70,   0.40,  -0.38,   0.25
196309,  -1.57,  -0.43,   0.00, -99.99,   0.18,   0.27

 Annual Factors: January-December
,Mkt-RF,SMB,HML,RMW,CMA,RF
  1964,  12.00,   1.00,   2.00,   3.00,   4.00,   3.50
"""

MOM_TEXT = """This file was created by CMPT_ME_PRIOR_RETURNS using the 202610 CRSP database.

,Mom
196307,   0.90
196308,   1.01

Annual Factors:
,Mom
1964,  5.00
"""


class ParseTests(unittest.TestCase):
    def test_reads_monthly_block_only_as_decimals(self):
        ff5 = parse_monthly(FF5_TEXT)
        self.assertEqual(list(ff5), ["196307", "196308", "196309"])  # annual "1964" row skipped
        self.assertAlmostEqual(ff5["196308"]["Mkt-RF"], 0.0507)
        self.assertAlmostEqual(ff5["196307"]["RF"], 0.0027)

    def test_missing_value_is_left_out(self):
        self.assertNotIn("RMW", parse_monthly(FF5_TEXT)["196309"])

    def test_header_with_spaces(self):
        self.assertAlmostEqual(parse_monthly(MOM_TEXT)["196307"]["Mom"], 0.009)

    def test_merge_keeps_only_complete_months(self):
        months = merge(parse_monthly(FF5_TEXT), parse_monthly(MOM_TEXT))
        self.assertEqual([m["ym"] for m in months], ["196307", "196308"])

    def test_empty_file_raises(self):
        with self.assertRaises(ValueError):
            parse_monthly("nothing here\n")


class StatsTests(unittest.TestCase):
    def test_summary_drawdown_and_growth(self):
        s = summarize([0.10, -0.50, 0.20], [0.0, 0.0, 0.0])
        self.assertAlmostEqual(s["max_drawdown"], -0.5)
        self.assertAlmostEqual(s["growth_of_1"], round(1.1 * 0.5 * 1.2, 2))

    def test_t_stat_sign(self):
        self.assertGreater(t_stat([0.01, 0.02, 0.015, 0.012]), 0)
        self.assertLess(t_stat([-0.01, -0.02, -0.015, -0.012]), 0)


def fake_months(strong="RMW"):
    """Monthly data 1963-07..2026-10 where one factor is reliably positive and the rest are noise."""
    rng = random.Random(42)
    months = []
    y, mo = 1963, 7
    while (y, mo) <= (2026, 10):
        row = {"ym": f"{y}{mo:02d}", "RF": 0.003, "Mkt-RF": rng.gauss(0.006, 0.045)}
        for f in FACTORS:
            row[f] = rng.gauss(0.006 if f == strong else 0.0, 0.02)
        months.append(row)
        mo += 1
        if mo == 13:
            y, mo = y + 1, 1
    return months


class RunTests(unittest.TestCase):
    def setUp(self):
        self.result = run(fake_months())

    def test_split_periods(self):
        self.assertEqual(self.result["train"]["period"], "196307–201012")
        self.assertTrue(self.result["test"]["period"].startswith("201101"))

    def test_finds_the_real_factor_and_drops_noise(self):
        tr = self.result["train"]
        self.assertEqual(tr["most_important_first"][0], "RMW")
        self.assertEqual(tr["kept_tilts"], ["RMW"])

    def test_all_32_combinations_listed(self):
        self.assertEqual(len(self.result["train"]["all_combinations"]), 32)

    def test_refuses_too_little_data(self):
        with self.assertRaises(ValueError):
            run(fake_months()[:50])


if __name__ == "__main__":
    unittest.main()
