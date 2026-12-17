import os
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.domain import publication
from backend.main import app
from backend.services import calendar_forecast, trained_daily
from backend.services import station_research as research

URL = '/api/v1/workspace/station-research/map'


class DayValueRuleTests(unittest.TestCase):
    observed = {'A': (100.0, True)}
    modeled = {'A': 80.0, 'B': 60.0}

    def test_observation_wins_and_model_is_never_relabelled(self):
        values = research.day_values(self.observed, self.modeled, 'combined')
        self.assertEqual(values['A'], (100.0, True, 'OBSERVED'))
        self.assertEqual(values['B'], (60.0, False, 'MODEL'))
        self.assertEqual(set(research.day_values(self.observed, self.modeled, 'observed')), {'A'})
        self.assertEqual({v[2] for v in research.day_values(self.observed, self.modeled, 'model').values()}, {'MODEL'})


class MapFrameApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)
        dates = cls.client.get(f'{URL}/dates').json()
        cls.day = next((d for d in reversed(dates.get('items', [])) if dates['model_station_counts'][d]), None)

    def test_public_frame_has_counts_but_no_model_value(self):
        if not self.day:
            self.skipTest('stored model results not present')
        frame = self.client.get(f'{URL}/frame', params={'date': self.day}).json()
        counts = frame['counts']
        self.assertEqual(counts['total_anchors'], counts['observed_anchors'] + counts['model_anchors'])
        self.assertGreater(counts['model_stations'], 0)
        for row in frame['daily_station_observations']:
            if row['value_basis'] == 'MODEL':
                self.assertIsNone(row['ec_mS_m'])
        for row in frame['comparisons']:
            self.assertIsNone(row['model_ec_mS_m'])

    def test_bad_arguments_are_rejected(self):
        for params in ({'basis': 'all'}, {'config': 'G8'}, {'h': 2}, {'model': 'XGB'}):
            self.assertEqual(self.client.get(f'{URL}/frame', params={'date': '2026-03-01', **params}).status_code, 422, params)




class FactorRightsTests(unittest.TestCase):
    def test_public_factors_hide_restricted_upstream_values_and_mark_model_use(self):
        client = TestClient(app)
        response = client.get(f'{URL}/factors', params={'station_id': 'SONDOC', 'date': '2010-03-10', 'config': 'M1'})
        if response.status_code == 503:
            self.skipTest('driver file not built')
        rows = {r['key']: r for r in response.json()['factors']}
        self.assertEqual(rows['q1']['value'], None)
        self.assertIn(rows['q1']['status'], ('WITHHELD', 'MISSING'))
        self.assertFalse(rows['tide_max']['used'])
        self.assertTrue(rows['y0']['used'])
        used = client.get(f'{URL}/factors', params={'station_id': 'SONDOC', 'date': '2010-03-10', 'config': 'M3'}).json()
        self.assertTrue({r['key']: r for r in used['factors']}['tide_max']['used'])



class CompareRightsTests(unittest.TestCase):
    def test_visitor_gets_counts_but_no_model_or_restricted_series(self):
        client = TestClient(app)
        response = client.get(f'{URL}/compare', params={'station_id': 'VAM_KENH', 'observation_type': 'at_07h'})
        if response.status_code == 503:
            self.skipTest('stored model results not present')
        data = response.json()
        self.assertEqual(data['model_on_observed_days'], [])
        self.assertEqual(data['hindcast_on_missing_days'], [])
        self.assertGreater(data['counts']['model_on_observed_days'], 0)
        self.assertEqual(client.get(f'{URL}/compare', params={'station_id': 'NOPE'}).status_code, 404)

    def test_bad_configuration_is_rejected(self):
        client = TestClient(app)
        self.assertEqual(client.get(f'{URL}/compare', params={'station_id': 'VAM_KENH', 'config': 'G1'}).status_code, 422)

LIVE_HEADER = ('station,observation_date,observation_time_local,aggregation,ec_mS_m,source_id,source_file,'
               'source_row,retrieved_at_utc,first_seen_utc,revised\n')
VN = timezone(timedelta(hours=7))


