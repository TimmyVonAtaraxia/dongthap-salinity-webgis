"""Tests for supervisor upgrade items 1-4:
1. Open-Meteo lat/lon helper + cell alias fix + DIRECT_DAILY_V2 input separation.
2. Station Near Real-time latest() payload (live fallback, RF today, FES2022b tide, observed age).
3. Continuous 365-day dataset (LEFT JOIN NULL on missing days, RF separate, Day/Week/Month Max+Avg, UTF-8 BOM CSV).
4. Independent Sông Tiền analysis (12-month dynamics + chainage longitudinal profile with 1 & 4 g/L crossings).
"""
from datetime import datetime, timedelta
import io
import json
import os
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from backend.auth.current_user import AuthenticatedUser, read_optional_user
from backend.auth.roles import Role
from backend.main import app
from backend.services import openmeteo_live, station_page

STAFF = AuthenticatedUser('00000000-0000-0000-0000-000000000001', 'synthetic', 'Synthetic', Role.FIELD_STAFF)
BASE_STATIONS = '/api/v1/workspace/station-research/stations'
BASE_TIEN = '/api/v1/workspace/station-research/tien-analysis'


class OpenMeteoLiveTests(unittest.TestCase):
    def test_onshore_projection_matches_meteo_etl_convention(self):
        # 115 deg wind blows directly along the onshore axis -> full speed
        self.assertAlmostEqual(openmeteo_live.project_onshore(5.0, 115.0), 5.0, places=3)
        # 295 deg wind blows offshore -> -5.0
        self.assertAlmostEqual(openmeteo_live.project_onshore(5.0, 295.0), -5.0, places=3)
        self.assertIsNone(openmeteo_live.project_onshore(None, 90.0))

    def test_live_disabled_returns_none_without_network(self):
        openmeteo_live.clear_live_cache()
        with patch.dict(os.environ, {'WEBGIS_OPENMETEO_LIVE': '0'}):
            self.assertIsNone(openmeteo_live.fetch_live_weather(10.27, 106.73))

    def test_archive_daily_loads_continuous_9_stations(self):
        arch = openmeteo_live.load_archive_daily()
        self.assertIn('VAM_KENH', arch)
        self.assertIn('MY_THO', arch)
        self.assertGreaterEqual(len(arch['VAM_KENH']), 2500)


class StationCellResolutionTests(unittest.TestCase):
    def test_mytho_alias_and_hoadinh_nearest_cell(self):
        code, own, _ = station_page.resolve_meteo_cell('MYTHO')
        self.assertEqual(code, 'MY_THO')
        self.assertTrue(own)

        code_vk, own_vk, _ = station_page.resolve_meteo_cell('VAM_KENH')
        self.assertEqual(code_vk, 'VAM_KENH')
        self.assertTrue(own_vk)

        code_hd, own_hd, dist_hd = station_page.resolve_meteo_cell('HOADINH')
        self.assertIn(code_hd, station_page.METEO_CODES)
        self.assertFalse(own_hd)
        self.assertIsNotNone(dist_hd)
        self.assertLess(dist_hd, 25.0)


class StationAndTienApiTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.addCleanup(app.dependency_overrides.clear)

    def test_page_separates_direct_daily_v2_inputs_and_meteo_reference(self):
        res = self.client.get(f'{BASE_STATIONS}/VAM_KENH/page')
        self.assertEqual(res.status_code, 200, res.text)
        data = res.json()
        v2 = data['model_inputs']['direct_daily_v2']
        self.assertEqual(v2['version'], 'DIRECT_DAILY_V2')
        self.assertEqual(v2['family'], 'RF')
        self.assertTrue(any('tide_max' in i['key'] for i in v2['inputs']))
        self.assertTrue(any('meteo_et0_7d' in i['key'] for i in v2['inputs']))
        self.assertTrue(any(m['id'] == 'meteo_rh' for m in v2['meteo_reference_only']))
        rows = {r['id']: r for r in data['model_inputs']['rows']}
        self.assertTrue(rows['salinity']['direct_daily_v2_input'])
        self.assertTrue(rows['tide_max']['direct_daily_v2_input'])
        self.assertTrue(rows['meteo_onshore_wind']['direct_daily_v2_input'])
        self.assertEqual(rows['meteo_onshore_wind']['scientific_group'], 'DIRECT_DAILY_V2_INPUT')
        self.assertTrue(rows['meteo_precip']['direct_daily_v2_input'])
        self.assertTrue(rows['meteo_et0']['direct_daily_v2_input'])
        self.assertFalse(rows['meteo_rh']['direct_daily_v2_input'])
        self.assertEqual(rows['meteo_rh']['scientific_group'], 'METEO_REFERENCE')
        self.assertFalse(rows['meteo_wind_dir']['direct_daily_v2_input'])
        self.assertEqual(rows['meteo_wind_dir']['scientific_group'], 'METEO_REFERENCE')

    def test_latest_contains_near_realtime_summary_rf_and_meteo_fallback(self):
        with patch.dict(os.environ, {'WEBGIS_OPENMETEO_LIVE': '0'}):
            res = self.client.get(f'{BASE_STATIONS}/VAM_KENH/latest')
        self.assertEqual(res.status_code, 200, res.text)
        data = res.json()
        nrt = data['near_realtime_summary']
        self.assertIn('honesty_note', nrt)
        self.assertIsNotNone(nrt['latest_observed_salinity_date'])
        self.assertIsNotNone(nrt['rf_today_g_l'])
        groups = {g['key']: {i['variable']: i for i in g['items']} for g in data['groups']}
        self.assertEqual(groups['SALINITY']['rf_today']['status'], 'AVAILABLE')
        self.assertEqual(groups['HYDRO_TIDE']['tide_max']['status'], 'AVAILABLE')
        self.assertIn('meteo_temp', groups['METEO'])
        self.assertIn('meteo_rh', groups['METEO'])
        self.assertIn('meteo_et0', groups['METEO'])
        self.assertIn('meteo_onshore_wind', groups['METEO'])

    def test_continuous_dataset_day_week_month_and_utf8_bom_csv(self):
        # 365 continuous days
        r_day = self.client.get(
            f'{BASE_STATIONS}/VAM_KENH/continuous-dataset',
            params={'date_from': '2025-12-07', 'date_to': '2026-12-06', 'resolution': 'day'},
        )
        self.assertEqual(r_day.status_code, 200, r_day.text)
        day_body = r_day.json()
        self.assertEqual(day_body['summary']['buckets'], 365)
        self.assertEqual(day_body['summary']['meteo_days'], 365)
        self.assertEqual(day_body['summary']['tide_buckets'], 365)
        # Ensure missing observed salinity days stay None (NULL), never fabricated as 0
        no_obs = [r for r in day_body['rows'] if r['salinity_obs_days'] == 0]
        self.assertTrue(len(no_obs) > 0)
        self.assertTrue(all(r['salinity_obs_avg_g_l'] is None and r['salinity_obs_max_g_l'] is None for r in no_obs))

        # Month aggregation returns both Avg and Max
        r_month = self.client.get(
            f'{BASE_STATIONS}/VAM_KENH/continuous-dataset',
            params={'date_from': '2025-12-01', 'date_to': '2026-05-31', 'resolution': 'month'},
        )
        self.assertEqual(r_month.status_code, 200, r_month.text)
        m_rows = r_month.json()['rows']
        self.assertEqual(len(m_rows), 6)
        self.assertTrue(all(r['salinity_obs_max_g_l'] >= r['salinity_obs_avg_g_l'] for r in m_rows if r['salinity_obs_avg_g_l'] is not None))

        # Guest cannot download bulk CSV; staff can
        r_guest_csv = self.client.get(
            f'{BASE_STATIONS}/VAM_KENH/continuous-dataset.csv',
            params={'date_from': '2026-01-01', 'date_to': '2026-03-31', 'resolution': 'week'},
        )
        self.assertEqual(r_guest_csv.status_code, 401)
        app.dependency_overrides[read_optional_user] = lambda: STAFF
        r_csv = self.client.get(
            f'{BASE_STATIONS}/VAM_KENH/continuous-dataset.csv',
            params={'date_from': '2026-01-01', 'date_to': '2026-03-31', 'resolution': 'week'},
        )
        self.assertEqual(r_csv.status_code, 200)
        self.assertTrue(r_csv.content.startswith(b'\xef\xbb\xbf'))
        header = r_csv.content.decode('utf-8-sig').splitlines()[0]
        self.assertIn('salinity_obs_avg_g_l', header)
        self.assertIn('salinity_rf_avg_g_l', header)
        self.assertIn('et0_total_mm', header)

    def test_tien_monthly_trends_and_longitudinal_profile(self):
        self.assertEqual(self.client.get(f'{BASE_TIEN}/monthly-trends', params={'year': 'all'}).status_code, 401)
        self.assertEqual(self.client.get(f'{BASE_TIEN}/longitudinal-profile', params={'year': '2025', 'month': 3, 'metric': 'max'}).status_code, 401)
        app.dependency_overrides[read_optional_user] = lambda: STAFF
        r_tr = self.client.get(f'{BASE_TIEN}/monthly-trends', params={'year': 'all'})
        self.assertEqual(r_tr.status_code, 200, r_tr.text)
        tr = r_tr.json()
        self.assertEqual(tr['thresholds_g_l'], [1.0, 4.0])
        self.assertGreaterEqual(len(tr['stations']), 10)
        self.assertEqual(len(tr['stations'][0]['months']), 12)

        r_lp = self.client.get(f'{BASE_TIEN}/longitudinal-profile', params={'year': '2025', 'month': 3, 'metric': 'max'})
        self.assertEqual(r_lp.status_code, 200, r_lp.text)
        lp = r_lp.json()
        kms = [s['chainage_km'] for s in lp['stations']]
        self.assertEqual(kms, sorted(kms))
        self.assertIsNotNone(lp['intrusion_km']['threshold_4gl_km'])
        self.assertIsNotNone(lp['intrusion_km']['threshold_1gl_km'])
        self.assertGreater(lp['intrusion_km']['threshold_1gl_km'], lp['intrusion_km']['threshold_4gl_km'])
        self.assertEqual(self.client.get(f'{BASE_TIEN}/monthly-trends', params={'year': '2024', 'statistic': 'bulletin_max'}).status_code, 200)
        self.assertEqual(self.client.get(f'{BASE_TIEN}/monthly-trends', params={'statistic': 'nope'}).status_code, 422)


    def test_live_ec_2026_27_merges_into_continuous_latest_and_tien_analysis(self):
        from backend.services import tien_river_analysis

        res = station_page.continuous_dataset(
            'VAM_KENH', internal=False, date_from='2026-10-30', date_to='2026-12-08',
            resolution='day', statistic='at_07h',
        )
        both_count = sum(1 for r in res['rows'] if r['salinity_source_flag'] == 'OBSERVED_AND_RF')
        self.assertGreaterEqual(both_count, 10)
        nov1 = next((r for r in res['rows'] if r['bucket_date'] == '2026-11-01'), None)
        self.assertIsNotNone(nov1)
        self.assertIsNotNone(nov1['salinity_obs_avg_g_l'])
        self.assertAlmostEqual(nov1['salinity_obs_avg_g_l'], 8.5, places=1)
        self.assertEqual(nov1['salinity_source_flag'], 'OBSERVED_AND_RF')

        latest = station_page.latest('VAM_KENH', internal=False)
        self.assertGreaterEqual(latest['near_realtime_summary']['latest_observed_salinity_date'], '2026-12-01')
        obs_item = next(i for i in latest['groups'][0]['items'] if i['variable'] == 'salinity')
        self.assertEqual(obs_item['source'], 'tiengiang_live_2026_27')

        trends = tien_river_analysis.monthly_trends(internal=False, year='2026', statistic='at_07h')
        vk = next(s for s in trends['stations'] if s['station_id'] == 'VAM_KENH')
        t11 = next(m for m in vk['months'] if m['month'] == 11)
        t12 = next(m for m in vk['months'] if m['month'] == 12)
        self.assertGreater(t11['obs_days'], 0)
        self.assertGreater(t12['obs_days'], 0)

    def test_future_rf_d1_through_d7_included_in_continuous_dataset(self):
        from datetime import date, timedelta
        from backend.services import map_drawer, trained_daily

        bundle = trained_daily.bundle()
        self.assertIsNotNone(bundle)
        active_origin = map_drawer.forecast7('HOADINH', False, ('h07',))['origin']
        self.assertIsNotNone(active_origin)
        self.assertGreaterEqual(active_origin, bundle['future']['issue_date'])
        origin_date = date.fromisoformat(active_origin)
        expected_dates = [(origin_date + timedelta(days=h)).isoformat() for h in range(1, 8)]

        res = station_page.continuous_dataset(
            'HOADINH', internal=False, date_from=active_origin, date_to=expected_dates[-1],
            resolution='day', statistic='at_07h',
        )
        rf_rows = [
            r for r in res['rows']
            if r['salinity_rf_avg_g_l'] is not None and r['bucket_date'] > active_origin
        ]
        self.assertEqual([r['bucket_date'] for r in rf_rows], expected_dates)
        self.assertEqual(rf_rows[0]['rf_model_flag'], 'DIRECT_DAILY_V2_RF_D+1')
        self.assertEqual(rf_rows[-1]['rf_model_flag'], 'DIRECT_DAILY_V2_RF_D+7')

    def test_multivariate_default_target_month_has_complete_inputs(self):
        from backend.services import multivariate

        cat = multivariate.catalog()
        target = cat['default_target_month']
        res = multivariate.inputs('MyTho', target)
        self.assertTrue(res['complete'])
        self.assertEqual(res['target_month'], target)

    def test_station_series_merges_live_forecast_weather_for_tomorrow(self):
        tomorrow = (datetime.now(ZoneInfo('Asia/Ho_Chi_Minh')).date() + timedelta(days=1)).isoformat()
        fake_entries = [
            {
                'daily': {
                    'time': [tomorrow],
                    'temperature_2m_mean': [28.1],
                    'temperature_2m_max': [31.5],
                    'relative_humidity_2m_mean': [82.0],
                    'precipitation_sum': [1.2],
                    'pressure_msl_mean': [1010.5],
                    'wind_speed_10m_mean': [4.5],
                    'wind_speed_10m_max': [6.4],
                    'wind_direction_10m_dominant': [115.0],
                    'et0_fao_evapotranspiration': [4.1],
                }
            }
            for _ in openmeteo_live.ALL_METEO_STATIONS
        ]

        class _FakeResp(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *args):
                self.close()

        openmeteo_live.clear_live_cache()
        try:
            with patch.dict(os.environ, {'WEBGIS_RESEARCH_MODE': 'snapshot', 'WEBGIS_OPENMETEO_LIVE': '1'}), \
                 patch('backend.services.openmeteo_live.urllib.request.urlopen',
                       return_value=_FakeResp(json.dumps(fake_entries).encode('utf-8'))):
                out = station_page.series(
                    'VAM_KENH', True,
                    'meteo_temp,meteo_rh,meteo_precip,meteo_wind_speed,meteo_wind_dir,meteo_onshore_wind,meteo_et0',
                    tomorrow, tomorrow, 'day', 'at_07h',
                )
        finally:
            openmeteo_live.clear_live_cache()

        by_id = {v['id']: v['points'][0] for v in out['variables']}
        for var_id in ('meteo_temp', 'meteo_rh', 'meteo_precip', 'meteo_wind_speed', 'meteo_wind_dir', 'meteo_onshore_wind', 'meteo_et0'):
            self.assertEqual(by_id[var_id]['status'], 'OK', var_id)
            self.assertIsNotNone(by_id[var_id]['value'], var_id)
        self.assertAlmostEqual(by_id['meteo_temp']['value'], 28.1, places=1)
        self.assertAlmostEqual(by_id['meteo_onshore_wind']['value'], 4.5, places=1)


if __name__ == '__main__':
    unittest.main()
