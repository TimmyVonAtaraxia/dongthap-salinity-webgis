import csv
import os
import unittest
from pathlib import Path
from unittest.mock import patch

from backend.services import spatial_simulation as simulation

FIXTURE = Path(__file__).resolve().parent / "fixtures/station_location_v3_TEST_FIXTURE.csv"


class DailySpatialSimulationTests(unittest.TestCase):
    def setUp(self):
        environment = dict(os.environ, WEBGIS_RESEARCH_MODE="snapshot", WEBGIS_STATION_LOCATION_FILE=str(FIXTURE))
        for name in ("WEBGIS_RESEARCH_FILE", "WEBGIS_GATE_RIVER_LINK_FILE", "WEBGIS_DAILY_INTERPOLATION_METHOD"):
            environment.pop(name, None)
        configured = patch.dict(os.environ, environment, clear=True)
        configured.start()
        self.addCleanup(configured.stop)
        simulation.clear_daily_caches()
        self.addCleanup(simulation.clear_daily_caches)

    def test_boundary_applies_factors_and_cap(self):
        config = {"dry_months": [3], "dry_factor": 10, "wet_factor": 1.5,
                  "upstream_gradient_factor": 0.4, "cap_ec_mS_m": 1300}
        month = {"year_month": "2023-03", "my_tho_ec_mS_m": 100, "tan_chau_ec_mS_m": 20}
        with patch.object(simulation, "estuary_config", return_value=config):
            self.assertEqual(simulation._anchors(month)[0][-1], (175, 1032))
            month["my_tho_ec_mS_m"] = 200
            self.assertEqual(simulation._anchors(month)[0][-1], (175, 1300))

    def test_daily_anchor_uses_one_type_and_route_km(self):
        # WP D: the 2026-02-10 Vam Kenh anchor is the daily max of the two tidal peaks only, on GRIT route km.
        day = "2026-02-10"
        frame = simulation.simulation_daily_frame(day, observation_type="daily_max_2peaks", anchor_policy="STRICT")
        route = next(r for r in frame["routes"] if r["route_id"] == "CUA_TIEU")
        point = next(a for a in route["anchors"] if a["station"] == "VAM_KENH")
        with simulation.DAILY_EC_PATH.open(encoding="utf-8", newline="") as stream:
            peaks = [float(row["ec_mS_m"]) for row in csv.DictReader(stream)
                     if row["observation_date"] == day and row["station"] == "VAM_KENH"
                     and row["aggregation"] in ("tidal_peak_am", "tidal_peak_pm")]
        self.assertAlmostEqual(point["chainage_km"], 1.850856, delta=0.01)
        self.assertAlmostEqual(point["ec_mS_m"], max(peaks), places=6)
        self.assertIn("tiengiang", point["source_id"])
        self.assertFalse(frame["assumptions"]["estuary_boundary_applied"])
        self.assertEqual(frame["boundary_conditions"], [])

    def test_daily_dates_and_monthly_compatibility(self):
        dates = simulation.simulation_daily_dates("daily_max_2peaks", "STRICT")
        self.assertNotIn("2024-04-02", dates["items"])  # no tidal-peak pair on that day
        frame = simulation.simulation_daily_frame("2024-04-02")
        self.assertTrue(frame["strict_segments"])
        self.assertEqual({f["properties"]["ec_mS_m"] for f in frame["strict_segments"]}, {None})
        self.assertEqual(frame["river_segments"], [])
        month = simulation.simulation_frame("2024-04")
        self.assertEqual(len(month["gates"]), 27)
        self.assertEqual(len(month["river_segments"]), 35)
        self.assertTrue(month["assumptions"]["estuary_boundary_applied"])


if __name__ == "__main__":
    unittest.main()