class LiveReadingsTests(unittest.TestCase):
    """Số cào về (data/live) phải lên bản đồ, không chỉ lên thẻ trạm."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / 'live.csv'
        rows = [('VAM_KENH', '2026-12-16', 2156.25), ('LONG_HAI', '2026-12-16', 468.75), ('VAM_KENH', '2026-12-15', 2000.0)]
        path.write_text(LIVE_HEADER + ''.join(f'{s},{d},07:00,spot_07h,{v},tiengiang,f,1,,,False\n' for s, d, v in rows),
                        encoding='utf-8')
        env = patch.dict(os.environ, {'WEBGIS_EC_LIVE_FILE': str(path)})
        env.start()
        self.addCleanup(env.stop)
        today = patch.object(calendar_forecast, 'today', return_value=date(2026, 12, 16))
        today.start()
        self.addCleanup(today.stop)

    def row(self, frame, station):
        return next(r for r in frame['daily_station_observations'] if r['station'] == station)

    def test_live_reading_is_on_the_observed_map_and_public(self):
        row = self.row(research.map_frame('2026-12-16', 'at_07h', basis='observed'), 'VAM_KENH')
        self.assertEqual(row['ec_mS_m'], 2156.25)
        self.assertEqual(row['value_basis'], 'OBSERVED')
        self.assertEqual(row['source_labels'], ['Bản tin mặn Tiền Giang'])
        self.assertEqual(row['observation_time_local'], '07:00')

    def test_day_with_a_reading_shows_it_and_other_stations_keep_the_forecast(self):
        note = dict(actual_lead_days=7, nature='trained direct', reference_dates=['2026-12-09'], training=None)
        modeled = {'VAM_KENH': 99.0, 'RACH_BANG': 50.0}
        with patch.object(trained_daily, 'values', return_value=(modeled, note)):
            frame = research.map_frame('2026-12-16', 'at_07h', basis='delivery')
        measured = self.row(frame, 'VAM_KENH')
        self.assertEqual((measured['ec_mS_m'], measured['value_basis']), (2156.25, 'OBSERVED'))
        self.assertEqual(measured['source_labels'], ['Bản tin mặn Tiền Giang'])
        self.assertEqual(self.row(frame, 'RACH_BANG')['value_basis'], 'MODEL')
        names = [r['station'] for r in frame['daily_station_observations']]
        self.assertEqual(len(names), len(set(names)), 'một trạm không được có hai giá trị')

    def test_observed_dates_include_live_days(self):
        self.assertIn('2026-12-16', research.map_dates('at_07h', basis='observed')['items'])

    def test_research_values_stay_on_the_frozen_snapshot(self):
        self.assertNotIn('2026-12-16', research._daily_values(research.base_snapshot(), 'at_07h'))

    def test_freshness_reports_latest_reading_and_turns_stale_after_36_hours(self):
        fresh = research.data_freshness(datetime(2026, 12, 16, 20, 0, tzinfo=VN))
        self.assertEqual((fresh['date'], fresh['time'], fresh['stations'], fresh['stale']), ('2026-12-16', '07:00', 2, False))
        self.assertTrue(research.data_freshness(datetime(2026, 12, 17, 19, 1, tzinfo=VN))['stale'])
        body = TestClient(app).get('/api/v1/workspace/data-freshness').json()
        self.assertEqual(body['date'], '2026-12-16')
        self.assertEqual(body['source'], 'Bản tin mặn Tiền Giang')

    def test_visitor_never_receives_a_restricted_reading_in_any_basis(self):
        note = dict(actual_lead_days=7, nature='trained direct', reference_dates=[], training=None)
        with patch.object(publication, 'PUBLIC_READING_DATASETS', frozenset()):
            for basis in ('observed', 'combined', 'delivery'):
                with patch.object(trained_daily, 'values', return_value=({}, note)):
                    frame = research.map_frame('2026-12-16', 'at_07h', basis=basis)
                self.assertIsNone(self.row(frame, 'VAM_KENH')['ec_mS_m'], basis)
                self.assertTrue(frame['values_withheld'], basis)

    def test_delivery_dates_default_to_today_vn(self):
        result = research.map_dates('at_07h', basis='delivery')
        self.assertEqual(result['default_date'], '2026-12-16')
        self.assertIn('2026-12-16', result['items'])


if __name__ == '__main__':
    unittest.main()
