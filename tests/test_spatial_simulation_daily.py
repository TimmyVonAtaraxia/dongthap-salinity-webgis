import csv
import unittest
from unittest.mock import patch

from backend.services import spatial_simulation as simulation


class DailySpatialSimulationTests(unittest.TestCase):
    def test_boundary_applies_factors_and_cap(self):
        config = {"dry_months": [3], "dry_factor": 10, "wet_factor": 1.5,
                  "upstream_gradient_factor": 0.4, "cap_ec_mS_m": 1300}
        month = {"year_month": "2023-03", "my_tho_ec_mS_m": 100, "tan_chau_ec_mS_m": 20}
        with patch.object(simulation, "estuary_config", return_value=config):
            self.assertEqual(simulation._anchors(month)[0][-1], (175, 1032))
            month["my_tho_ec_mS_m"] = 200
            self.assertEqual(simulation._anchors(month)[0][-1], (175, 1300))

    def test_daily_anchor_and_calibration_limitations(self):
        day = "2026-02-10"
        frame = simulation.simulation_daily_frame(day)
        point = next(item for item in frame["boundary_conditions"] if item.get("station") == "VAM_KENH")
        with simulation.DAILY_EC_PATH.open(encoding="utf-8", newline="") as stream:
            daily_max = max(float(row["ec_mS_m"]) for row in csv.DictReader(stream)
                            if row["observation_date"] == day and row["station"] == "VAM_KENH"
                            and row["aggregation"] != "period_max")
        self.assertEqual(point["chainage_km"], 173.152)
        self.assertAlmostEqual(point["ec_mS_m"], daily_max, places=6)
        self.assertIn("tiengiang", point["source_id"])
        assumptions = frame["assumptions"]
        self.assertEqual(assumptions["estuary_boundary_version"], "ESTUARY_BOUNDARY_V2_20261129")
        self.assertEqual(assumptions["estuary_fit_pairs"], 6)
        self.assertEqual(assumptions["estuary_fit_wet_pairs"], 0)
        self.assertEqual(assumptions["estuary_calibration_source"], "ODM_PERIOD_MAX")

    def test_daily_fallback_and_monthly_compatibility(self):
        day = "2024-04-02"
        self.assertNotIn(day, simulation.simulation_daily_dates()["items"])
        frame = simulation.simulation_daily_frame(day)
        self.assertEqual(frame["boundary_conditions"][-1]["chainage_km"], 175)
        self.assertTrue(frame["assumptions"]["estuary_boundary_applied"])
        month = simulation.simulation_frame("2024-04")
        self.assertEqual(len(month["gates"]), 27)
        self.assertEqual(len(frame["river_segments"]), 35)
