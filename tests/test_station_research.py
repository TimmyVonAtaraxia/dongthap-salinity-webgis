"""Research station catalogue, Expanded layer, rights gating and the two small fixes (04/12).

Synthetic snapshot only; authenticated staff is simulated with a FastAPI dependency override (a mock, not a real login).
"""
import gzip
import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.auth.current_user import AuthenticatedUser, read_optional_user
from backend.auth.roles import Role
from backend.domain import daily_anchors
from backend.main import app
from backend.services import station_research as research

STAFF = AuthenticatedUser('00000000-0000-0000-0000-000000000001', 'synthetic', 'Synthetic', Role.FIELD_STAFF)
BASE = '/api/v1/workspace/station-research'


def synthetic_snapshot(folder):
    def station(sid, lon, chainage, public=False):
        return dict(station_id=sid, name=sid, branch='Sông Tiền', river_system='S', chainage_km=chainage, rows=2, days=1, public_rows=2 if public else 0,
                    location=dict(lat=10.0, lon=lon, coordinate_quality='PENDING', basis='synthetic', province='INSIDE', location_kind='', link_status='NONE', original_review_state='NOT_PROPOSED'),
                    candidates=[], series=[], expanded=dict(eligible=True, reasons=[], in_benchmark=sid in ('A', 'B'), braid_parallel=False),
                    capabilities=dict(A=True, B=True, C=True, D=True, E=True, F=False, G=False), forecast=[])
    stations = [station('A', 106.0, 10.0), station('B', 106.1, 20.0), station('C', 106.2, 40.0)]
    pair = lambda a, b, km, x0, x1: dict(a=a, b=b, km=km, network_km=km, geometry=[[x0, 10.0], [x1, 10.0]])
    systems = dict(S=dict(label='Synthetic river', anchors=['A', 'B', 'C'], pairs=[pair('A', 'B', 10.0, 106.0, 106.1), pair('B', 'C', 20.0, 106.1, 106.2), pair('A', 'C', 30.0, 106.0, 106.2)]))
    files = {'catalog.json': dict(version='SYNTH', stations=stations, citations={}, excluded_datasets={}), 'systems.json': systems,
             'surveys.json': [], 'points.json': [], 'benchmark.json': dict(metrics=[])}
    for name, payload in files.items():
        (folder / name).write_text(json.dumps(payload), encoding='utf-8')
    head = ('unit,day,observation_date,observation_time_local,period_start,period_end,observation_class,statistic,parameter_family,parameter,value_native,'
            'unit_native,value_ec_mS_m_in_ec_unified,depth_m,source_dataset,source_station_id,quality_flag,rights_status,rights_class,source_chainage_km,branch\n')
    row = lambda unit, stat, ec, rights='INTERNAL', day='2025-03-01': f'{unit},{day},{day},07:00,,,B,{stat},SALINITY_REPORTED,salinity,{ec * 0.0064},g/L,{ec},,synthetic,{unit},OK,synthetic,{rights},,Sông Tiền\n'
    with gzip.open(folder / 'observations.csv.gz', 'wt', encoding='utf-8', newline='') as stream:
        stream.write(head + row('A', 'fixed_time_07h', 100) + row('B', 'fixed_time_07h', 300) + row('C', 'fixed_time_07h', 700)
                     + row('A', 'tidal_peak_am', 100) + row('B', 'tidal_peak_am', 200) + row('B', 'tidal_peak_pm', 400) + row('C', 'instantaneous_2hourly', 50, 'PUBLIC'))
    series = []
    for sid, rights, times in (('open', 'PUBLIC', ['2000-02-01T01:00', '2000-02-01T03:00', '2000-02-05T01:00']), ('closed', 'INTERNAL', ['2000-02-01T00:00', '2000-02-01T01:00', '2000-02-02T00:00'])):
        with gzip.open(folder / f'series_{sid}.csv.gz', 'wt', encoding='utf-8', newline='') as stream:
            stream.write(chr(10).join(['time,value', *[f'{t},{i + 1}' for i, t in enumerate(times)]]))
        series.append(dict(id=sid, label=sid, unit='g/L', resolution='hourly', kind='MEASURED', source='synthetic', licence='synthetic', rights_class=rights,
                           point='P1', note='', file=f'series_{sid}.csv.gz', rows=3, first=times[0][:10], last=times[-1][:10]))
    (folder / 'series.json').write_text(json.dumps(series), encoding='utf-8')
    names = [*files, 'observations.csv.gz', 'series.json', *[s['file'] for s in series]]
    (folder / 'manifest.json').write_text(json.dumps(dict(version='SYNTH', files={n: hashlib.sha256((folder / n).read_bytes()).hexdigest() for n in names})), encoding='utf-8')


