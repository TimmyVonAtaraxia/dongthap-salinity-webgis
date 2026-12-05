"""Unit tests for the read-only meteo_etl API router and paired bias math."""
import os
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.auth.current_user import AuthenticatedUser, read_optional_user
from backend.auth.roles import Role
from backend.main import app
from backend.repositories import meteo_etl as repo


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


if __name__ == '__main__':
    unittest.main()
