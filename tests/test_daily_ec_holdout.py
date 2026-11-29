from pathlib import Path
import tempfile
import unittest

import pandas as pd

from backend.domain.daily_ec import STATION_SPLITS, freeze_holdout, check_holdout, daily_labels


class DailyHoldoutTests(unittest.TestCase):
    def test_station_roles_and_dates(self):
        self.assertEqual(STATION_SPLITS["RACH_MUONG"].train, ("2025-02-01", "2025-05-31"))
        self.assertEqual(STATION_SPLITS["RACH_MUONG"].evaluation, ("2025-11-01", "2026-05-31"))
        self.assertTrue(STATION_SPLITS["RACH_MUONG"].gate_eligible)
        self.assertEqual(STATION_SPLITS["VAM_KENH"].train, ("2025-11-01", "2025-12-31"))
        self.assertEqual(STATION_SPLITS["VAM_KENH"].evaluation, ("2026-01-01", "2026-02-28"))
        self.assertFalse(STATION_SPLITS["VAM_KENH"].gate_eligible)

    def test_daily_labels_include_only_tidal_peaks(self):
        frame = pd.DataFrame({
            "station": ["RACH_MUONG"] * 3,
            "observation_date": ["2025-11-15"] * 3,
            "aggregation": ["tidal_peak_am", "tidal_peak_pm", "at_07h"],
            "ec_mS_m": [40., 55., 120.],
        })
        self.assertEqual(list(daily_labels(frame).ec_mS_m), [55.])

    def test_frozen_hash_rejects_changed_label(self):
        labels = pd.DataFrame({"station": ["RACH_MUONG", "VAM_KENH"],
                               "observation_date": ["2025-11-02", "2026-01-02"],
                               "ec_mS_m": [88., 44.]})
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "holdout.json"
            frozen = freeze_holdout(labels, path)
            self.assertEqual(check_holdout(labels, path), frozen)
            changed = labels.copy()
            changed.loc[1, "ec_mS_m"] = 45.
            with self.assertRaisesRegex(ValueError, "holdout"):
                check_holdout(changed, path)
            with self.assertRaises(FileExistsError):
                freeze_holdout(labels, path)
