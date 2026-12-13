"""Unit tests for the read-only meteo_etl API router and paired bias math."""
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
from backend.repositories import meteo_etl as repo
from backend.services import map_factors, openmeteo_live


class PairedMetricsMathTests(unittest.TestCase):
    def test_empty_pairs_returns_zero_counts_and_none_metrics(self):
        metrics = repo.compute_paired_metrics([])
        self.assertEqual(len(metrics), len(repo.AUDITED_VARIABLES))
        for item in metrics:
            self.assertEqual(item['n'], 0)
            self.assertIsNone(item['bias'])
            self.assertIsNone(item['mae'])
            self.assertIsNone(item['rmse'])

    def test_compute_paired_metrics_calculates_exact_bias_mae_rmse(self):
        pairs = [
            {
                'era5_wind_speed_max_ms': 4.0,
                'cmp_wind_speed_max_ms': 6.0,
                'era5_msl_pressure_mean_hpa': 1010.0,
                'cmp_msl_pressure_mean_hpa': 1010.5,
            },
            {
                'era5_wind_speed_max_ms': 5.0,
                'cmp_wind_speed_max_ms': 5.0,
                'era5_msl_pressure_mean_hpa': None,
                'cmp_msl_pressure_mean_hpa': 1011.0,
            },
        ]
        metrics = {m['variable']: m for m in repo.compute_paired_metrics(pairs)}
        wind = metrics['wind_speed_max_ms']
        self.assertEqual(wind['n'], 2)
        self.assertAlmostEqual(wind['mean_era5'], 4.5, places=4)
        self.assertAlmostEqual(wind['mean_compare'], 5.5, places=4)
        self.assertAlmostEqual(wind['bias'], 1.0, places=4)
        self.assertAlmostEqual(wind['mae'], 1.0, places=4)
        self.assertAlmostEqual(wind['rmse'], round((2.0 ** 0.5), 4), places=4)

        msl = metrics['msl_pressure_mean_hpa']
        self.assertEqual(msl['n'], 1)
        self.assertAlmostEqual(msl['bias'], 0.5, places=4)


class MeteoEtlApiTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)

    def _act_as(self, role: Role):
        app.dependency_overrides[read_optional_user] = lambda: AuthenticatedUser(
            '00000000-0000-0000-0000-000000000001', 'staff_test', 'Staff Test', role
        )
        self.addCleanup(app.dependency_overrides.pop, read_optional_user, None)

    def test_anonymous_requests_are_rejected_with_401(self):
        for path in (
            '/api/v1/meteo/freshness',
            '/api/v1/meteo/stations/CUA_TIEU_OFFSHORE/daily',
            '/api/v1/meteo/bias-audit',
        ):
            res = self.client.get(path)
            self.assertEqual(res.status_code, 401, path)

    def test_snapshot_mode_returns_503_without_hitting_database(self):
        self._act_as(Role.FIELD_STAFF)
        with patch.dict(os.environ, {'WEBGIS_RESEARCH_MODE': 'snapshot'}), \
             patch.object(repo, 'freshness_summary', side_effect=AssertionError('must not query in snapshot mode')):
            res = self.client.get('/api/v1/meteo/freshness')
            self.assertEqual(res.status_code, 503)

    def test_staff_can_read_freshness_station_daily_and_bias_audit(self):
        self._act_as(Role.INSPECTOR)
        sample_freshness = {'schema': 'meteo_etl', 'station_count': 1, 'stations': [], 'counts': {}, 'observed_sources': [], 'recent_runs': []}
        sample_daily = {'station': {'station_code': 'CUA_TIEU_OFFSHORE'}, 'days': 14, 'observed': [], 'forecast_issue_date': None, 'forecast': [], 'latest_features': None}
        sample_audit = {'station_code': 'CUA_TIEU_OFFSHORE', 'windows': {}, 'past_days_vs_era5': {'paired_rows': 0, 'metrics': []}, 'forecast_snapshot_vs_era5': {'paired_rows': 0, 'metrics': []}}

        with patch.dict(os.environ, {'WEBGIS_RESEARCH_MODE': 'postgres'}), \
             patch.object(repo, 'freshness_summary', return_value=sample_freshness), \
             patch.object(repo, 'station_daily', return_value=sample_daily), \
             patch.object(repo, 'bias_audit', return_value=sample_audit):
            r1 = self.client.get('/api/v1/meteo/freshness')
            self.assertEqual(r1.status_code, 200)
            self.assertIn('no-store', r1.headers.get('cache-control', ''))
            self.assertEqual(r1.json()['schema'], 'meteo_etl')

            r2 = self.client.get('/api/v1/meteo/stations/CUA_TIEU_OFFSHORE/daily?days=14')
            self.assertEqual(r2.status_code, 200)
            self.assertEqual(r2.json()['days'], 14)

            r3 = self.client.get('/api/v1/meteo/bias-audit?station_code=CUA_TIEU_OFFSHORE')
            self.assertEqual(r3.status_code, 200)
            self.assertEqual(r3.json()['past_days_vs_era5']['paired_rows'], 0)

    def test_missing_station_returns_404_and_invalid_params_return_422(self):
        self._act_as(Role.FIELD_STAFF)
        with patch.dict(os.environ, {'WEBGIS_RESEARCH_MODE': 'postgres'}), \
             patch.object(repo, 'station_daily', side_effect=repo.MeteoStationNotFoundError('missing')):
            res = self.client.get('/api/v1/meteo/stations/UNKNOWN_STATION/daily')
            self.assertEqual(res.status_code, 404)

        bad_code = self.client.get('/api/v1/meteo/stations/bad-code!/daily')
        self.assertEqual(bad_code.status_code, 422)

        bad_days = self.client.get('/api/v1/meteo/stations/MY_THO/daily?days=999')
        self.assertEqual(bad_days.status_code, 422)


