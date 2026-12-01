import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.audit import prospective_integrity as pi
from scripts.prospective.run_daily_cycle import COLUMNS


def fake_rows(n=4):
    rows = []
    for i in range(n):
        row = {k: "" for k in COLUMNS}
        row.update(issue_id=f"P:2026-12-0{i + 1}:A:1", protocol_id="P", issue_date=f"2026-12-0{i + 1}",
                   station="A", h="1", status="ISSUED", ec_mS_m=str(100 + i))
        rows.append(row)
    return pi.rechain(rows)


class ProspectiveIntegrityTests(unittest.TestCase):
    def test_scenarios_expected_detection(self):
        with tempfile.TemporaryDirectory() as tmp:
            results = {r["scenario"]: r["detected"] for r in pi.scenarios(fake_rows(), Path(tmp))}
        self.assertTrue(results["edit_middle_row_value"])
        self.assertTrue(results["delete_middle_row"])
        self.assertTrue(results["append_duplicate_key_valid_chain"])
        self.assertFalse(results["truncate_last_row"])
        self.assertFalse(results["rewrite_all_and_recompute_hashes"])

    def test_late_peak_is_partial(self):
        results = {r["scenario"]: r["detected"] for r in pi.label_scenarios()}
        self.assertTrue(all(results.values()), results)


if __name__ == "__main__":
    unittest.main()
