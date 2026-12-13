"""Salinity sources in the common flow: side-by-side comparison, explicit label kinds, leakage-free features, serving schema."""
import os
import sys
import unittest
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
SUP = ROOT / 'data/derived/staging_supplement_20261210'
sys.path.insert(0, str(ROOT / 'scripts/research'))


@unittest.skipUnless((SUP / 'manifest.json').is_file(), 'staging supplement not built')
class HistoryEcKindTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.pop('WEBGIS_STATION_RESEARCH_DIR', None)
        os.environ.pop('WEBGIS_STAGING_SUPPLEMENT_DIR', None)

    def test_history_marks_measured_and_converted_ec(self):
        from backend.services import station_research
        kinds = {i['parameter']: i['ec_kind'] for i in station_research.history('MYTHO', True, limit=5000)['items']}
        self.assertEqual(kinds.get('EC'), 'MEASURED_EC')
        app = station_research.history('APP_MYTHO', True, limit=5)['items']
        self.assertTrue(app and all(i['ec_kind'] == 'CONVERTED_FROM_SALINITY' and i['unit_native'] == 'g/L' for i in app))


@unittest.skipUnless((SUP / 'manifest.json').is_file(), 'staging supplement not built')
class LabelKindTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.pop('WEBGIS_STATION_RESEARCH_DIR', None)
        os.environ.pop('WEBGIS_STAGING_SUPPLEMENT_DIR', None)
        import global_forecast_audit as audit
        cls.audit = audit
        cls.table = audit.targets()

    def test_app_daily_max_is_its_own_label_kind_with_app_mytho(self):
        app = self.table[self.table.target_type == 'app_dmax']
        self.assertEqual(set(app.station_id), {'APP_MYTHO', 'VAM_GIONG', 'VAM_KENH', 'XUAN_HOA'})
        self.assertFalse(app.duplicated(['station_id', 'date']).any())
        self.assertIn('app_daily_max', self.audit.LABELS['app_dmax'])
        # bulletin tidal peaks never become app labels and the app max never becomes a peak2 label
        peak2 = self.table[self.table.target_type == 'peak2']
        self.assertNotIn('APP_MYTHO', set(peak2.station_id))

    def test_h07_takes_only_readings_at_exactly_07_00(self):
        h07 = self.table[(self.table.target_type == 'h07') & (self.table.station_id == 'MEKONG_CONG_XUAN_HOA_CG_TG')]
        self.assertEqual(sorted(h07.date.dt.strftime('%Y-%m-%d')), ['2026-12-06', '2026-12-07'])
        self.assertAlmostEqual(float(h07[h07.date == '2026-12-07'].value.iloc[0]), 0.08)

    def test_features_never_read_labels_after_the_origin(self):
        import train_daily_delivery as training
        from backend.services import station_research
        own = self.table[self.table.target_type == 'app_dmax']
        stations = station_research.snapshot()['stations']
        ids = sorted(own.station_id.unique())
        origin = pd.Timestamp('2026-02-15')
        full = training.features('XUAN_HOA', origin, 3, training.series_index(own), stations, ids, {}, kind='app_dmax')
        cut = training.features('XUAN_HOA', origin, 3, training.series_index(own[own.date <= origin]), stations, ids, {}, kind='app_dmax')
        self.assertEqual(full, cut)


@unittest.skipUnless((SUP / 'manifest.json').is_file(), 'staging supplement not built')
class ServingSchemaTests(unittest.TestCase):
    def test_existing_bundle_still_serves_with_supplement_stations_in_the_catalogue(self):
        from backend.services import trained_daily
        if not trained_daily.bundle():
            self.skipTest('no trained bundle')
        values, meta = trained_daily.reference_values('2026-12-08', '2026-12-07', 'h07', 'RF')
        self.assertTrue(values)
        self.assertNotIn('APP_MYTHO', values)


if __name__ == '__main__':
    unittest.main()
