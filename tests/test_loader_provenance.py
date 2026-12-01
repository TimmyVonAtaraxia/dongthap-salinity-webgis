"""Every unified row must resolve to its cited source row before an acceptance load (01/12/2026).

Before this rule, a non-MRC row whose source file was missing or had a different checksum was
loaded without provenance and without any error, so a load could look complete while 2,851
bulletin and period-max rows had no source trace.
"""
import importlib.util
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("load_acceptance", ROOT / "scripts/db/load_acceptance.py")
acc = importlib.util.module_from_spec(spec)
sys.modules["load_acceptance"] = acc
spec.loader.exec_module(acc)


def unified(source_id, source_file, status):
    row = dict(station="VAM_KENH", observation_date="2025-02-01", observation_time_local="", aggregation="period_max",
               ec_mS_m="312.5", source_id=source_id, source_file=source_file, source_row="2")
    return dict(rows=[row], source_files={source_file: status} if status is not None else {})


class StrictProvenanceTest(unittest.TestCase):
    def check(self, status, reason, source_id="odm_salinity_20261129"):
        data = unified(source_id, "data/raw/observations/odm_salinity_20261129/period_maxima.csv", status)
        valid, invalid = acc.build_unified_rows(data, ROOT, {})
        self.assertEqual(valid, [])
        self.assertEqual([r["reason"] for r in invalid], [reason])

    def test_missing_non_mrc_source_file_is_invalid(self):
        self.check(dict(exists=False, sha256_ok=False), "SOURCE_FILE_MISSING")

    def test_non_mrc_checksum_mismatch_is_invalid(self):
        self.check(dict(exists=True, sha256_ok=False), "SOURCE_CHECKSUM_MISMATCH")

    def test_source_file_not_in_manifest_is_invalid(self):
        self.check(None, "SOURCE_FILE_NOT_IN_MANIFEST")

    def test_missing_mrc_source_file_is_invalid(self):
        self.check(dict(exists=False, sha256_ok=False), "SOURCE_FILE_MISSING", source_id="mrc_inventory_20261129")


if __name__ == "__main__":
    unittest.main()
