"""Checks for the Son Doc daily research experiment."""

import unittest
from io import StringIO

import numpy as np
import pandas as pd

from scripts.evaluation import sondoc_r2_daily_rf_mlp as r2


def salinity_days(*dates):
    timestamps = pd.DatetimeIndex([pd.Timestamp(day) + pd.Timedelta(hours=hour)
                                   for day in dates for hour in range(1, 24, 2)])
    return pd.Series(np.arange(len(timestamps), dtype=float), index=timestamps)


class SonDocR2Tests(unittest.TestCase):
    def test_climatology_ignores_validation_and_test_labels(self):
        days = pd.DataFrame({"day": pd.to_datetime(["2009-03-01", "2009-03-02", "2009-03-03",
                                                    "2010-03-01", "2014-03-01"]),
                             "size": [12, 12, 11, 12, 12], "mean": [1, 3, 100, 200, 300]})
        expected = r2.climatology(days, "mean")
        self.assertEqual(expected[r2.season_position(["2000-03-01"])[0] - 1], 2)
        self.assertEqual(expected[r2.season_position(["2000-07-01"])[0] - 1], 2)
        days.loc[3:, "mean"] *= 1000
        np.testing.assert_array_equal(r2.climatology(days, "mean"), expected)

    def test_scaler_refuses_nontraining_rows(self):
        table = pd.DataFrame({"split": ["train", "train", "validation", "test"], "x": [1, 3, 200, 300]})
        scaler = r2.fit_scaler(table.loc[table.split.eq("train")], ["x"])
        np.testing.assert_array_equal(scaler.mean_, [2])
        np.testing.assert_array_equal(scaler.transform([[3], [200]]), [[1], [198]])
        with self.assertRaises(ValueError):
            r2.fit_scaler(table, ["x"])

    def test_target_tide_is_the_only_future_driver(self):
        sal = salinity_days("2012-12-29", "2012-12-30", "2012-12-31", "2013-01-01", "2013-01-02")
        days = r2.observation_days(sal, 0)
        names = [name for block in "QWMC" for name in r2.FEATURES[block]]
        daily = pd.DataFrame(1.0, index=days.index, columns=[*names, "tide_range_issue_cm"])
        tide = pd.DataFrame({"range": 2.0, "high": 3.0}, index=days.index)
        pairs = r2.pair_rows(days, sal, daily, tide)
        issue = pd.Timestamp("2012-12-31")
        origin = pairs.loc[pairs.issue_day.eq(issue) & pairs.horizon.eq(1)]
        self.assertTrue(origin.candidate.item())
        self.assertFalse(origin.kept.item())
        self.assertEqual(origin.issue_split.item(), "validation")
        self.assertEqual(origin.split.item(), "test")
        timing = r2.timing_audit(origin).iloc[0]
        for name in timing.index.difference(["issue_end", "latest_T_target"]):
            self.assertLessEqual(timing[name], timing.issue_end)
        self.assertGreater(timing.latest_T_target, timing.issue_end)

        daily.iloc[3:] += 100
        tide.iloc[3:] += 100
        future_sal = sal.copy()
        future_sal.loc["2013-01-01":] += 100
        changed = r2.pair_rows(r2.observation_days(future_sal, 0), future_sal, daily, tide)
        changed = changed.loc[changed.issue_day.eq(issue) & changed.horizon.eq(1)]
        past = [name for name in r2.ALL_FEATURES if name not in r2.TARGET_TIDE]
        pd.testing.assert_frame_equal(origin[past], changed[past])
        self.assertEqual(changed.tide_high_target_cm.item(), 103)
        self.assertGreater(changed.target_mean.item(), origin.target_mean.item())

    def test_missing_calendar_day_breaks_rolling_window(self):
        index = pd.date_range("2000-01-01", periods=40, freq="D", name="date_local")
        daily = pd.DataFrame(1.0, index=index, columns=["q_tanchau_daily_mean_m3s",
                                                         "wl_mythuan_daily_mean_m", "rain_mytho_mm",
                                                         "temp_mytho_c", "wind_max_mytho_ms"])
        hours = pd.date_range("2000-01-01", periods=40 * 24, freq="h", name="time_local_utc7")
        hourly = pd.DataFrame(1.0, index=hours, columns=[*r2.COAST, "astronomical_tide_cm"])
        hourly.loc[hours[24], "astronomical_tide_cm"] = np.nan
        driver, tides = r2.driver_tables(StringIO(daily.drop(index[25]).to_csv()),
                                         StringIO(hourly.to_csv()), StringIO(hourly.to_csv()))
        self.assertTrue(np.isnan(driver.loc[index[25:32], "wl_7d_m"]).all())
        self.assertEqual(driver.loc[index[32], "wl_7d_m"], 1)
        self.assertEqual(driver.loc[index[32], "rain_7d_mm"], 7)
        self.assertTrue(np.isnan(driver.q_30d_m3s).all())
        self.assertTrue(np.isnan(tides.loc[index[1], "high"]))
        self.assertEqual(driver.loc[index[1], "msl_end_change24h_hpa"], 0)

    def test_e7_excludes_salinity_and_persistence_uses_each_target(self):
        self.assertFalse(set(r2.FEATURES["H"]) & set(r2.parameters_columns("E7")))
        frame = pd.DataFrame({"target_day": pd.to_datetime(["2013-03-01", "2013-04-01"]),
                              "sal_mean": [2., 5.], "sal_max": [4., 6.], "horizon": [1, 3]})
        mean = r2.baseline_predictions(frame, "mean", np.ones(366))
        maximum = r2.baseline_predictions(frame, "max", np.ones(366))
        np.testing.assert_array_equal(mean["E0_persistence"], [2, 5])
        np.testing.assert_array_equal(maximum["E0_persistence"], [4, 6])
        np.testing.assert_array_equal(maximum["E0b_previous_target_day"], [4, np.nan])

    def test_bootstrap_keeps_paired_target_bursts_together(self):
        frame = pd.DataFrame({"season": [2013, 2013, 2013, 2014],
                              "target_block": ["a", "a", "b", "c"], "horizon": [1, 7, 3, 1]})
        codes, draws = r2.draw_bootstrap(frame, 30)
        self.assertEqual(codes[0], codes[1])
        np.testing.assert_array_equal(draws[:, :2].sum(axis=1), np.full(30, 2))
        np.testing.assert_array_equal(draws[:, 2], np.ones(30))


if __name__ == "__main__":
    unittest.main()
