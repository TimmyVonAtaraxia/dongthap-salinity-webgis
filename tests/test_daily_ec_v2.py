import unittest
from unittest.mock import patch

import pandas as pd
from fastapi import HTTPException

from backend.domain.daily_ec import PeakHistory, V2_FEATURES
from backend.services import daily_forecast
from scripts.training.train_daily_ec_v2_20261129 import select_model


class DailyV2Tests(unittest.TestCase):
    def test_latest_peak_obeys_both_observation_and_publication_dates(self):
        rows = pd.DataFrame({
            "station": ["RACH_MUONG"] * 5,
            "observation_date": ["2025-11-01", "2025-11-02", "2025-11-02", "2025-11-03", "2025-11-05"],
            "available_day": ["2025-11-01", "2025-11-02", "2025-11-05", "2025-11-05", "2025-11-03"],
            "ec_mS_m": [999, 100, 800, 200, 900],
        })
        history = PeakHistory(rows)
        self.assertIsNone(history.latest("RACH_MUONG", "2025-10-31"))
        latest = history.latest("RACH_MUONG", "2025-11-04")
        self.assertEqual(latest["ec_last_published"], 100)
        self.assertEqual(latest["ec_age_days"], 2)
        self.assertEqual(latest["observation_date"], "2025-11-02")
        self.assertLessEqual(latest["available_day"], "2025-11-04")

    def test_selection_uses_each_horizon_and_rejects_extra_misses(self):
        rows = pd.DataFrame([
            {"h": h, "model": name, "n": 12, "mae_mS_m": mae, "miss_ge_625": misses}
            for h, name, mae, misses in [
                (1, "persistence", 184, 1), (1, "ridge", 870, 0), (1, "random_forest", 150, 2),
                (3, "persistence", 200, 1), (3, "ridge", 190, 1), (3, "random_forest", 195, 0),
                (7, "persistence", 200, 0), (7, "ridge", 200, 0),
            ]
        ])
        self.assertEqual(select_model(rows, 1), "persistence")
        self.assertEqual(select_model(rows, 3), "ridge")
        self.assertEqual(select_model(rows, 7), "persistence")
        rows["mae_mS_m"] = rows.mae_mS_m.astype(float)
        rows.loc[(rows.h == 3) & (rows.model == "ridge"), "mae_mS_m"] = 190.01
        self.assertEqual(select_model(rows, 3), "persistence")
        rows.loc[rows.h.eq(1), "n"] = 0
        self.assertEqual(select_model(rows, 1), "persistence")

    def test_persistence_needs_only_the_last_published_peak(self):
        manifest = {"feature_version": "v2", "feature_order": list(V2_FEATURES),
                    "selected_model": {"1": "persistence"}, "required_features_by_h": {"1": ["ec_last_published"]},
                    "gate": {"status": "NOT_APPLICABLE"}, "protocol": "exploratory_after_holdout"}
        inputs = {name: None for name in V2_FEATURES}
        inputs.update(ec_last_published=150, ec_age_days=4)
        with patch.object(daily_forecast, "model_for", return_value=({1: None}, manifest)), \
                patch.object(daily_forecast.daily_ec, "build_features", return_value=inputs):
            result = daily_forecast.predict("VAM_KENH", "2026-02-04", 1)
        self.assertEqual(result["model"], "persistence")
        self.assertEqual(result["ec_mS_m"], 150)
        self.assertEqual(result["missing_features"], [])

    def test_fallback_requires_fresh_ec_and_reports_missing_features(self):
        manifest = {"feature_version": "v2", "feature_order": list(V2_FEATURES),
                    "selected_model": {"7": "ridge"}, "gate": {"status": "NOT_APPLICABLE"},
                    "protocol": "exploratory_after_holdout"}
        inputs = dict.fromkeys(V2_FEATURES, 1.)
        inputs.update(ec_last_published=150, ec_age_days=7, vamkenh_wl_t1=None)
        with patch.object(daily_forecast, "model_for", return_value=({7: None}, manifest)), \
                patch.object(daily_forecast.daily_ec, "build_features", return_value=inputs):
            result = daily_forecast.predict("VAM_GIONG", "2026-02-19", 7)
            self.assertEqual(result["model"], "persistence")
            self.assertEqual(result["ec_mS_m"], 150)
            self.assertEqual(result["missing_features"], ["vamkenh_wl_t1"])
            self.assertIn("vamkenh_wl_t1", result["fallback_reason"])
            inputs["ec_age_days"] = 8
            with self.assertRaises(HTTPException) as caught:
                daily_forecast.predict("VAM_GIONG", "2026-02-19", 7)
            self.assertEqual(caught.exception.status_code, 422)
            self.assertEqual(caught.exception.detail, "EC công bố gần nhất đã cũ 8 ngày")

    def test_real_stale_ec_is_rejected(self):
        with self.assertRaises(HTTPException) as caught:
            daily_forecast.predict("RACH_MUONG", "2026-11-20", 1)
        self.assertEqual(caught.exception.status_code, 422)
        self.assertEqual(caught.exception.detail, "EC công bố gần nhất đã cũ 174 ngày")
