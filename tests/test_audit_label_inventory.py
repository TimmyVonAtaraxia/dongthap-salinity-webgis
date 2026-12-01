import sys
import unittest
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.audit import label_inventory


class LabelInventoryTests(unittest.TestCase):
    def test_complete_and_am_only_days(self):
        frame = pd.DataFrame([
            {"station": "A", "observation_date": "2025-01-01", "aggregation": "tidal_peak_am", "source_id": "bulletin", "ec_mS_m": 100},
            {"station": "A", "observation_date": "2025-01-01", "aggregation": "tidal_peak_pm", "source_id": "bulletin", "ec_mS_m": 110},
            {"station": "A", "observation_date": "2025-01-02", "aggregation": "tidal_peak_am", "source_id": "bulletin", "ec_mS_m": 120},
        ])
        result = label_inventory.summarize(frame)
        am = result[result.aggregation.eq("tidal_peak_am")].iloc[0]
        self.assertEqual((am.n_complete_days, am.n_am_only, am.n_pm_only), (1, 1, 0))

    def test_label_classes(self):
        self.assertEqual(label_inventory.label_class("mrc_raw", "sample"), "L1_TARGET_MATCH")
        self.assertEqual(label_inventory.label_class("odm_salinity_20261129", "period_max"), "L2_REPORTED_OTHER_AGG")
        self.assertTrue(label_inventory.converted("nchmf_ocr_20261129"))
        self.assertFalse(label_inventory.converted("mrc_raw"))


if __name__ == "__main__":
    unittest.main()
