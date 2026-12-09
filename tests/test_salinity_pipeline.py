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
class SourceCompareTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.pop('WEBGIS_STATION_RESEARCH_DIR', None)
        os.environ.pop('WEBGIS_STAGING_SUPPLEMENT_DIR', None)
        from backend.services import source_compare
        cls.C = source_compare

    def test_each_source_and_statistic_is_its_own_series(self):
        r = self.C.compare('VAM_KENH', True, '2025-01-01', '2025-12-31', 'day')
        ids = {s['id'] for s in r['series']}
        self.assertIn('app_dbscl_v2_hist_20261208|app_daily_max', ids)
        self.assertIn('tiengiang_dry_bulletins_20261129|tidal_peak_am', ids)
        labels = {s['statistic']: s['statistic_label'] for s in r['series']}
        self.assertEqual(labels['tidal_peak_am'], 'Đỉnh sáng')
        self.assertEqual(labels['tidal_peak_pm'], 'Đỉnh chiều')
        self.assertEqual(labels['app_daily_max'], 'Cực đại ngày (app)')
        # app daily max vs bulletin peaks: side by side only, never an error score
        for p in r['pairs']:
            if p['a'].split('|')[1] != p['b'].split('|')[1]:
                self.assertFalse(p['comparable'])
                self.assertNotIn('MAE', p)

    def test_error_only_for_same_statistic_and_same_time(self):
        def pt(day, time, value):
            return dict(date=day, time_local=time, period_start='', period_end='', value_g_l=value)
        series = {
            'a|tidal_peak_am': [pt('2026-01-01', '08:10', 4.0), pt('2026-01-02', '09:00', 5.0)],
            'b|tidal_peak_am': [pt('2026-01-01', '08:10', 4.5), pt('2026-01-02', '09:30', 9.9)],
            'c|app_daily_max': [pt('2026-01-01', '', 6.0)],
        }
        pairs = {(p['a'], p['b']): p for p in self.C._pairs(series)}
        same = pairs[('a|tidal_peak_am', 'b|tidal_peak_am')]
        self.assertEqual((same['n'], same['MAE']), (1, 0.5))   # 09:00 vs 09:30 is not the same reading
        other = pairs[('a|tidal_peak_am', 'c|app_daily_max')]
        self.assertFalse(other['comparable'])
        self.assertNotIn('MAE', other)

    def test_month_view_is_max_with_counts(self):
        r = self.C.compare('VAM_KENH', True, '2025-03-01', '2025-03-31', 'month', ['app_dbscl_v2_hist_20261208|app_daily_max'])
        self.assertEqual(r['month_label'], 'Lớn nhất ghi nhận trong tháng')
        point = r['series'][0]['points'][0]
        self.assertEqual(point['max_g_l'], 21.6)
        self.assertEqual(point['max_day'], '2025-03-16')
        self.assertGreaterEqual(point['n_samples'], point['n_days'])

    def test_real_reading_time_day_precision_and_notes_survive_export(self):
        text = self.C.compare_csv(self.C.compare('MEKONG_CONG_XUAN_HOA_CG_TG', True, '2026-11-30', '2026-11-30', 'day'))
        self.assertIn(',2026-11-30,06:45,', text)
        nmt = self.C.compare('NMT_MT3', True, '2025-01-01', '2025-12-31', 'day')
        self.assertTrue(all(p['time_precision'] == 'DAY_ONLY' and not p['time_local'] for s in nmt['series'] for p in s['points']))
        vg = self.C.compare('VAM_GIONG', True, '2025-12-14', '2025-12-14', 'day', ['app_dbscl_v2_hist_20261208|app_daily_max'])
        point = vg['series'][0]['points'][0]
        self.assertEqual(point['value_g_l'], 0.1)
        self.assertEqual(point['value_note'], 'giá trị app hiển thị, chưa kiểm chứng')
        mrc = self.C.compare('MYTHO', True, '2019-01-01', '2020-12-31', 'day', ['mrc_raw|monthly_sample'])
        self.assertTrue(all(p['conversion'].startswith('EC thực đo') and p['unit_native'] == 'mS/m' for p in mrc['series'][0]['points']))

    def test_history_marks_measured_and_converted_ec(self):
        from backend.services import station_research
        kinds = {i['parameter']: i['ec_kind'] for i in station_research.history('MYTHO', True, limit=5000)['items']}
        self.assertEqual(kinds.get('EC'), 'MEASURED_EC')
        app = station_research.history('APP_MYTHO', True, limit=5)['items']
        self.assertTrue(app and all(i['ec_kind'] == 'CONVERTED_FROM_SALINITY' and i['unit_native'] == 'g/L' for i in app))

    def test_anonymous_sees_no_internal_values(self):
        r = self.C.compare('APP_MYTHO', False, '2025-01-01', '2026-12-31', 'day')
        self.assertFalse(r['series'])
        self.assertTrue(r['withheld'])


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
