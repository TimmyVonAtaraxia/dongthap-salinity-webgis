import json
from pathlib import Path
import tempfile
import unittest

import pandas as pd
from fastapi.testclient import TestClient

from backend.auth.current_user import AuthenticatedUser, read_optional_user
from backend.auth.roles import Role
from backend.domain.daily_ec import ROOT, DAILY_REGISTRY, load_daily_model
from backend.main import app


class DailyApiTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.addCleanup(app.dependency_overrides.pop, read_optional_user, None)

    def authenticate(self, role=Role.FIELD_STAFF):
        app.dependency_overrides[read_optional_user] = lambda: AuthenticatedUser("test", "test", "Test", role)

    def test_catalogue_roles_and_gates(self):
        self.authenticate()
        response = self.client.get("/api/v1/daily/catalog")
        self.assertEqual(response.status_code, 200)
        stations = {item["station"]: item for item in response.json()["items"]}
        self.assertEqual(set(stations), {"RACH_MUONG", "VAM_KENH", "VAM_GIONG"})
        self.assertIn("gate", stations["RACH_MUONG"])
        self.assertEqual(stations["VAM_KENH"]["gate"]["status"], "NOT_APPLICABLE")
        self.assertEqual(stations["VAM_GIONG"]["gate"]["status"], "NOT_APPLICABLE")
        self.assertEqual(stations["VAM_KENH"]["selected_model"]["1"], "persistence")
        self.assertIn("lạc quan", stations["VAM_GIONG"]["selection_limitation"])

    def test_predict_and_missing_features(self):
        self.authenticate()
        for station in ("RACH_MUONG", "VAM_KENH", "VAM_GIONG"):
            with self.subTest(station=station):
                predictions = pd.read_csv(ROOT / f"runs/daily_ec/{station.lower()}/20261129T_DAILY_V2/predictions.csv")
                _, manifest = load_daily_model(station)
                for h in (1, 3, 7):
                    selected = manifest["selected_model"][str(h)]
                    first = predictions[predictions.h.eq(h) & predictions.model.eq(selected)
                                        & predictions.ec_age_days.le(7)].iloc[0]
                    query = {"station": station, "issue_date": first.issue_date, "h": h}
                    response = self.client.get("/api/v1/daily/predict", params=query)
                    self.assertEqual(response.status_code, 200, response.text)
                    self.assertEqual(response.json()["model"], selected)
                    self.assertIsNone(response.json()["fallback_reason"])
                    self.assertAlmostEqual(response.json()["ec_mS_m"], first.predicted, places=7)
                    self.assertEqual(response.json()["target_date"], first.target_date)
                    self.assertEqual(response.json()["protocol"], "exploratory_after_holdout")
        missing = self.client.get("/api/v1/daily/predict", params={"station": "RACH_MUONG", "issue_date": "2000-01-01", "h": 1})
        self.assertEqual(missing.status_code, 422)
        self.assertIn("ec_last_published", missing.json()["detail"]["missing_features"])

    def test_stale_ec_and_real_missing_water_level_fallback(self):
        self.authenticate()
        stale = self.client.get("/api/v1/daily/predict", params={
            "station": "RACH_MUONG", "issue_date": "2026-11-20", "h": 1})
        self.assertEqual(stale.status_code, 422)
        self.assertEqual(stale.json()["detail"], "EC công bố gần nhất đã cũ 174 ngày")
        response = self.client.get("/api/v1/daily/predict", params={
            "station": "VAM_GIONG", "issue_date": "2026-02-19", "h": 7})
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        self.assertEqual(result["model"], "persistence")
        self.assertIn("vamkenh_wl_t1", result["fallback_reason"])
        self.assertLessEqual(result["features"]["ec_age_days"], 7)
        self.assertEqual(result["ec_mS_m"], result["features"]["ec_last_published"])

    def test_router_rejects_public_access(self):
        self.assertEqual(self.client.get("/api/v1/daily/catalog").status_code, 401)
        self.authenticate(Role.PUBLIC)
        self.assertEqual(self.client.get("/api/v1/daily/catalog").status_code, 403)

    def test_model_checksum_mismatch_is_rejected(self):
        registry = json.loads(DAILY_REGISTRY.read_text(encoding="utf-8"))
        registry["models"]["RACH_MUONG"]["model_sha256"] = "0" * 64
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "registry.json"
            path.write_text(json.dumps(registry), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "checksum|SHA-256"):
                load_daily_model("RACH_MUONG", path)