class Snapshot(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        synthetic_snapshot(self.folder)
        env = patch.dict(os.environ, WEBGIS_STATION_RESEARCH_DIR=str(self.folder))
        env.start()
        self.addCleanup(env.stop)
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.addCleanup(app.dependency_overrides.clear)

    def staff(self):
        app.dependency_overrides[read_optional_user] = lambda: STAFF

    def get(self, path, **params):
        response = self.client.get(BASE + path, params=params)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()


class ExpandedTests(Snapshot):
    def frame(self, **params):
        return self.get('/expanded/frame', **dict(dict(date='2025-03-01', observation_type='at_07h'), **params))

    def values(self, frame):
        return [f['properties']['ec_mS_m'] for f in frame['strict_segments']]

    def test_staff_gets_linear_values_between_adjacent_anchors_only(self):
        self.staff()
        frame = self.frame()
        self.assertEqual(frame['n_anchors'], 3)
        self.assertFalse(frame['values_withheld'])
        values = self.values(frame)
        self.assertTrue(values and min(values) >= 100 and max(values) <= 700)
        self.assertEqual({(f['properties']['left_anchor']['station'], f['properties']['right_anchor']['station']) for f in frame['strict_segments']}, {('A', 'B'), ('B', 'C')})
        self.assertEqual(frame['supported_length_km'], 30.0)

    def test_anonymous_gets_positions_and_counts_but_no_restricted_value(self):
        frame = self.frame()
        self.assertTrue(frame['values_withheld'])
        self.assertEqual(frame['n_anchors'], 3)
        self.assertEqual(set(self.values(frame)), {None})
        self.assertNotIn('300', json.dumps([frame['daily_station_observations'], frame['routes'], frame['strict_segments']]).replace('106.300', ''))
        for row in frame['daily_station_observations']:
            self.assertIsNone(row['ec_mS_m'])
            self.assertTrue(row['coordinate'])

    def test_anonymous_estimate_uses_publishable_anchors_only(self):
        path = self.folder / 'observations.csv.gz'
        lines = gzip.decompress(path.read_bytes()).decode('utf-8').splitlines()
        lines = [line.replace(',synthetic,A,OK,synthetic,INTERNAL,', ',odm_salinity_20261129,A,OK,synthetic,INTERNAL,')
                     .replace(',synthetic,C,OK,synthetic,INTERNAL,', ',odm_salinity_20261129,C,OK,synthetic,INTERNAL,') for line in lines]
        path.write_bytes(gzip.compress((chr(10).join(lines) + chr(10)).encode('utf-8')))
        manifest = json.loads((self.folder / 'manifest.json').read_text(encoding='utf-8'))
        manifest['files'][path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
        (self.folder / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
        research._load.cache_clear()
        frame = self.frame()
        # A (100) and C (700) are publishable, B (300) is not: the line runs A to C and 300 appears nowhere
        values = self.values(frame)
        self.assertTrue(values and all(100 <= v <= 700 for v in values))
        self.assertEqual({(f['properties']['left_anchor']['station'], f['properties']['right_anchor']['station']) for f in frame['strict_segments']}, {('A', 'C')})
        self.assertEqual(frame['routes'][0]['withheld_anchors'], ['B'])
        self.assertIsNone(next(r for r in frame['daily_station_observations'] if r['station'] == 'B')['ec_mS_m'])
        middle = [f['properties'] for f in frame['strict_segments'] if abs(f['properties']['chainage_km'] - 20) < 1]
        self.assertTrue(all(abs(p['ec_mS_m'] - (100 + 600 * (p['chainage_km'] - 10) / 30)) < 0.11 for p in middle))     # chainage is reported to 0.01 km

    def test_daily_max_needs_both_peaks(self):
        self.staff()
        frame = self.frame(observation_type='daily_max_2peaks')
        self.assertEqual([r['station'] for r in frame['daily_station_observations']], ['B'])
        self.assertEqual(frame['daily_station_observations'][0]['ec_mS_m'], 400)
        self.assertEqual(frame['strict_segments'], [])

    def test_methods_differ_and_match_their_definitions(self):
        self.staff()
        first = lambda method: self.frame(method=method)['strict_segments'][0]['properties']['ec_mS_m']
        self.assertLess(first('nearest'), first('linear') + 1e-9)
        self.assertEqual(first('nearest'), 100)
        self.assertNotAlmostEqual(first('log_linear'), first('linear'), places=3)
        self.assertGreater(first('river_idw'), 100)
        self.assertGreater(first('euclid_idw'), 100)

    def test_an_anchor_on_a_side_channel_does_not_break_the_river_chain(self):
        # drop the pairs through B: A must connect straight to C, B stays an anchor point but unlinked
        systems = json.loads((self.folder / 'systems.json').read_text(encoding='utf-8'))
        systems['S']['pairs'] = [p for p in systems['S']['pairs'] if (p['a'], p['b']) == ('A', 'C')]
        (self.folder / 'systems.json').write_text(json.dumps(systems), encoding='utf-8')
        manifest = json.loads((self.folder / 'manifest.json').read_text(encoding='utf-8'))
        manifest['files']['systems.json'] = hashlib.sha256((self.folder / 'systems.json').read_bytes()).hexdigest()
        (self.folder / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
        research._load.cache_clear()
        self.staff()
        frame = self.frame()
        self.assertEqual({(f['properties']['left_anchor']['station'], f['properties']['right_anchor']['station']) for f in frame['strict_segments']}, {('A', 'C')})
        self.assertEqual(frame['routes'][0]['not_same_path'], ['B'])

    def test_benchmark_subset_drops_added_anchors(self):
        self.staff()
        self.assertEqual(self.frame(subset='benchmark')['n_anchors'], 2)

    def test_dates_report_anchor_counts(self):
        dates = self.get('/expanded/dates', observation_type='at_07h')
        self.assertEqual(dates['items'], ['2025-03-01'])
        self.assertEqual(dates['anchor_counts']['2025-03-01'], 3)

    def test_bad_arguments_are_422(self):
        for params in (dict(method='kriging'), dict(observation_type='sample'), dict(date='2025-3-1')):
            self.assertEqual(self.client.get(BASE + '/expanded/frame', params=dict(dict(date='2025-03-01', observation_type='at_07h'), **params)).status_code, 422, params)


class SeriesTests(Snapshot):
    def test_catalogue_of_series_states_access(self):
        items = {s['id']: s for s in self.get('/series')['items']}
        self.assertTrue(items['open']['accessible'])
        self.assertFalse(items['closed']['accessible'])

    def test_range_is_applied_and_restricted_series_return_no_point(self):
        body = self.get('/series/open', date_from='2000-02-01', date_to='2000-02-01')
        self.assertEqual(body['points'], [['2000-02-01T01:00', 1.0], ['2000-02-01T03:00', 2.0]])
        self.assertEqual(body['resolution'], 'hourly')
        body = self.get('/series/closed')
        self.assertEqual(body['points'], [])
        self.assertTrue(body['withheld'])
        self.staff()
        self.assertEqual(len(self.get('/series/closed')['points']), 3)

    def test_long_hourly_ranges_become_labelled_daily_means(self):
        self.staff()
        body = self.get('/series/closed', max_points=2)
        self.assertEqual(body['resolution'], 'daily_mean')
        self.assertEqual(body['points'], [['2000-02-01', 1.5], ['2000-02-02', 3.0]])

    def test_unknown_series_and_tampering(self):
        self.assertEqual(self.client.get(BASE + '/series/nope').status_code, 404)
        target = self.folder / 'series_open.csv.gz'
        stamp = target.stat().st_mtime_ns
        self.assertEqual(self.client.get(BASE + '/series/open').status_code, 200)   # warm every cache
        target.write_bytes(b'x')
        os.utime(target, ns=(stamp, stamp))   # same clock tick: cache keys cannot see the change
        self.assertEqual(self.client.get(BASE + '/series/open').status_code, 503)


class RightsTests(Snapshot):
    def test_history_hides_restricted_rows_from_anonymous(self):
        body = self.get('/stations/C/observations')
        self.assertEqual([r['statistic'] for r in body['items']], ['instantaneous_2hourly'])
        self.assertEqual(body['withheld_rows'], 1)
        self.staff()
        body = self.get('/stations/C/observations')
        self.assertEqual(body['total'], 2)
        self.assertEqual(body['withheld_rows'], 0)

    def test_catalog_carries_no_values(self):
        body = self.get('/catalog')
        self.assertEqual(len(body['stations']), 3)
        self.assertNotIn('value', json.dumps(body['stations']))

    def test_unknown_station_is_404(self):
        self.assertEqual(self.client.get(BASE + '/stations/NOPE/observations').status_code, 404)

    def test_tampered_snapshot_is_refused(self):
        (self.folder / 'points.json').write_text('[{"x":1}]', encoding='utf-8')
        self.assertEqual(self.client.get(BASE + '/points').status_code, 503)

    def test_missing_snapshot_is_503_not_empty(self):
        with patch.dict(os.environ, WEBGIS_STATION_RESEARCH_DIR=str(self.folder / 'none')):
            self.assertEqual(self.client.get(BASE + '/catalog').status_code, 503)

    def test_benchmark_aggregates_are_public(self):
        self.assertEqual(self.client.get(BASE + '/benchmark').status_code, 200)


class ExistingDailyLayerGatingTests(unittest.TestCase):
    DATE = '2026-01-15'

    def setUp(self):
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.addCleanup(app.dependency_overrides.clear)

    def frame(self):
        response = self.client.get('/api/v1/workspace/simulation/daily-frame', params=dict(date=self.DATE, anchor_policy='RESEARCH'))
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_anonymous_gets_no_bulletin_value_anywhere(self):
        with patch('backend.domain.publication.PUBLIC_WATER_READINGS',False):
            frame = self.frame()
        self.assertTrue(frame['values_withheld'])
        text = json.dumps({k: frame[k] for k in ('daily_station_observations', 'strict_segments', 'routes', 'gates')})
        for row in frame['daily_station_observations']:
            self.assertIsNone(row['ec_mS_m'])
            self.assertNotIn('source_rows', row)
        self.assertNotRegex(text, r'"(ec_mS_m|start_ec_mS_m|end_ec_mS_m|simulated_outside_ec_mS_m)": [0-9]')

    def test_owner_authorized_public_reading_is_visible_without_a_staff_session(self):
        frame=self.frame()
        self.assertTrue(any(r['ec_mS_m'] is not None for r in frame['daily_station_observations']))

    def test_staff_keeps_values(self):
        app.dependency_overrides[read_optional_user] = lambda: STAFF
        frame = self.frame()
        self.assertFalse(frame.get('values_withheld', False))
        self.assertTrue(any(row['ec_mS_m'] is not None for row in frame['daily_station_observations']))

    def test_intake_rows_need_staff(self):
        response = self.client.get('/api/v1/workspace/intake/observations', params=dict(point='x'))
        self.assertEqual(response.status_code, 401)


class AllWildcardTests(unittest.TestCase):
    ROW = dict(location_id='L1', canonical_station='X', scope_source_ids='ALL', scope_station_ids='TG_X', scope_aggregations='ALL', coordinate=[106.0, 10.0],
               coordinate_quality='REJECTED', review_state='NOT_PROPOSED', link_status='NONE', anchor_eligibility='NONE', supersedes='')

    def test_all_means_every_value_and_the_reason_is_eligibility(self):
        for policy in daily_anchors.POLICIES:
            self.assertEqual(daily_anchors.select_location([self.ROW], policy, 'X', 'any_source', 'tidal_peak_am'), (None, 'NOT_ELIGIBLE_FOR_POLICY'))

    def test_explicit_scope_still_excludes(self):
        row = dict(self.ROW, scope_aggregations='at_07h')
        self.assertEqual(daily_anchors.select_location([row], 'RESEARCH', 'X', 's', 'tidal_peak_am'), (None, 'OUT_OF_LOCATION_SCOPE'))


class AcceptanceErrorTests(unittest.TestCase):
    PARAMS = dict(date='2025-03-01', type='at_07h')

    def setUp(self):
        self.client = TestClient(app, raise_server_exceptions=False)
        self.addCleanup(self.client.close)

    def code(self, path, env):
        clean = {k: v for k, v in os.environ.items() if k != 'WEBGIS_ACC_DSN'}
        with patch.dict(os.environ, dict(clean, **env), clear=True):
            response = self.client.get('/api/v1/acceptance/' + path, params=self.PARAMS)
        self.assertEqual(response.status_code, 503, response.text)
        return response.json()['detail']['code']

    def test_missing_dsn_never_falls_back_to_pg_variables(self):
        with patch('psycopg.connect') as connect:
            self.assertEqual(self.code('anchors', {}), 'ACCEPTANCE_DB_NOT_CONFIGURED')
            self.assertEqual(self.code('daily-anchors', {}), 'ACCEPTANCE_DB_NOT_CONFIGURED')
            connect.assert_not_called()

    def test_guard_refusal_is_503(self):
        class Wrong:
            read_only = False

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def execute(self, sql):
                return type('R', (), {'fetchone': lambda _: ('dongthap_gis',)})()

            def rollback(self):
                pass

            def close(self):
                pass

        with patch('psycopg.connect', return_value=Wrong()):
            self.assertEqual(self.code('anchors', {'WEBGIS_ACC_DSN': 'dbname=whatever'}), 'ACCEPTANCE_DB_GUARD')


if __name__ == '__main__':
    unittest.main()