class MapFactorsMeteoIntegrationTests(unittest.TestCase):
    def test_snapshot_mode_skips_meteo_etl_and_keeps_historical_era5(self):
        with patch.dict(os.environ, {'WEBGIS_RESEARCH_MODE': 'snapshot'}), \
             patch.object(repo, 'daily_window_for_map', side_effect=AssertionError('must not query in snapshot mode')):
            hist = map_factors.feature_day('wind', '2026-01-15', True)
            self.assertEqual(hist['status'], 'AVAILABLE')
            self.assertNotIn('meteo_source', hist)
            future = map_factors.feature_day('wind', '2026-12-08', True)
            self.assertEqual(future['status'], 'NO_DATA')

    def test_postgres_mode_overlays_forecast_without_touching_era5_or_ham_luong(self):
        cua_tieu_rows = {}
        my_tho_rows = {}
        tan_chau_rows = {}
        for day_num in range(1, 10):
            iso = f'2026-12-0{day_num}'
            cua_tieu_rows[iso] = {
                'station_code': 'CUA_TIEU_OFFSHORE',
                'day': iso,
                'source_code': 'OPENMETEO_FORECAST_SNAPSHOT',
                'issue_date': '2026-12-04',
                'msl_pressure_mean_hpa': 1010.0 + day_num * 0.1,
                'wind_u_mean_ms': -3.0,
                'wind_v_mean_ms': -1.0,
            }
            my_tho_rows[iso] = {
                'station_code': 'MY_THO',
                'day': iso,
                'source_code': 'OPENMETEO_FORECAST_SNAPSHOT',
                'issue_date': '2026-12-04',
                'precip_sum_mm': 2.0,
                'temp_mean_c': 27.5,
            }
            tan_chau_rows[iso] = {
                'station_code': 'TAN_CHAU',
                'day': iso,
                'source_code': 'OPENMETEO_FORECAST_SNAPSHOT',
                'issue_date': '2026-12-04',
                'temp_mean_c': 28.1,
            }

        fake_window = {
            'CUA_TIEU_OFFSHORE': cua_tieu_rows,
            'MY_THO': my_tho_rows,
            'TAN_CHAU': tan_chau_rows,
        }
        expected_hist = map_factors.feature_day('wind', '2026-01-15', True)
        with patch.dict(os.environ, {'WEBGIS_RESEARCH_MODE': 'postgres'}), \
             patch.object(repo, 'daily_window_for_map', return_value=fake_window):
            hist = map_factors.feature_day('wind', '2026-01-15', True)
            self.assertEqual(hist['items'], expected_hist['items'])
            self.assertNotIn('meteo_source', hist)

            wind = map_factors.feature_day('wind', '2026-12-08', False)
            self.assertEqual(wind['status'], 'AVAILABLE')
            self.assertIn('không phải ERA5', wind['title'])
            self.assertNotIn('ERA5 (tái phân tích', wind['title'])
            self.assertEqual(wind['meteo_source']['source_code'], 'OPENMETEO_FORECAST_SNAPSHOT')
            self.assertEqual(wind['meteo_source']['issue_date'], '2026-12-04')
            ct_on = next(i for i in wind['items'] if i['key'] == 'onshore1' and 'cửa Tiểu' in i['point'])
            hl_on = next(i for i in wind['items'] if i['key'] == 'onshore1' and 'Hàm Luông' in i['point'])
            self.assertIsNotNone(ct_on['value'])
            self.assertIsNone(hl_on['value'])
            self.assertTrue(any(i['key'] == 'speed' and i['value'] is not None for i in wind['items']))
            self.assertTrue(any(i['key'] == 'from' and i['value'] is not None for i in wind['items']))

            pressure = map_factors.feature_day('pressure', '2026-12-08', False)
            self.assertEqual(pressure['status'], 'AVAILABLE')
            self.assertIn('không phải ERA5', pressure['title'])
            msl3_ct = next(i for i in pressure['items'] if i['key'] == 'msl3' and 'cửa Tiểu' in i['point'])
            msl3_hl = next(i for i in pressure['items'] if i['key'] == 'msl3' and 'Hàm Luông' in i['point'])
            self.assertAlmostEqual(msl3_ct['value'], 1010.7, places=4)
            self.assertIsNone(msl3_hl['value'])

            rain = map_factors.feature_day('rain', '2026-12-08', False)
            self.assertEqual(rain['status'], 'AVAILABLE')
            self.assertEqual(next(i for i in rain['items'] if i['key'] == 'rain1')['value'], 2.0)
            self.assertEqual(next(i for i in rain['items'] if i['key'] == 'rain7')['value'], 14.0)

            temp = map_factors.feature_day('temperature', '2026-12-08', False)
            self.assertEqual(temp['status'], 'AVAILABLE')
            self.assertEqual(next(i for i in temp['items'] if i['key'] == 'temp_mytho')['value'], 27.5)
            self.assertEqual(next(i for i in temp['items'] if i['key'] == 'temp_tanchau')['value'], 28.1)

    def test_postgres_mode_falls_back_cleanly_when_meteo_etl_unavailable(self):
        with patch.dict(os.environ, {'WEBGIS_RESEARCH_MODE': 'postgres'}), \
             patch.object(repo, 'daily_window_for_map', side_effect=repo.MeteoEtlUnavailableError('down')):
            wind = map_factors.feature_day('wind', '2026-12-08', True)
            self.assertEqual(wind['status'], 'NO_DATA')

    def test_meteo_day_overlay_postgres_and_snapshot_fallback(self):
        client = TestClient(app)
        sample_rows = [
            {
                'station_code': 'CUA_TIEU_OFFSHORE',
                'station_name': 'Biên biển Cửa Tiểu',
                'lat': 10.2635,
                'lon': 106.7504,
                'axis_role': 'OFFSHORE',
                'coordinate_quality': 'REFERENCE_GRID',
                'source_code': 'OPENMETEO_FORECAST_SNAPSHOT',
                'issue_date': '2026-12-04',
                'msl_pressure_mean_hpa': 1010.2,
                'wind_speed_max_ms': 6.0,
                'wind_u_mean_ms': -3.0,
                'wind_v_mean_ms': -1.0,
            },
            {
                'station_code': 'MY_THO',
                'station_name': 'Mỹ Tho (MRC)',
                'lat': 10.3591,
                'lon': 106.353,
                'axis_role': 'MIDSTREAM',
                'coordinate_quality': 'VERIFIED',
                'source_code': 'OPENMETEO_FORECAST_SNAPSHOT',
                'issue_date': '2026-12-04',
                'precip_sum_mm': 3.3,
                'temp_mean_c': 26.9,
            },
        ]
        with patch.dict(os.environ, {'WEBGIS_RESEARCH_MODE': 'postgres'}), \
             patch.object(repo, 'map_day_stations', return_value=sample_rows):
            resp = client.get('/api/v1/workspace/station-research/map/meteo-day?date=2026-12-06')
            self.assertEqual(resp.status_code, 200)
            body = resp.json()
            self.assertEqual(body['status'], 'AVAILABLE')
            self.assertEqual(body['summary']['rain_mm'], 3.3)
            self.assertEqual(body['summary']['temp_c'], 26.9)
            self.assertIsNotNone(body['summary']['wind_onshore_ms'])
            self.assertEqual(body['summary']['wind_u_ms'], -3.0)
            self.assertEqual(body['summary']['wind_v_ms'], -1.0)
            self.assertIn('2026-12-04', body['summary']['source_label'])

        with patch.dict(os.environ, {'WEBGIS_RESEARCH_MODE': 'snapshot'}):
            hist = client.get('/api/v1/workspace/station-research/map/meteo-day?date=2026-01-15')
            self.assertEqual(hist.status_code, 200)
            self.assertEqual(hist.json()['status'], 'AVAILABLE')
            empty = client.get('/api/v1/workspace/station-research/map/meteo-day?date=2026-12-08')
            self.assertEqual(empty.status_code, 200)
            self.assertEqual(empty.json()['status'], 'NO_DATA')

    def test_meteo_day_overlay_live_forecast_and_archive_csv_fallbacks(self):
        tomorrow = (datetime.now(ZoneInfo('Asia/Ho_Chi_Minh')).date() + timedelta(days=1)).isoformat()
        fake_entries = [
            {
                'daily': {
                    'time': [tomorrow],
                    'temperature_2m_mean': [27.5],
                    'temperature_2m_max': [31.2],
                    'precipitation_sum': [0.4],
                    'pressure_msl_mean': [1011.0],
                    'wind_speed_10m_mean': [4.2],
                    'wind_speed_10m_max': [6.1],
                    'wind_direction_10m_dominant': [95.0],
                }
            }
            for _ in openmeteo_live.MAP_METEO_STATIONS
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
                live = map_factors.meteo_day_overlay(tomorrow)
                self.assertEqual(live['status'], 'AVAILABLE')
                self.assertEqual(len(live['stations']), 4)
                self.assertEqual(live['summary']['source_label'], 'Open-Meteo Forecast (trực tiếp)')
                self.assertIsNotNone(live['summary']['wind_u_ms'])
                self.assertIsNotNone(live['summary']['wind_v_ms'])
                self.assertIsNotNone(live['summary']['wind_onshore_ms'])
        finally:
            openmeteo_live.clear_live_cache()

        with patch.dict(os.environ, {'WEBGIS_RESEARCH_MODE': 'snapshot', 'WEBGIS_OPENMETEO_LIVE': '0'}):
            arch = map_factors.meteo_day_overlay('2026-12-05')
            self.assertEqual(arch['status'], 'AVAILABLE')
            self.assertEqual(len(arch['stations']), 4)
            self.assertEqual(arch['summary']['source_label'], 'Open-Meteo Archive (lịch sử)')
            self.assertIsNotNone(arch['summary']['wind_u_ms'])
            self.assertIsNotNone(arch['summary']['temp_c'])


if __name__ == '__main__':
    unittest.main()
