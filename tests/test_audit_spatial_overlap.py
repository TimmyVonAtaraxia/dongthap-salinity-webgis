import sys
import unittest
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.audit import common, spatial_overlap as so


def peaks(station, day, value=100.0):
    return [{"station": station, "observation_date": day, "aggregation": a, "ec_mS_m": value} for a in common.PEAKS]


class SpatialOverlapTests(unittest.TestCase):
    def test_classify(self):
        self.assertEqual(so.classify(0.5, 0.5, True, "HIGH")[0], "true")
        self.assertEqual(so.classify(2.6, 0.4, False, "MEDIUM")[0], "false")
        self.assertEqual(so.classify(1.8, 1.8, True, "LOW")[0], "unknown")

    def test_overlap_counts_complete_only(self):
        rows = peaks("A", "2025-03-01") + peaks("B", "2025-03-01") + peaks("C", "2025-03-01")
        rows.append({"station": "D", "observation_date": "2025-03-01", "aggregation": "tidal_peak_am", "ec_mS_m": 1.0})
        labels = common.daily_label_status(pd.DataFrame(rows))
        out = so.overlap(labels, ["A", "B", "C", "D"]).iloc[0]
        self.assertEqual((out.n_days_ge3, out.n_days_ge4), (1, 0))


if __name__ == "__main__":
    unittest.main()
