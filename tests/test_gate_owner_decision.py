"""Owner decision 01/12/2026 section 8: no gate in the decision gets an interpolated EC or a physical merge."""
import csv
import unittest
from pathlib import Path

from backend.domain import daily_anchors as da

ROOT = Path(__file__).resolve().parents[1]
DECISION = ROOT / "data/metadata/gates/gate_link_review_20261201/owner_decision_20261201.csv"
LINKS = ROOT / "data/metadata/gates/gate_river_link_reviewed.csv"
CROSSWALK = ROOT / "data/metadata/gates/gate_crosswalk_db_catalog.csv"


def rows(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


class GateOwnerDecisionTests(unittest.TestCase):
    def setUp(self):
        self.decision = rows(DECISION)
        self.links = {r["gate_code"]: r for r in rows(LINKS)}

    def test_three_priority_pairs_only_and_none_verified(self):
        pairs = {(r["gate_code_db"], r["gate_code_catalog"]) for r in self.decision
                 if r["identity_decision"] == "PRIORITY_IDENTITY_CANDIDATE_NOT_MERGED"}
        self.assertEqual(pairs, {("DTG001", "GATE_TG_005"), ("DTG007", "GATE_TG_101"), ("DTG010", "GATE_TG_174")})
        self.assertFalse(any("VERIFIED" in r["identity_decision"] or "VERIFIED" == r["link_decision"]
                             for r in self.decision))

    def test_no_decided_gate_gets_an_interpolated_ec(self):
        anchors = {"CUA_TIEU": [dict(station="A", chainage_km=0.0, ec_mS_m=500.0),
                                dict(station="B", chainage_km=60.0, ec_mS_m=100.0)]}
        codes = {c for r in self.decision for c in (r["gate_code_db"], r["gate_code_catalog"]) if c}
        for code in codes:
            link = self.links.get(code)
            if link is None:
                continue
            self.assertNotEqual(link["link_status"], "VERIFIED", code)
            out = da.gate_daily_estimate(link, anchors, "LINEAR")
            self.assertIsNone(out["ec_mS_m"], code)

    def test_xuan_hoa_blocked_and_placeholders_off_map(self):
        xuan_hoa = [r for r in self.decision if r["gate_code_catalog"] == "GATE_TG_001" and r["row_type"] == "CATALOG_GATE"]
        self.assertEqual([r["spatial_use"] for r in xuan_hoa], ["BLOCKED_COORDINATE_CONFLICT"])
        placeholders = {r["gate_code_db"] for r in self.decision if r["map_display"].startswith("OFF_MAP")}
        self.assertEqual(placeholders, {"DTG013", "DTG014", "DTG015"})

    def test_rach_muong_keeps_its_own_river_system(self):
        for r in self.decision:
            if "GATE_TG_174" in (r["gate_code_catalog"],) or r["gate_code_db"] == "DTG010":
                self.assertTrue(r["river_system_note"].startswith("RACH_MUONG_OWN_SYSTEM"), r["row_id"])

    def test_crosswalk_has_no_physical_merge(self):
        for r in rows(CROSSWALK):
            self.assertNotIn("MERGED", " ".join(r.values()).upper(), r)


if __name__ == "__main__":
    unittest.main()
