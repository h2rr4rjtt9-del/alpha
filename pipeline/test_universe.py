import unittest

from universe import build_universe, members_on, parse_history, test_dates

SAMPLE = """date,tickers
2010-01-04,"AAA,BBB,CCC"
2012-05-01,"AAA,BBB,DDD"
2011-03-01,"AAA,BBB,CCC,EEE"
"""


class TestUniverse(unittest.TestCase):
    def setUp(self):
        self.h = parse_history(SAMPLE)

    def test_rows_sorted_by_date(self):
        self.assertEqual([d for d, _ in self.h], ["2010-01-04", "2011-03-01", "2012-05-01"])

    def test_members_uses_last_change_on_or_before(self):
        self.assertEqual(members_on(self.h, "2011-03-01"), ["AAA", "BBB", "CCC", "EEE"])
        self.assertEqual(members_on(self.h, "2012-04-30"), ["AAA", "BBB", "CCC", "EEE"])
        self.assertEqual(members_on(self.h, "2026-01-01"), ["AAA", "BBB", "DDD"])

    def test_no_data_before_first_row(self):
        with self.assertRaises(ValueError):
            members_on(self.h, "2009-12-31")

    def test_quarterly_dates_stop_at_end(self):
        self.assertEqual(test_dates(2011, "2011-10-01"), ["2011-03-15", "2011-06-15", "2011-09-15"])

    def test_universe_keeps_companies_that_left(self):
        u = build_universe(self.h, ["2011-06-15", "2012-06-15"])
        self.assertEqual(u["all_tickers"], ["AAA", "BBB", "CCC", "DDD", "EEE"])
        self.assertNotIn("EEE", u["dates"]["2012-06-15"])

    def test_bad_file_fails(self):
        with self.assertRaises(ValueError):
            parse_history("date,tickers\n")
        with self.assertRaises(ValueError):
            parse_history('date,tickers\n2011-13-01,"AAA"\n')


if __name__ == "__main__":
    unittest.main()
