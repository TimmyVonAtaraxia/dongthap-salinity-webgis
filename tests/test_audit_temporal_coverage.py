import sys
import unittest
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.audit import common, temporal_coverage


def peak_rows(station, days, value=100.0):
    rows = []
    for d in days:
        for agg in common.PEAKS:
            rows.append({"station": station, "observation_date": d, "aggregation": agg, "ec_mS_m": value})
    return pd.DataFrame(rows)


class TemporalCoverageTests(unittest.TestCase):
    def test_gap_of_ten_days(self):
        days = pd.Series(["2025-03-01", "2025-03-12", "2025-03-13"])
        self.assertEqual(common.longest_gap_days(days), 10)

    def test_age_eight_not_usable(self):
        labels = common.daily_label_status(peak_rows("A", ["2025-03-01", "2025-03-10"]))
        published = pd.DataFrame([{"station": "A", "observation_date": "2025-03-01",
                                   "available_day": "2025-03-02", "ec_mS_m": 100.0}])
        latest = common.LatestPublished(published)
        # target 2025-03-10, h=1 -> issue 03-09, age 8 -> excluded
        pairs = common.usable_pairs(labels, latest, 1)
        self.assertNotIn("2025-03-10", set(pairs.target_date))
        # target 2025-03-10, h=3 -> issue 03-07, age 6 -> included
        pairs3 = common.usable_pairs(labels, latest, 3)
        self.assertIn("2025-03-10", set(pairs3.target_date))

    def test_unpublished_ec_not_used(self):
        labels = common.daily_label_status(peak_rows("A", ["2025-03-05"]))
        published = pd.DataFrame([{"station": "A", "observation_date": "2025-03-03",
                                   "available_day": "2025-03-05", "ec_mS_m": 100.0}])
        pairs = common.usable_pairs(labels, common.LatestPublished(published), 1)
        self.assertTrue(pairs.empty)  # issue 03-04 < publication 03-05

    def test_summary_counts_thresholds(self):
        frame = pd.concat([peak_rows("A", ["2025-03-01"], 700.0), peak_rows("A", ["2025-03-02"], 200.0)])
        labels = common.daily_label_status(frame)
        table = temporal_coverage.daily_summary(labels, {h: pd.DataFrame(columns=["station", "target_date"]) for h in common.HORIZONS})
        row = table.iloc[0]
        self.assertEqual((row.n_complete_days, row.n_ge_156, row.n_ge_625), (2, 2, 1))
        self.assertEqual(row.dry_season, "2024-25")


if __name__ == "__main__":
    unittest.main()
