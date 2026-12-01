"""Loader side of route_decision_20261201 and station_location_v5 (migration 50)."""
import csv
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("load_acceptance", ROOT / "scripts/db/load_acceptance.py")
acc = importlib.util.module_from_spec(spec)
sys.modules["load_acceptance"] = acc
spec.loader.exec_module(acc)

V4 = ROOT / "data/archive/metadata/station_location_v4_20261201/station_location_v4.csv"
V5 = ROOT / "data/metadata/stations/station_location_v5_20261201/station_location_v5.csv"
DECISIONS = ROOT / "data/spatial/river_network/route_decision_20261201/route_decision.csv"
TOPOLOGY = ROOT / "outputs/spatial/topology_review_20261201"
ROUTES = ROOT / "data/spatial/river_network/routes_v1"
V4_SHA = "ceed6f8a7114efe838c736c8a92d16e7c0bfc193dff0f3b1d8d5b8bd008336a1"


def locations(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


class RouteDecisionLoaderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.v5_sha = acc.sha256_file(V5)
        cls.routes = acc.read_routes(ROUTES, TOPOLOGY, None, cls.v5_sha, V5)

    def test_v5_is_accepted_as_derived_from_the_reviewed_v4_without_moving_points(self):
        out = acc.topology_location_ok(V5, self.v5_sha, V4_SHA)
        self.assertTrue(out["ok"])
        self.assertEqual(out["basis"], "DERIVED_WITHOUT_MOVING_POINTS")
        self.assertNotIn("lat", out["changed_fields"])

    def test_an_unrelated_location_file_is_refused(self):
        self.assertFalse(acc.topology_location_ok(V5, "0" * 64, V4_SHA)["ok"])
        with self.assertRaises(ValueError):
            acc.read_routes(ROUTES, TOPOLOGY, None, "0" * 64, V5)

    def test_decisions_match_the_topology_review(self):
        data = acc.read_route_decisions(DECISIONS, self.routes, locations(V5))
        self.assertEqual(sorted((d["location_id"], d["route_id"]) for d in data["decisions"]),
                         [("LV3_CAU_TRUONG_CHINH_TRI__CAT", "CUA_DAI"), ("LV3_CAU_TRUONG_CHINH_TRI__CAT", "CUA_TIEU")])
        self.assertEqual(data["sha256"], acc.sha256_file(DECISIONS))

    def test_decision_refused_while_the_location_is_not_a_research_anchor(self):
        with self.assertRaisesRegex(ValueError, "DAILY_ANCHOR_RESEARCH"):
            acc.read_route_decisions(DECISIONS, self.routes, locations(V4))

    def test_decision_with_a_different_chainage_is_refused(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            rows = locations(DECISIONS)
            rows[0]["projected_chainage_km"] = "49.000"
            path = tmp / "route_decision.csv"
            with path.open("w", encoding="utf-8", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
                writer.writeheader()
                writer.writerows(rows)
            with self.assertRaisesRegex(ValueError, "chainage"):
                acc.read_route_decisions(path, self.routes, locations(V5))
        finally:
            shutil.rmtree(tmp)

    def test_migration_50_keeps_the_view_contract(self):
        up = (ROOT / "sql/50_route_decision_acc.sql").read_text(encoding="utf-8")
        down = (ROOT / "sql/50_route_decision_acc_down.sql").read_text(encoding="utf-8")
        self.assertIn("ON_BRAID_APPROVED", up)
        self.assertIn("hydraulic_connectivity", up)
        self.assertNotRegex(up, r"(?i)create\s+(or\s+replace\s+)?view")
        self.assertIn("SET connectivity_status = 'ON_BRAID', resolved_route_code = 'NONE'", down)
        self.assertIn("DROP TABLE IF EXISTS dss_reference.station_route_decision", down)



@unittest.skipUnless(os.environ.get("ACC_DB_DSN") and os.environ.get("ACC_EXPECT_REAL_LOAD") == "1",
                     "needs dongthap_gis_acc after the real load (ACC_DB_DSN, ACC_EXPECT_REAL_LOAD=1)")
class RealLoadExpectedChecksTests(unittest.TestCase):
    def test_reconciliation_counts_are_plain_numbers_and_all_expected_checks_pass(self):
        import psycopg
        with psycopg.connect(os.environ["ACC_DB_DSN"]) as conn:
            cur = conn.cursor()
            cur.execute("SET TRANSACTION READ ONLY")
            rec = acc.reconcile_db(cur)
            conn.rollback()
        self.assertEqual(rec["route_decisions"]["rows"], 2)
        result = acc.compare_expected(rec)
        self.assertTrue(result["all_ok"], {k: v for k, v in result["checks"].items() if not v["ok"]})


if __name__ == "__main__":
    unittest.main()
