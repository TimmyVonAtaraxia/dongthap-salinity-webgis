"""Synthetic properties of the year-swap permutation: what it keeps fixed and what it changes."""
import sys
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts' / 'data_acquisition'))
from sondoc_year_swap import anomaly, derangement, lag_matrix, same_calendar_day  # noqa: E402


class YearSwap(unittest.TestCase):
    def test_donor_days_keep_calendar_position_and_gaps(self):
        days = pd.DatetimeIndex(['2000-02-01', '2000-02-02', '2000-02-07', '2000-02-29', '2000-03-01'])
        donor = same_calendar_day(days, 2001)
        self.assertEqual([(d.month, d.day) for d in donor], [(2, 1), (2, 2), (2, 7), (2, 28), (3, 1)])
        self.assertEqual((donor[2] - donor[1]).days, 5)

    def test_no_season_is_its_own_donor(self):
        rng = np.random.default_rng(1)
        for _ in range(200):
            p = derangement(5, rng)
            self.assertEqual(sorted(p), list(range(5)))
            self.assertTrue(np.all(p != np.arange(5)))

    def test_lags_use_calendar_days_not_previous_rows(self):
        s = pd.Series(np.arange(10.0), index=pd.date_range('2000-01-01', periods=10))
        m = lag_matrix(s, pd.DatetimeIndex(['2000-01-05', '2000-01-10']), 2)
        np.testing.assert_array_equal(m, [[4, 3, 2], [9, 8, 7]])

    def test_climatology_ignores_non_training_years(self):
        idx = pd.date_range('2000-01-01', '2002-12-31')
        s = pd.Series(np.where(idx.year == 2002, 100.0, 1.0), index=idx)
        a = anomaly(s, [2000, 2001])
        self.assertTrue(np.allclose(a[a.index.year < 2002], 0))
        self.assertTrue(np.allclose(a[a.index.year == 2002], 99))


if __name__ == '__main__':
    unittest.main()
