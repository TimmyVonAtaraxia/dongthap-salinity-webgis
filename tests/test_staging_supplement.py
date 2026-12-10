"""Staging supplement 2026-12-10: app ĐBSCL V2 daily max, XMAN Bến Tre/Vĩnh Long, Nam Măng Thít (internal only)."""
import csv
import json
import os
import unittest
from unittest.mock import patch
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SUP = ROOT / 'data/derived/staging_supplement_20261210'


@unittest.skipUnless((SUP / 'manifest.json').is_file(), 'staging supplement not built')
class StagingSupplementTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.pop('WEBGIS_STATION_RESEARCH_DIR', None)
        os.environ.pop('WEBGIS_STAGING_SUPPLEMENT_DIR', None)
        from backend.services import station_research, station_page, tien_river_analysis
        cls.R, cls.P, cls.T = station_research, station_page, tien_river_analysis
        with (SUP / 'observations.csv').open(encoding='utf-8', newline='') as f:
            cls.rows = list(csv.DictReader(f))

    def test_every_row_keeps_source_statistic_time_and_evidence(self):
        for r in self.rows:
            self.assertTrue(r['source_dataset'] and r['statistic'] and r['day'] and r['evidence_ref'], r)
            self.assertEqual(r['rights_class'], 'INTERNAL')
        app = [r for r in self.rows if r['statistic'] == 'app_daily_max']
        self.assertTrue(all(r['source_app'] and r['captured_at_local'] and r['extraction_method'] for r in app))
        self.assertEqual({r['unit'] for r in app}, {'VAM_GIONG', 'XUAN_HOA', 'APP_MYTHO', 'VAM_KENH'})

    def test_no_forecast_rows_and_duplicate_sources_removed(self):
        self.assertFalse([r for r in self.rows if r['record_kind'] != 'OBSERVATION'])
        keys = [(r['unit'], r['parameter'], r['statistic'], r['observation_date'], r['observation_time_local'], r['period_start'],
                 r['period_end'], r['source_dataset']) for r in self.rows]
        self.assertEqual(len(keys), len(set(keys)))
        self.assertFalse([r for r in self.rows if r['source_dataset'] == 'nammangthit_w03_2026'])
        self.assertEqual(sum(r['source_dataset'] == 'vilo_xman_20261203' for r in self.rows), 1)

    def test_app_mytho_and_mekong_xuan_hoa_keep_their_own_ids(self):
        self.assertFalse([r for r in self.rows if r['unit'] == 'MYTHO'])
        stations = {s['station_id']: s for s in json.loads((SUP / 'stations.json').read_text(encoding='utf-8'))}
        self.assertIsNone(stations['APP_MYTHO']['linked_station'])   # own station 'Mỹ Tho' in the common pipeline
        self.assertEqual(stations['APP_MYTHO']['name'], 'Mỹ Tho')
        self.assertEqual(stations['MEKONG_CONG_XUAN_HOA_CG_TG']['linked_station'], 'XUAN_HOA')
        self.assertIsNone(stations['MEKONG_TAN_NHUAN_DONG_CT_DT']['location'])
        merged = self.R.snapshot()['by_unit']
        self.assertFalse([r for r in merged['MYTHO'] if r.get('supplement')])

    def test_duplicate_classes_follow_statistic_window_source(self):
        classes = {r['duplicate_class'] for r in self.rows}
        self.assertNotIn('DUPLICATE_RECORD', classes)
        self.assertLessEqual(classes, {'NEW_STATION_DAY', 'SAME_STATISTIC_OTHER_SOURCE', 'COMPARABLE_TIDAL_PEAKS_BOTH', 'COMPARABLE_ONE_TIDAL_PEAK',
                                       'COMPARABLE_OTHER_WINDOW', 'OTHER_STATISTIC_SAME_DAY', 'NOT_SALINITY_NEW_RECORD'})
        both = [r for r in self.rows if r['duplicate_class'] == 'COMPARABLE_TIDAL_PEAKS_BOTH']
        self.assertTrue(both and all(r['comparable_statistics'] == 'tidal_peak_am+tidal_peak_pm' for r in both))
        one = [r for r in self.rows if r['duplicate_class'] == 'COMPARABLE_ONE_TIDAL_PEAK']
        self.assertTrue(one and all(r['comparable_statistics'] in ('tidal_peak_am', 'tidal_peak_pm') for r in one))
        other = [r for r in self.rows if r['duplicate_class'] == 'COMPARABLE_OTHER_WINDOW']
        self.assertTrue(other and all(r['comparable_statistics'] == 'max_to_morning' for r in other))
        self.assertTrue(all(r['parameter'] != 'salinity' for r in self.rows if r['duplicate_class'] == 'NOT_SALINITY_NEW_RECORD'))

    def test_mekong_salinity_series_never_mixes_ph_or_water_level(self):
        values = self.P._salinity_days('MEKONG_TAN_NHUAN_DONG_CT_DT', True, 'app_instant', 'value_native')[0]
        self.assertEqual(values['2026-12-08'][0], 0.29)
        level = self.P._supplement_param_days('MEKONG_TAN_NHUAN_DONG_CT_DT', 'water_level', True)[0]
        self.assertEqual(level['2026-12-08'][0], 141.0)
        page = self.P.page('MEKONG_TAN_NHUAN_DONG_CT_DT', True)
        ids = {v['id'] for g in page['groups'] for v in g['variables'] if v['first']}
        self.assertEqual(ids, {'salinity', 'ec', 'app_salinity_marks', 'app_ph', 'app_water_level'})
        with patch.dict(os.environ, WEBGIS_RESEARCH_MODE='snapshot'):   # archive CSV only; the live DB grows every day
            data = self.P.continuous_dataset('MEKONG_TAN_NHUAN_DONG_CT_DT', True, '2026-12-01', '2026-12-10', 'day', 'app_instant')
        self.assertEqual(data['summary']['tide_buckets'], 0)
        # the buoy has an owner-approved APPROXIMATE location since batch 3 (10/12/2026), so the nearest weather cell joins
        self.assertEqual(data['summary']['meteo_days'], 6)   # archive CSV ends 2026-12-06

    def test_mekong_batch2_marks_integrated_once_with_right_units(self):
        xh = [r for r in self.rows if r['unit'] == 'MEKONG_CONG_XUAN_HOA_CG_TG']
        sal = {(r['day'], r['observation_time_local']) for r in xh if r['parameter'] == 'salinity'}
        self.assertEqual(len([r for r in xh if r['parameter'] == 'salinity']), len(sal))
        self.assertEqual(len([d for d in sal if d[0] in ('2026-12-06', '2026-12-07')]), 192)
        level = [r for r in xh if r['parameter'] == 'water_level' and r['day'] == '2026-12-07']
        self.assertEqual(len(level), 96)
        self.assertTrue(all(r['unit_native'].startswith('cm') for r in level))
        self.assertTrue(all(r['unit_native'] == 'g/L' for r in xh if r['parameter'] == 'salinity'))
        marks = self.P._supplement_marks('MEKONG_CONG_XUAN_HOA_CG_TG', 'salinity')
        self.assertIn(('2026-12-07T07:00', 0.08), marks)

    def test_near_07h_value_carries_actual_time(self):
        found = self.P._salinity_days('MEKONG_CONG_XUAN_HOA_CG_TG', True, 'app_instant', 'value_native')[0]
        self.assertEqual(found['2026-12-07'], (0.08, 'mekong_rynan_batch2_20261208 · đo lúc 07:00'))
        self.assertTrue(found['2026-11-30'][1].endswith('đo lúc 06:45'))
        data = self.P.continuous_dataset('MEKONG_CONG_XUAN_HOA_CG_TG', True, '2026-11-30', '2026-11-30', 'day', 'app_instant')
        self.assertIn('đo lúc 06:45', data['rows'][0]['salinity_obs_source'])
        self.assertIn('salinity_obs_source', self.P.CONTINUOUS_CSV_COLUMNS)

    def test_nam_mang_thit_is_one_sample_with_day_precision(self):
        nmt = [r for r in self.rows if r['statistic'] == 'campaign_sample']
        self.assertTrue(all(r['period_start'] == '' and r['period_end'] == '' and r['time_precision'].startswith('DAY_ONLY') for r in nmt))
        self.assertIn('Không phải cực đại hay trung bình ngày', self.P.STATISTIC_MEANING['campaign_sample'])
        series = self.P.series('NMT_MT3', True, 'salinity', '2025-01-01', '2025-12-31', 'day', 'campaign_sample')
        self.assertEqual(series['variables'][0]['statistic'], 'campaign_sample')
        self.assertIn('một mẫu', series['variables'][0]['statistic_meaning'].lower())

    def test_supplement_latest_has_no_rf_tide_and_hides_values_from_anonymous(self):
        staff = self.P.latest('MEKONG_CONG_XUAN_HOA_CG_TG', True)
        items = [i for g in staff['groups'] for i in g['items']]
        # Weather now joins: the buoy has an owner-approved APPROXIMATE position since 10/12/2026 (alias of Cống Xuân Hòa).
        # Model (RF) and tide items still never appear for a supplement station.
        self.assertFalse({i['variable'] for i in items} & {'rf_today', 'tide_max', 'tide_range'})
        self.assertIsNone(staff['near_realtime_summary']['rf_today_g_l'])
        for sid in ('MEKONG_CONG_XUAN_HOA_CG_TG', 'APP_MYTHO', 'NMT_MT3'):
            anon = self.P.latest(sid, False)
            self.assertIsNone(anon['near_realtime_summary']['latest_observed_salinity_g_l'])
            self.assertTrue(all(i['value'] is None for g in anon['groups'] for i in g['items'] if i['variable'] in ('salinity', 'app_water_level', 'app_ph')))

    def test_mekong_water_level_chart_hidden_but_kept_in_csv(self):
        page = self.P.page('MEKONG_CONG_XUAN_HOA_CG_TG', True)
        variables = {v['id']: v for g in page['groups'] for v in g['variables']}
        self.assertIn('hệ cao độ', variables['app_water_level']['chart_hidden'])
        self.assertNotIn('chart_hidden', variables['app_salinity_marks'])
        latest = self.P.latest('MEKONG_CONG_XUAN_HOA_CG_TG', True)
        self.assertNotIn('app_water_level', {i['variable'] for g in latest['groups'] for i in g['items']})
        series = self.P.series('MEKONG_CONG_XUAN_HOA_CG_TG', True, 'app_water_level', '2026-12-07', '2026-12-07', 'hour', 'app_instant')
        text = self.P.series_csv(series, True)
        self.assertIn('2026-12-07T07:00+07:00,app_water_level,-79.0,cm', text)

    def test_vam_giong_point_one_kept_with_unverified_note(self):
        flagged = [r for r in self.rows if 'APP_DISPLAYED_UNVERIFIED' in r['quality_flag']]
        self.assertEqual(len(flagged), 31)
        self.assertTrue(all(r['unit'] == 'VAM_GIONG' and r['value_native'] == '0.1'
                            and r['value_note'] == 'giá trị app hiển thị, chưa kiểm chứng' for r in flagged))
        found = self.P._salinity_days('VAM_GIONG', True, 'app_daily_max', 'value_native')[0]
        self.assertEqual(found['2025-12-15'][0], 0.1)
        self.assertIn('chưa kiểm chứng', found['2025-12-15'][1])

    def test_manifest_checksums_match(self):
        import hashlib
        manifest = json.loads((SUP / 'manifest.json').read_text(encoding='utf-8'))
        for name, digest in manifest['files'].items():
            self.assertEqual(hashlib.sha256((SUP / name).read_bytes()).hexdigest(), digest, name)

    def test_supplement_never_reaches_models_or_interpolation(self):
        base = self.R.base_snapshot()
        self.assertFalse(any(r.get('supplement') for rows in base['by_unit'].values() for r in rows))
        merged = self.R.snapshot()
        self.assertTrue(any(r.get('supplement') for r in merged['by_unit']['VAM_KENH']))
        daily = self.R._daily_values(merged, 'daily_max_2peaks')
        self.assertFalse([u for u in daily.get('2026-03-15', {}) if u.startswith(('XMAN_', 'NMT_'))])

    def test_supplement_is_internal_only(self):
        self.assertEqual(self.R.history('VAM_KENH', False, statistic='app_daily_max')['total'], 0)
        internal = self.R.history('VAM_KENH', True, statistic='app_daily_max')
        self.assertGreater(internal['total'], 0)
        self.assertTrue(internal['items'][0]['evidence_ref'])

    def test_station_page_offers_only_statistics_the_station_has(self):
        def stats(sid):
            page = self.P.page(sid, True)
            return next(v for g in page['groups'] for v in g['variables'] if v['id'] == 'salinity')['statistics']
        self.assertIn('app_daily_max', stats('XUAN_HOA'))
        self.assertEqual(stats('XMAN_VAM_THOM'), ['period_max'])
        self.assertEqual(stats('NMT_MT3'), ['campaign_sample'])

    def test_tien_chart_app_series_is_separate_and_has_no_rf(self):
        data = self.T.monthly_trends(True, '2025', 'app_daily_max')
        self.assertEqual(data['rf_status']['status'], 'NOT_TRAINED')
        vk = next(s for s in data['stations'] if s['station_id'] == 'VAM_KENH')
        month = next(m for m in vk['months'] if m['obs_days'])
        self.assertTrue(month['obs_max_evidence'])
        self.assertEqual(month['obs_max_window_status'], 'DAY_ONLY')


if __name__ == '__main__':
    unittest.main()
