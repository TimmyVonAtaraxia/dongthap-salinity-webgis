import unittest

import pandas as pd

from scripts.processing.load_enrichment_staging_20261129 import to_staging_rows


class LoadStagingTests(unittest.TestCase):
    def test_time_and_date_are_mutually_exclusive(self):
        fields = dict(station="VAM_KENH", observation_date="2026-02-04", aggregation="tidal_peak_am",
                      ec_mS_m=625, source_id="bulletin")
        source = pd.DataFrame([dict(fields, observation_time_local="07:00"), dict(fields, observation_time_local="")])
        rows = to_staging_rows(source, "ec_unified.csv", "manifest.json", "a" * 64)
        self.assertTrue((rows.observation_time.notna() ^ rows.observation_date.notna()).all())
        self.assertEqual(rows.observation_time.iloc[0].isoformat(), "2026-02-04T07:00:00+07:00")
        self.assertEqual(rows.observation_date.iloc[1].isoformat(), "2026-02-04")
        self.assertEqual(list(rows.time_precision), ["instant_with_offset", "date_only"])
        self.assertEqual(list(rows.source_row_number), [1, 2])
        self.assertEqual(list(rows.data_type), ["OBSERVED", "OBSERVED"])
        self.assertTrue(rows.available_at.isna().all())

    def test_invalid_dates_and_infinite_values_are_rejected(self):
        fields = dict(station="VAM_KENH", observation_date="2026-02-04", aggregation="tidal_peak_am",
                      ec_mS_m=625, source_id="bulletin", observation_time_local="")
        source = pd.DataFrame([dict(fields, observation_date="2026-02-31"), dict(fields, ec_mS_m=float("inf"))])
        self.assertTrue(to_staging_rows(source, "ec_unified.csv", "manifest.json", "a" * 64).empty)
