import unittest

import pandas as pd

from backend.domain.daily_ec import PeakHistory
from scripts.training.train_daily_ec_20261129 import grade, gate, persistence


class DailyEcTrainingTests(unittest.TestCase):
    def test_no_future_leak(self):
        source = pd.DataFrame({
            "station": ["RACH_MUONG"] * 3,
            "observation_date": ["2025-11-15", "2025-11-15", "2025-11-16"],
            "available_day": ["2025-11-15", "2025-11-16", "2025-11-16"],
            "ec_mS_m": [50, 150, 500],
        })
        history = PeakHistory(source)
        self.assertEqual(history.value("RACH_MUONG", "2025-11-15", "2025-11-15"), 50)
        self.assertIsNone(history.value("RACH_MUONG", "2025-11-16", "2025-11-15"))

    def test_persistence(self):
        issues = pd.DataFrame({"ec_t": [100, 200]})
        self.assertEqual(list(persistence(issues)), [100, 200])

    def test_threshold_counts(self):
        counts = grade([625, 500, 700], [624.99, 625, 700])
        self.assertEqual(counts["miss_ge_625"], 1)
        self.assertEqual(counts["false_alarm_ge_625"], 1)

    def test_gate_rule_requires_both_horizons_and_same_model(self):
        rows = pd.DataFrame([
            {"model": model, "h": h, "mae_mS_m": mae, "n": 8, "miss_ge_625": 1}
            for h in (1, 3) for model, mae in (("persistence", 100), ("ridge", 94), ("random_forest", 96))
        ])
        self.assertEqual(gate(rows, True)["status"], "PASSED")
        rows.loc[(rows.model == "ridge") & (rows.h == 3), "miss_ge_625"] = 2
        self.assertEqual(gate(rows, True)["status"], "NOT_PASSED")
        self.assertEqual(gate(rows, False)["status"], "NOT_APPLICABLE")
