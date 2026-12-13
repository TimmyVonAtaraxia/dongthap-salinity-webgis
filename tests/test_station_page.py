"""Station data page: NO_DATA is never 0, week/month roll-ups, rights on JSON and CSV, model-input flags, mouth mapping.

Reads the real research snapshot (read-only). Staff is simulated with a FastAPI dependency override, not a real login.
"""
import json
import unittest
from datetime import date

from fastapi.testclient import TestClient

from backend.auth.current_user import AuthenticatedUser, read_optional_user
from backend.auth.roles import Role
from backend.main import app
from backend.services import map_factors
from backend.services import station_page as page

STAFF = AuthenticatedUser('00000000-0000-0000-0000-000000000001', 'synthetic', 'Synthetic', Role.FIELD_STAFF)
BASE = '/api/v1/workspace/station-research/stations/VAM_KENH'
RESTRICTED = 'q_kratie'


class PureHelpers(unittest.TestCase):
    def test_missing_days_stay_none_and_are_not_zero(self):
        points = page.aggregate([('2026-03-01', 0.0), ('2026-03-02', None)], 'day')
        self.assertEqual(points[0]['value'], 0.0)
        self.assertEqual(points[0]['status'], 'OK')
        self.assertIsNone(points[1]['value'])
        self.assertEqual(points[1]['status'], 'NO_DATA')

    def test_week_counts_only_days_with_values(self):
        days = [(f'2026-03-{d:02d}', None if d in (4, 5) else float(d)) for d in range(2, 9)]   # Mon 2 .. Sun 8
        week = page.aggregate(days, 'week')
        self.assertEqual(len(week), 1)
        self.assertEqual(week[0]['time'], '2026-03-02')
        self.assertEqual(week[0]['n_days'], 5)
        self.assertEqual(week[0]['max'], 8.0)
        self.assertAlmostEqual(week[0]['mean'], (2 + 3 + 6 + 7 + 8) / 5)

    def test_month_groups_and_empty_month_is_no_data(self):
        days = [('2026-02-27', 1.0), ('2026-02-28', 3.0), ('2026-03-01', None)]
        month = page.aggregate(days, 'month')
        self.assertEqual([m['time'] for m in month], ['2026-02-01', '2026-03-01'])
        self.assertEqual(month[0]['n_days'], 2)
        self.assertEqual(month[1]['status'], 'NO_DATA')
        self.assertIsNone(month[1]['mean'])

    def test_auto_resolution_follows_span_and_hourly_availability(self):
        self.assertEqual(page.resolve_resolution('auto', 2, True), 'hour')
        self.assertEqual(page.resolve_resolution('auto', 2, False), 'day')
        self.assertEqual(page.resolve_resolution('auto', 62, True), 'day')
        self.assertEqual(page.resolve_resolution('auto', 63, True), 'week')
        self.assertEqual(page.resolve_resolution('month', 1, True), 'month')

    def test_csv_filename_carries_station_range_and_resolution(self):
        self.assertEqual(page.csv_filename('VAM_KENH', '2026-03-01', '2026-03-31', 'day'), 'VAM_KENH_2026-03-01_2026-03-31_day.csv')


