"""SARIMA control protocol: training ends before any scored issue date, parameters stay fixed, gaps stay NaN."""
import sys
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts/research'))
import sarima_daily_salinity as s


def series(start, values):
    return pd.Series(values, index=pd.date_range(start, periods=len(values)), dtype=float)


class ProtocolTests(unittest.TestCase):
    def setUp(self):
        rng = np.random.default_rng(1)
        noise = rng.normal(0, .3, 200)
        values = np.zeros(200)
        for i in range(1, 200):
            values[i] = .7 * values[i - 1] + noise[i]
        self.values = values + 5

    def test_missing_days_stay_nan_and_a_long_gap_starts_a_new_segment(self):
        dates = pd.to_datetime(['2025-01-01', '2025-01-03', '2025-05-01'])
        parts = s.segments(pd.Series([1.0, 2.0, 3.0], index=dates))
        self.assertEqual([len(p) for p in parts], [3, 1])
        self.assertTrue(np.isnan(parts[0].iloc[1]))
        self.assertNotIn(0.0, parts[0].dropna().tolist())

    def test_training_uses_only_target_dates_before_the_cut(self):
        table = series('2025-01-01', self.values)
        train = s.training_part(table, '2025-04-01')
        self.assertLess(train.index.max(), pd.Timestamp('2025-04-01'))

    def test_fixed_parameters_forecast_equals_statsmodels_append_without_refit(self):
        from statsmodels.tsa.statespace.sarimax import SARIMAX
        table = series('2025-01-01', self.values)
        fitted = s.fit_segments([table.iloc[:120]], (2, 0, 1), (0, 0, 0, 0))
        forecaster = s.Forecaster([table], fitted)
        origin = table.index[150]
        base = SARIMAX(table.iloc[:120], order=(2, 0, 1), trend='c').smooth(fitted['params'])
        reference = base.append(table.iloc[120:151], refit=False).forecast(3)
        for h in (1, 3):
            self.assertAlmostEqual(forecaster.predict(origin, h), float(reference.iloc[h - 1]), places=6)
        self.assertEqual(list(forecaster.params), list(fitted['params']))

    def test_no_forecast_before_any_data(self):
        table = series('2025-01-01', self.values)
        fitted = s.fit_segments([table.iloc[:120]], (1, 0, 0), (0, 0, 0, 0))
        self.assertIsNone(s.Forecaster([table], fitted).predict(pd.Timestamp('2024-12-01'), 1))

    def test_tide_exog_survives_a_one_day_segment(self):
        table = series('2025-01-01', self.values)
        rng = np.random.default_rng(2)
        exog = pd.DataFrame(rng.normal(size=(400, 2)), index=pd.date_range('2025-01-01', periods=400), columns=['tide_max', 'tide_range'])
        fitted = s.fit_segments([table.iloc[:120]], (1, 0, 0), (0, 0, 0, 0), exog)
        lone = pd.Series([5.0], index=pd.to_datetime(['2025-10-01']))
        self.assertIsNotNone(s.Forecaster([table, lone], fitted, exog).predict(pd.Timestamp('2025-10-01'), 2))

class TwoHourTests(unittest.TestCase):
    def test_two_hour_times_map_to_consecutive_steps_without_interpolation(self):
        import sarima_2h_salinity as two
        times = pd.DatetimeIndex(['2023-01-01 01:00', '2023-01-01 03:00', '2023-01-01 07:00'])
        steps = two.to_step(times)
        self.assertEqual([(b - a).days for a, b in zip(steps, steps[1:])], [1, 2])


if __name__ == '__main__':
    unittest.main()
