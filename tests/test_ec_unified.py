import tempfile
import unittest
from pathlib import Path

import pandas as pd

from scripts.build_ec_unified_20261129 import build, observation_date, parse_clock


class UnifiedECTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.out = Path(folder.name)
        cls.manifest = build(cls.out)
        cls.frame = pd.read_csv(cls.out / "ec_unified.csv", keep_default_na=False)
        cls.duplicates = pd.read_csv(cls.out / "duplicates.csv")

    def test_columns_exact(self):
        self.assertEqual(list(self.frame.columns), [
            "station", "observation_date", "observation_time_local", "aggregation",
            "ec_mS_m", "source_id", "source_file", "source_row",
        ])

    def test_row_accounting(self):
        rejected = pd.read_csv(self.out / "rejected.csv")
        self.assertEqual(self.manifest["source_rows"], len(self.frame) + len(rejected) + len(self.duplicates))
        self.assertIn("OBSERVATION_TIME_MISSING", set(rejected.reject_reason))

    def test_interpolated_sections_remain_separate(self):
        from scripts.build_ec_unified_20261129 import ROOT

        source = "zenodo_salinity_sections_20261129"
        for name in ("ec_unified", "duplicates", "rejected"):
            rows = pd.read_csv(self.out / f"{name}.csv")
            self.assertNotIn(source, set(rows.source_id))
        sections = pd.read_csv(ROOT / "data/external" / source / "sections_long.csv")
        self.assertEqual(len(sections), 2700)
        self.assertTrue({"depth_m", "distance_from_sea_km"} <= set(sections))
        self.assertNotIn(source, self.manifest["source_counts"])

    def test_mytho_692_present(self):
        selected = self.frame[self.frame.station.eq("MY_THO") & self.frame.observation_date.eq("2020-03-15")]
        self.assertEqual(list(selected.ec_mS_m), [692.0])
        self.assertEqual(list(selected.source_id), ["mrc_raw"])

    def test_peak_time_parsed(self):
        self.assertEqual(parse_clock("10,20(3h10)"), "03:10")
        row = self.frame[
            self.frame.station.eq("LONG_HAI") & self.frame.observation_date.eq("2026-05-29")
            & self.frame.observation_time_local.eq("03:10")
        ]
        self.assertTrue(any(abs(row.ec_mS_m - 1593.75) < 1e-8))

    def test_dedup_priority(self):
        lost = self.duplicates[(self.duplicates.station == "MY_THO")
                               & (self.duplicates.source_id == "mrc_inventory_20261129")]
        self.assertGreater(len(lost), 50)
        self.assertTrue(lost.kept_source_id.eq("mrc_raw").all())

    def test_time_audit_applied(self):
        self.assertEqual(observation_date("2024-03-05", {
            "audit_flag": "YEAR_SUSPECT", "corrected_observation_date": "2025-03-05",
        }), ("2025-03-05", ""))
        self.assertEqual(observation_date("2024-03-05", {
            "audit_flag": "YEAR_SUSPECT", "corrected_observation_date": "",
        }), ("", "YEAR_SUSPECT"))
        row = self.frame[self.frame.source_id.eq("tiengiang_dry_notices_20261129") & self.frame.source_row.eq(2)]
        self.assertEqual(list(row.observation_date), ["2025-03-05"])