class Api(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.addCleanup(app.dependency_overrides.clear)

    def staff(self):
        app.dependency_overrides[read_optional_user] = lambda: STAFF

    def get(self, path, **params):
        response = self.client.get(BASE + path, params=params)
        self.assertEqual(response.status_code, 200, response.text)
        return response

    def test_vam_kenh_maps_to_cua_tieu_tide_and_wind(self):
        data = self.get('/page').json()
        self.assertEqual(data['mapping']['mouth']['key'], 'CUA_TIEU_SONG_TIEN')
        self.assertEqual(data['mapping']['mouth']['label'], 'cửa Tiểu')
        self.assertFalse(data['mapping']['mouth']['proxy'])
        self.assertEqual(data['mapping']['meteo']['cell'], 'VAM_KENH')
        ids = {v['id'] for g in data['groups'] for v in g['variables']}
        self.assertTrue({'salinity', 'ec', 'tide_max', 'onshore', 'rain'} <= ids)
        self.assertEqual([g['key'] for g in data['groups']], ['SALINITY', 'HYDRO_TIDE', 'METEO'])

    def test_model_inputs_follow_drivers_manifest(self):
        data = self.get('/page').json()
        _, configs = map_factors._drivers()
        rows = {r['id']: r for r in data['model_inputs']['rows']}
        self.assertEqual(data['model_inputs']['primary'], 'M3')
        self.assertEqual(data['model_inputs']['compare'], 'M1')
        for variable in ('tide_max', 'rain', 'onshore', 'msl'):
            self.assertFalse(rows[variable]['M1'], variable)
            self.assertTrue(rows[variable]['M3'], variable)
        self.assertTrue(rows['salinity']['M1'] and rows['salinity']['M3'])
        for key, row in rows.items():
            if row['model_key']:
                self.assertEqual(row['M1'], row['model_key'] in configs['M1'], key)
                self.assertEqual(row['M3'], row['model_key'] in configs['M3'], key)
        self.assertEqual(rows['temp_mytho']['role'], 'REFERENCE_ONLY')
        self.assertFalse(rows['temp_mytho']['M1'] or rows['temp_mytho']['M3'])

    def test_period_without_station_data_is_no_data_not_zero(self):
        body = self.get('/series', vars='salinity', date_from='2019-02-01', date_to='2019-02-05', resolution='day').json()
        points = body['variables'][0]['points']
        self.assertEqual(len(points), 5)
        self.assertTrue(all(p['value'] is None and p['status'] == 'NO_DATA' for p in points))

    def test_guest_never_receives_restricted_variable_in_json_or_csv(self):
        params = dict(vars=f'salinity,{RESTRICTED}', date_from='2026-03-01', date_to='2026-03-10', resolution='day')
        body = self.get('/series', **params).json()
        restricted = next(v for v in body['variables'] if v['id'] == RESTRICTED)
        self.assertTrue(restricted['withheld'])
        self.assertEqual(restricted['points'], [])
        # Bulk CSV download is restricted to authenticated staff; series_csv(internal=False) also strips restricted columns
        self.assertEqual(self.client.get(BASE + '/series.csv', params=params).status_code, 401)
        text = page.series_csv(body, False)
        self.assertNotIn(f',{RESTRICTED},', text)
        self.assertIn(RESTRICTED, text.splitlines()[0])       # the comment header names what was held back
        self.assertTrue(text.splitlines()[0].startswith('#'))

    def test_staff_receives_restricted_variable(self):
        self.staff()
        params = dict(vars=RESTRICTED, date_from='2026-03-01', date_to='2026-03-10', resolution='day')
        body = self.get('/series', **params).json()
        variable = body['variables'][0]
        self.assertFalse(variable['withheld'])
        self.assertTrue(any(p['value'] is not None for p in variable['points']))
        self.assertIn(f',{RESTRICTED},', self.get('/series.csv', **params).text)

    def test_csv_rows_equal_json_rows_and_use_long_format(self):
        self.staff()
        params = dict(vars='tide_max,onshore', date_from='2026-03-01', date_to='2026-03-14', resolution='week')
        body = self.get('/series', **params).json()
        response = self.get('/series.csv', **params)
        lines = [l for l in response.text.splitlines() if not l.startswith('#')]
        self.assertEqual(lines[0], 'time_local,variable,value,unit,statistic,source,kind,licence,status,n_days')
        self.assertEqual(len(lines) - 1, len(body['rows']))
        self.assertIn('attachment', response.headers['content-disposition'])

    def test_auto_resolution_is_reported(self):
        body = self.get('/series', vars='tide_max', date_from='2026-03-01', date_to='2026-03-31').json()
        self.assertEqual(body['resolution'], 'day')
        long_range = self.get('/series', vars='tide_max', date_from='2026-01-01', date_to='2026-06-30').json()
        self.assertEqual(long_range['resolution'], 'week')

    def test_both_salinity_statistics_return_values_for_the_station(self):
        params = dict(vars='salinity', date_from='2021-01-01', date_to='2026-12-31', resolution='day')
        at07 = {p['time']: p['value'] for p in self.get('/series', statistic='at_07h', **params).json()['variables'][0]['points'] if p['value'] is not None}
        peak = {p['time']: p['value'] for p in self.get('/series', statistic='daily_max', **params).json()['variables'][0]['points'] if p['value'] is not None}
        self.assertTrue(at07 and peak)

    def test_all_keyword_returns_every_group_for_one_day(self):
        body = self.get('/series', vars='all', date_from='2026-03-05', date_to='2026-03-05', resolution='day').json()
        self.assertEqual({v['group'] for v in body['variables']}, {'SALINITY', 'HYDRO_TIDE', 'METEO'})
        self.assertTrue(all(len(v['points']) == 1 for v in body['variables'] if not v['withheld']))

    def test_unknown_station_and_bad_range_are_rejected(self):
        self.assertEqual(self.client.get('/api/v1/workspace/station-research/stations/NOPE/page').status_code, 404)
        bad = self.client.get(BASE + '/series', params=dict(vars='salinity', date_from='2026-03-10', date_to='2026-03-01'))
        self.assertEqual(bad.status_code, 422)
        bad = self.client.get(BASE + '/series', params=dict(vars='made_up', date_from='2026-03-01', date_to='2026-03-02'))
        self.assertEqual(bad.status_code, 422)

    def test_latest_has_three_groups_with_time_and_source(self):
        data = self.get('/latest').json()
        self.assertEqual([g['key'] for g in data['groups']], ['SALINITY', 'HYDRO_TIDE', 'METEO'])
        for group in data['groups']:
            for item in group['items']:
                self.assertIn(item['status'], ('AVAILABLE', 'NO_DATA', 'WITHHELD'))
                if item['status'] == 'AVAILABLE':
                    self.assertTrue(item['time'] and item['source'] and item['unit'])
                else:
                    self.assertIsNone(item['value'])


if __name__ == '__main__':
    unittest.main()
