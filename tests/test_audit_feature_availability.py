import sys
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.audit import feature_availability as fa


class FeatureAvailabilityTests(unittest.TestCase):
    def test_future_day_in_window_is_violation(self):
        t = date(2026, 1, 10)
        self.assertEqual(fa.window_violations(t, [date(2026, 1, 9), date(2026, 1, 11)]), ["2026-01-11"])

    def test_past_window_ok(self):
        t = date(2026, 1, 10)
        self.assertEqual(fa.window_violations(t, [date(2026, 1, 3), date(2026, 1, 9)]), [])

    def test_deterministic_future_allowed(self):
        t = date(2026, 1, 10)
        self.assertEqual(fa.window_violations(t, [date(2026, 1, 17)], deterministic=True), [])

    def test_training_windows_have_no_unflagged_future(self):
        table = fa.window_table()
        self.assertFalse(table.future_day_violation.any())

    def test_hindcast_features_declared(self):
        classes = {f[0]: f[3] for f in fa.FEATURES}
        self.assertEqual({k for k, v in classes.items() if v == "HINDCAST_ONLY"},
                         {"wind_max_t", "msl_t", "so_offshore_t1"})


if __name__ == "__main__":
    unittest.main()
