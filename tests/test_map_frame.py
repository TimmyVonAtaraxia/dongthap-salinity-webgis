import unittest

from fastapi.testclient import TestClient

from backend.main import app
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


if __name__ == '__main__':
    unittest.main()
