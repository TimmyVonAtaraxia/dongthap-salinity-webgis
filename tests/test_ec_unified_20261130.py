"""Research EC v20261130 must retain the frozen served table exactly."""
import csv
import json
import sys
import unittest
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.processing import build_ec_unified_20261130 as current


def rows(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


class UnifiedEc20261130Tests(unittest.TestCase):
    def setUp(self):
        self.out = ROOT / "data/derived/ec_unified_20261130"
        if not (self.out / "manifest.json").is_file():
            self.skipTest("Run the research builder first")

    def test_inputs_include_two_new_observed_sources(self):
        names = [source for source, _ in current.input_files()]
        self.assertIn("bulletins_2016_2020_20261129", names)
        self.assertIn("nchmf_ocr_20261129", names)

    def test_row_accounting_and_siwr_repeat_removal(self):
        manifest = json.loads((self.out / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["source_rows"], manifest["normalized_rows"] +
                         manifest["rejected_rows"] + manifest["duplicate_rows"])
        kept = rows(self.out / "ec_unified.csv")
        rejected = rows(self.out / "rejected.csv")
        duplicate = rows(self.out / "duplicates.csv")
        source = "bulletins_2016_2020_20261129"
        self.assertEqual(sum(r["source_id"] == source for r in kept + rejected + duplicate), 95)
        self.assertEqual(sum(r["source_id"] == source for r in kept), 62)
        self.assertEqual(sum(r["source_id"] == source for r in duplicate), 33)
        self.assertEqual(manifest["use_role"], "research_and_audit; not_served")

    def test_old_table_preserved_and_692_single(self):
        old = rows(ROOT / "data/derived/ec_unified_20261129/ec_unified.csv")
        new = rows(self.out / "ec_unified.csv")
        self.assertEqual(tuple(new[0]), tuple(old[0]))
        key = lambda r: (r["source_file"], r["source_row"], r["ec_mS_m"])
        self.assertFalse(Counter(map(key, old)) - Counter(map(key, new)))
        sample = [r for r in new if r["station"] == "MY_THO" and
                  r["observation_date"] == "2020-03-15" and float(r["ec_mS_m"]) == 692]
        self.assertEqual(len(sample), 1)


if __name__ == "__main__":
    unittest.main()
