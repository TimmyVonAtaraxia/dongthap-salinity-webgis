"""WP D: strict daily observation map, route chainage and gate EC gating (tests written before the code)."""
import csv
import hashlib
import json
import math
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.main import app
from backend.paths import current_path, recorded_path
from backend.domain import daily_anchors as da
from backend.services import spatial_simulation as simulation

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / 'tests/fixtures/station_location_v3_TEST_FIXTURE.csv'
SNAPSHOT = ROOT / 'tests/fixtures/monthly_frame_snapshot_before_wpd.json'
ROUTES = ROOT / 'data/spatial/river_network/routes_v1'
B0_SNAPS = Path(__file__).resolve().parents[1] / 'outputs/spatial/spatial_b0_20261201/station_snaps.csv'
EC_PATH = ROOT / 'data/derived/ec_unified_20261129/ec_unified.csv'
GATE_LINKS = ROOT / 'data/metadata/gates/gate_river_link_reviewed.csv'
CROSSWALK = ROOT / 'data/metadata/gates/gate_crosswalk_db_catalog.csv'
# B0 network chainage (km from the Cua Tieu outlet) of the base-variant snaps, recomputed from line/along.
B0_CUA_TIEU_KM = {'VAM_KENH': 1.850856, 'LONG_HAI': 12.190876, 'VAM_GIONG': 24.468746,
                  'HOA_DINH': 31.141466, 'TAN_MY_CHANH': 42.888138}
STRICT_DAY_5 = '2026-01-15'   # VK, LH, VG, HD, TMC (+ RM off route) have both tidal peaks
TYPICAL_DAY_4 = '2026-05-28'  # LH, VG, HD, TMC (+ RM)
SPARSE_DAY_2 = '2026-09-18'   # VK, LH (+ RM)


def moved(value, convert=current_path):
    """Provenance path strings mapped across the refactor of 02/12/2026 (``current_path`` or
    ``recorded_path``); other values unchanged. The snapshot was taken before the refactor."""
    if isinstance(value, dict):
        return {moved(k, convert): moved(v, convert) for k, v in value.items()}
    if isinstance(value, list):
        return [moved(v, convert) for v in value]
    if isinstance(value, str) and value.startswith('data/'):
        path, sep, rest = value.partition(':')
        return convert(path) + sep + rest
    return value


def h(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=True,
                                     separators=(',', ':')).encode()).hexdigest()


def ec_rows(day, station, aggregations):
    with EC_PATH.open(encoding='utf-8-sig', newline='') as stream:
        return [float(r['ec_mS_m']) for r in csv.DictReader(stream)
                if r['observation_date'] == day and r['station'] == station and r['aggregation'] in aggregations]


class StrictEnvironment(unittest.TestCase):
    """Snapshot storage, the test location fixture and the shipped (all PENDING) gate links."""
    extra_env = {}

    def setUp(self):
        environment = dict(os.environ, WEBGIS_RESEARCH_MODE='snapshot',
                           WEBGIS_STATION_LOCATION_FILE=str(FIXTURE), **self.extra_env)
        environment.pop('WEBGIS_RESEARCH_FILE', None)
        environment.pop('WEBGIS_DAILY_INTERPOLATION_METHOD', None)
        environment.pop('WEBGIS_GATE_RIVER_LINK_FILE', None)
        environment.update(self.extra_env)
        configured = patch.dict(os.environ, environment, clear=True)
        configured.start()
        self.addCleanup(configured.stop)
        simulation.clear_daily_caches()
        self.addCleanup(simulation.clear_daily_caches)

    def frame(self, day, observation_type='daily_max_2peaks', policy='RESEARCH'):
        return simulation.simulation_daily_frame(day, 120.0, 150.0, observation_type, policy)

    @staticmethod
    def route(frame, route_id):
        return next(r for r in frame['routes'] if r['route_id'] == route_id)


class InterpolationTransformTests(unittest.TestCase):
    def test_loglinear_round_trip_and_zero(self):
        for ec in [0.0, 1e-9, 0.5, 1.0, 25.7, 692.0, 5468.75]:
            with self.subTest(ec=ec):
                y = da.to_interpolation_space(ec, 'LOGLINEAR')
                self.assertAlmostEqual(da.from_interpolation_space(y, 'LOGLINEAR'), ec, places=9)
        self.assertEqual(da.to_interpolation_space(0.0, 'LOGLINEAR'), 0.0)
        self.assertEqual(da.from_interpolation_space(0.0, 'LOGLINEAR'), 0.0)
        self.assertAlmostEqual(da.to_interpolation_space(1.0, 'LOGLINEAR'), math.log(2.0))
        self.assertEqual(da.to_interpolation_space(7.5, 'LINEAR'), 7.5)

    def test_negative_or_nonfinite_ec_and_unknown_method_rejected(self):
        for method in da.METHODS:
            for ec in [-0.001, float('nan'), float('inf')]:
                with self.subTest(method=method, ec=ec), self.assertRaises(ValueError):
                    da.to_interpolation_space(ec, method)
        with self.assertRaises(ValueError):
            da.to_interpolation_space(1.0, 'IDW')

    def test_pair_values_are_exact_and_never_extrapolate(self):
        left, right = (10.0, 100.0), (20.0, 400.0)
        self.assertEqual(da.interpolate_pair(15.0, left, right, 'LINEAR'), 250.0)
        expected = math.expm1((math.log1p(100.0) + math.log1p(400.0)) / 2)
        self.assertAlmostEqual(da.interpolate_pair(15.0, left, right, 'LOGLINEAR'), expected, places=9)
        self.assertLess(da.interpolate_pair(15.0, left, right, 'LOGLINEAR'), 250.0)
        self.assertEqual(da.interpolate_pair(10.0, left, right, 'LOGLINEAR'), 100.0)
        self.assertEqual(da.interpolate_pair(15.0, (10.0, 0.0), (20.0, 0.0), 'LOGLINEAR'), 0.0)
        for x in [9.999, 20.001]:
            with self.assertRaises(ValueError):
                da.interpolate_pair(x, left, right, 'LINEAR')

    def test_route_evaluation_is_null_outside_anchor_domain(self):
        anchors = [dict(chainage_km=2.0, ec_mS_m=1800.0, station='A'),
                   dict(chainage_km=12.0, ec_mS_m=800.0, station='B')]
        inside = da.evaluate_on_route(7.0, anchors, 'LINEAR')
        self.assertEqual((inside['ec_mS_m'], inside['status']), (1300.0, 'INTERPOLATED'))
        self.assertEqual((inside['left']['station'], inside['right']['station']), ('A', 'B'))
        self.assertEqual(inside['anchor_spacing_km'], 10.0)
        for x in [0.0, 1.999, 12.001, 90.0]:
            result = da.evaluate_on_route(x, anchors, 'LINEAR')
            self.assertIsNone(result['ec_mS_m'])
            self.assertEqual(result['status'], 'OUTSIDE_ANCHOR_DOMAIN')
        lonely = da.evaluate_on_route(7.0, anchors[:1], 'LINEAR')
        self.assertIsNone(lonely['ec_mS_m'])
        self.assertEqual(lonely['status'], 'INSUFFICIENT_ANCHORS')


class LocationPolicyTests(unittest.TestCase):
    def setUp(self):
        self.locations = da.read_station_locations(FIXTURE)

    def test_missing_contract_column_is_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'bad.csv'
            path.write_text('location_id,canonical_station,lat,lon\nX,Y,10,106\n', encoding='utf-8')
            with self.assertRaises(ValueError):
                da.read_station_locations(path)

    def test_strict_and_research_selection_follow_the_location_file(self):
        def chosen(policy, station, source='tiengiang_dry_bulletins_20261129', aggregation='tidal_peak_am'):
            row, reason = da.select_location(self.locations, policy, station, source, aggregation)
            return row and row['location_id'], reason
        self.assertEqual(chosen('STRICT', 'VAM_KENH')[0], 'TEST_LOC_VAM_KENH')
        self.assertEqual(chosen('STRICT', 'TAN_MY_CHANH')[0], 'TEST_LOC_TAN_MY_CHANH')
        self.assertEqual(chosen('STRICT', 'LONG_HAI'), (None, 'NOT_ELIGIBLE_FOR_POLICY'))
        self.assertEqual(chosen('RESEARCH', 'LONG_HAI')[0], 'TEST_LOC_LONG_HAI')  # superseding row wins
        self.assertEqual(chosen('RESEARCH', 'VAM_KENH')[0], 'TEST_LOC_VAM_KENH')
        self.assertEqual(chosen('RESEARCH', 'XUAN_HOA'), (None, 'NOT_ELIGIBLE_FOR_POLICY'))  # PENDING review
        self.assertEqual(chosen('RESEARCH', 'NO_SUCH_STATION'), (None, 'NO_LOCATION_RECORD'))
        self.assertEqual(chosen('STRICT', 'MY_THO', 'tiengiang_dry_bulletins_20261129', 'tidal_peak_am'),
                         (None, 'OUT_OF_LOCATION_SCOPE'))
        self.assertEqual(chosen('STRICT', 'MY_THO', 'mrc_raw', 'sample')[0], 'TEST_LOC_MY_THO_MRC')
        self.assertEqual(da.location_policy_tier(next(r for r in self.locations
                                                      if r['location_id'] == 'TEST_LOC_VAM_GIONG')), 'RESEARCH')
        self.assertEqual(da.location_policy_tier(next(r for r in self.locations
                                                      if r['location_id'] == 'TEST_LOC_VAM_KENH')), 'STRICT')

    def test_research_accepts_provisional_link_strict_does_not(self):
        # Owner decision 01/12: RESEARCH = VERIFIED or owner-approved APPROXIMATE coordinates; a VERIFIED river
        # link is required only for STRICT. REJECTED / NONE links stay excluded. NOT_PROPOSED / PROPOSED rows stay out.
        base = dict(coordinate=[106.6, 10.3], review_state='OWNER_APPROVED', coordinate_quality='APPROXIMATE',
                    anchor_eligibility='RESEARCH_IF_APPROVED', link_status='PROVISIONAL')
        self.assertEqual(da.location_policy_tier(base), 'RESEARCH')
        self.assertIsNone(da.location_policy_tier(dict(base, link_status='NONE')))
        self.assertIsNone(da.location_policy_tier(dict(base, link_status='REJECTED')))
        self.assertIsNone(da.location_policy_tier(dict(base, review_state='PROPOSED_FOR_OWNER')))
        verified = dict(base, coordinate_quality='VERIFIED', anchor_eligibility='STRICT')
        self.assertEqual(da.location_policy_tier(verified), 'RESEARCH')  # provisional link: not STRICT
        self.assertEqual(da.location_policy_tier(dict(verified, link_status='VERIFIED')), 'STRICT')

    def test_real_v3_file_parses_and_unapproved_rows_give_no_anchor(self):
        real = Path(__file__).resolve().parents[1] / 'data/archive/metadata/station_location_v3_20261201/station_location_v3.csv'
        if not real.exists():
            self.skipTest('v3 file not present on this machine')
        rows = da.read_station_locations(real)
        self.assertEqual(len(rows), 103)
        self.assertFalse([r['location_id'] for r in rows if da.location_policy_tier(r) == 'STRICT'])
        self.assertFalse([r['location_id'] for r in rows if r['review_state'] != 'OWNER_APPROVED'
                          and da.location_policy_tier(r)])


class RouteArtifactTests(unittest.TestCase):
    def test_manifest_hashes_and_routes(self):
        manifest = json.loads((ROUTES / 'manifest.json').read_text(encoding='utf-8'))
        for name, digest in manifest['outputs'].items():
            self.assertEqual(hashlib.sha256((ROUTES / name).read_bytes()).hexdigest(), digest, name)
        self.assertEqual(set(manifest['routes']), {'CUA_TIEU', 'CUA_DAI'})
        self.assertEqual(manifest['outlets']['CUA_TIEU']['node'], 330013181)
        self.assertEqual(manifest['outlets']['CUA_DAI']['node'], 330069160)
        self.assertEqual(len(manifest['source']['sha256']), 64)
        routes = json.loads((ROUTES / 'routes.geojson').read_text(encoding='utf-8'))['features']
        for feature in routes:
            chain = feature['properties']['chainage_km']
            self.assertEqual(len(chain), len(feature['geometry']['coordinates']))
            self.assertAlmostEqual(chain[0], 0.0, places=9)
            self.assertTrue(all(b >= a for a, b in zip(chain, chain[1:])))

    @unittest.skipUnless(B0_SNAPS.is_file(), 'B0 station snaps not available on this machine')
    def test_anchor_chainage_matches_b0_snaps(self):
        network = da.RouteNetwork.from_dir(ROUTES)
        with B0_SNAPS.open(encoding='utf-8') as stream:
            snaps = {r['station']: r for r in csv.DictReader(stream) if r['variant'] == 'base'}
        for station, expected in B0_CUA_TIEU_KM.items():
            with self.subTest(station=station):
                position = network.route_positions(float(snaps[station]['lon']), float(snaps[station]['lat']), 2.0)
                self.assertEqual(position['grit_gid'], int(snaps[station]['grit_id']))
                self.assertAlmostEqual(position['routes']['CUA_TIEU'], expected, delta=0.01)

    def test_rach_muong_and_my_tho_are_not_on_the_cua_tieu_route(self):
        network = da.RouteNetwork.from_dir(ROUTES)
        rach_muong = network.route_positions(106.66308, 10.25401, 2.0)
        self.assertNotIn('CUA_TIEU', rach_muong['routes'])
        my_tho = network.route_positions(106.35300, 10.35912, 2.0)
        self.assertEqual(my_tho['routes'], {})  # known limitation: parallel GRIT channel


class DailyStrictFrameTests(StrictEnvironment):
    def test_all_anchors_share_the_selected_observation_type(self):
        for observation_type, allowed in [('daily_max_2peaks', {'tidal_peak_am', 'tidal_peak_pm'}),
                                          ('tidal_peak_am', {'tidal_peak_am'}),
                                          ('tidal_peak_pm', {'tidal_peak_pm'}), ('at_07h', {'at_07h'})]:
            with self.subTest(observation_type=observation_type):
                frame = self.frame(STRICT_DAY_5, observation_type)
                self.assertEqual(frame['observation_type'], observation_type)
                anchors = [a for r in frame['routes'] for a in r['anchors']]
                self.assertTrue(anchors)
                for anchor in anchors:
                    self.assertEqual(anchor['observation_type'], observation_type)
                    self.assertLessEqual(set(anchor['aggregations']), allowed)
                    if observation_type == 'daily_max_2peaks':
                        self.assertEqual(set(anchor['aggregations']), allowed)
        frame = self.frame(STRICT_DAY_5)
        vam_kenh = next(a for a in self.route(frame, 'CUA_TIEU')['anchors'] if a['station'] == 'VAM_KENH')
        self.assertEqual(vam_kenh['ec_mS_m'], max(ec_rows(STRICT_DAY_5, 'VAM_KENH', {'tidal_peak_am', 'tidal_peak_pm'})))

    def test_unknown_observation_type_and_policy_are_client_errors(self):
        for kwargs in [dict(observation_type='max_to_morning'), dict(observation_type='sample'),
                       dict(policy='LOOSE')]:
            with self.subTest(**kwargs), self.assertRaises(simulation.WorkspaceError) as error:
                self.frame(STRICT_DAY_5, **kwargs)
            self.assertEqual(error.exception.status_code, 422)

    def test_no_monthly_anchor_and_no_estuary_boundary(self):
        for day in [STRICT_DAY_5, TYPICAL_DAY_4, SPARSE_DAY_2]:
            frame = self.frame(day)
            with self.subTest(day=day):
                self.assertEqual(frame['mode'], 'DAILY_STRICT')
                self.assertEqual(frame['river_segments'], [])
                self.assertEqual(frame['boundary_conditions'], [])
                self.assertEqual(frame['isohaline_boundaries'], [])
                self.assertNotIn('inputs', frame)
                self.assertFalse(frame['assumptions']['estuary_boundary_applied'])
                self.assertFalse(frame['assumptions']['monthly_anchors_used'])
                for route in frame['routes']:
                    for anchor in route['anchors']:
                        self.assertNotIn(anchor['source_id'], {'monthly_station_input', 'estuary_boundary_v2'})
                        self.assertNotEqual(anchor['chainage_km'], 175)
                        self.assertNotIn(anchor['station'], {'TAN_CHAU', 'MY_THO', 'MY_THUAN'})

    def test_segments_outside_anchor_domain_are_null(self):
        frame = self.frame(STRICT_DAY_5)
        cua_tieu = self.route(frame, 'CUA_TIEU')
        first, last = cua_tieu['anchors'][0]['chainage_km'], cua_tieu['anchors'][-1]['chainage_km']
        seen = {'inside': 0, 'outside': 0}
        for feature in frame['strict_segments']:
            props = feature['properties']
            chain = props['route_chainage_km'].get('CUA_TIEU')
            if chain is None:
                continue
            start, end = chain
            low, high = min(start, end), max(start, end)
            if high <= first + 1e-9 or low >= last - 1e-9:
                seen['outside'] += 1
                self.assertIsNone(props['route_evaluations']['CUA_TIEU']['ec_mS_m'])
                self.assertEqual(props['route_evaluations']['CUA_TIEU']['status'], 'OUTSIDE_ANCHOR_DOMAIN')
            else:
                seen['inside'] += 1
                self.assertGreaterEqual(low, first - 1e-9)
                self.assertLessEqual(high, last + 1e-9)
                self.assertEqual(props['route_evaluations']['CUA_TIEU']['status'], 'INTERPOLATED')
        self.assertTrue(seen['inside'] and seen['outside'])
        for feature in frame['strict_segments']:
            props = feature['properties']
            if props['status'] != 'INTERPOLATED':
                self.assertIsNone(props['ec_mS_m'])
                self.assertIsNone(props['start_ec_mS_m'])
                self.assertIsNone(props['end_ec_mS_m'])

    def test_anchor_chainage_equals_route_artifact_km(self):
        frame = self.frame(STRICT_DAY_5)
        anchors = {a['station']: a for a in self.route(frame, 'CUA_TIEU')['anchors']}
        self.assertEqual(set(anchors), {'VAM_KENH', 'LONG_HAI', 'VAM_GIONG', 'HOA_DINH', 'TAN_MY_CHANH'})
        for station, anchor in anchors.items():
            with self.subTest(station=station):
                self.assertAlmostEqual(anchor['chainage_km'], B0_CUA_TIEU_KM[station], delta=0.01)
                self.assertEqual(anchor['chainage_basis'], 'GRIT_ROUTE_KM_FROM_OUTLET')
        chainages = [a['chainage_km'] for a in self.route(frame, 'CUA_TIEU')['anchors']]
        self.assertEqual(chainages, sorted(chainages))
        spacing = self.route(frame, 'CUA_TIEU')['anchor_spacing_km']
        self.assertEqual(len(spacing), 4)
        self.assertAlmostEqual(spacing[0], B0_CUA_TIEU_KM['LONG_HAI'] - B0_CUA_TIEU_KM['VAM_KENH'], delta=0.01)

    def test_rach_muong_never_joins_cua_tieu(self):
        frame = self.frame(STRICT_DAY_5)
        for route in frame['routes']:
            self.assertNotIn('RACH_MUONG', [a['station'] for a in route['anchors']])
        row = next(r for r in frame['daily_station_observations'] if r['station'] == 'RACH_MUONG')
        self.assertFalse(row['is_anchor'])
        self.assertEqual(row['anchor_exclusion_reason'], 'NOT_ON_ANY_ROUTE')
        self.assertIsNotNone(row['coordinate'])

    def test_strict_vs_research_anchor_sets(self):
        strict = self.frame(STRICT_DAY_5, policy='STRICT')
        research = self.frame(STRICT_DAY_5, policy='RESEARCH')
        self.assertEqual([a['station'] for a in self.route(strict, 'CUA_TIEU')['anchors']], ['VAM_KENH', 'TAN_MY_CHANH'])
        self.assertTrue(all(a['policy_tier'] == 'STRICT' for a in self.route(strict, 'CUA_TIEU')['anchors']))
        self.assertEqual(len(self.route(research, 'CUA_TIEU')['anchors']), 5)
        self.assertEqual(strict['anchor_policy'], 'STRICT')
        self.assertEqual(research['anchor_policy'], 'RESEARCH')
        self.assertFalse(research['layer_fully_verified'])
        self.assertIn('RESEARCH', research['policy_label'])
        self.assertIn(
            'APPROXIMATE', {a['coordinate_quality'] for a in self.route(research, 'CUA_TIEU')['anchors']})
        excluded = {r['station']: r['anchor_exclusion_reason'] for r in strict['daily_station_observations']
                    if not r['is_anchor']}
        self.assertEqual(excluded['LONG_HAI'], 'NOT_ELIGIBLE_FOR_POLICY')

    def test_route_with_fewer_than_two_anchors_is_not_coloured(self):
        frame = self.frame(STRICT_DAY_5, policy='STRICT')
        cua_dai = self.route(frame, 'CUA_DAI')
        self.assertLess(len(cua_dai['anchors']), 2)
        self.assertEqual(cua_dai['status'], 'INSUFFICIENT_ANCHORS')
        for feature in frame['strict_segments']:
            evaluation = feature['properties']['route_evaluations'].get('CUA_DAI')
            if evaluation:
                self.assertIsNone(evaluation['ec_mS_m'])
        sparse = self.frame(SPARSE_DAY_2, policy='RESEARCH')
        self.assertEqual([a['station'] for a in self.route(sparse, 'CUA_TIEU')['anchors']], ['VAM_KENH', 'LONG_HAI'])

    def test_missing_location_file_gives_no_anchor_and_a_reason(self):
        with patch.dict(os.environ, {'WEBGIS_STATION_LOCATION_FILE': str(ROOT / 'missing_location_file.csv')}):
            simulation.clear_daily_caches()
            frame = self.frame(STRICT_DAY_5)
        self.assertEqual(frame['location_file']['status'], 'MISSING')
        self.assertTrue(all(not r['anchors'] for r in frame['routes']))
        self.assertTrue(all(f['properties']['ec_mS_m'] is None for f in frame['strict_segments']))

    def test_metadata_labels_for_display(self):
        frame = self.frame(TYPICAL_DAY_4)
        self.assertEqual(frame['interpolation_method'], 'LINEAR')
        self.assertEqual(frame['interpolation_method_status'], 'PROVISIONAL_DEFAULT_AFTER_B1')
        self.assertIn('B1', frame['interpolation_method_label'])
        route = self.route(frame, 'CUA_TIEU')
        self.assertEqual(route['n_anchors'], 4)
        anchor = route['anchors'][0]
        for key in ('source_ids', 'location_id', 'coordinate_quality', 'policy_tier', 'converted_from_g_l',
                    'multi_value_day', 'observation_time_local'):
            self.assertIn(key, anchor)
        self.assertTrue(anchor['converted_from_g_l'])
        segment = next(f['properties'] for f in frame['strict_segments'] if f['properties']['status'] == 'INTERPOLATED')
        for key in ('left_anchor', 'right_anchor', 'anchor_spacing_km', 'observation_type', 'interpolation_method',
                    'anchor_policy'):
            self.assertIn(key, segment)

    def test_daily_dates_follow_type_and_report_anchor_counts(self):
        result = simulation.simulation_daily_dates('daily_max_2peaks', 'RESEARCH')
        self.assertIn(STRICT_DAY_5, result['items'])
        self.assertEqual(result['anchor_counts'][STRICT_DAY_5], 5)
        self.assertEqual(result['anchor_counts'][SPARSE_DAY_2], 2)
        strict = simulation.simulation_daily_dates('daily_max_2peaks', 'STRICT')
        self.assertEqual(strict['anchor_counts'][STRICT_DAY_5], 2)

    def test_api_routes_accept_type_and_policy(self):
        client = TestClient(app)
        self.addCleanup(client.close)
        response = client.get('/api/v1/workspace/simulation/daily-frame',
                              params=dict(date=STRICT_DAY_5, observation_type='at_07h', anchor_policy='STRICT'))
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()['observation_type'], 'at_07h')
        self.assertEqual(response.json()['anchor_policy'], 'STRICT')
        bad = client.get('/api/v1/workspace/simulation/daily-frame',
                         params=dict(date=STRICT_DAY_5, observation_type='period_max'))
        self.assertEqual(bad.status_code, 422)
        dates = client.get('/api/v1/workspace/simulation/daily-dates', params=dict(observation_type='tidal_peak_pm'))
        self.assertEqual(dates.status_code, 200, dates.text)
        self.assertEqual(dates.json()['observation_type'], 'tidal_peak_pm')


class GateGatingTests(StrictEnvironment):
    def test_shipped_gate_links_are_all_pending(self):
        with GATE_LINKS.open(encoding='utf-8-sig', newline='') as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual(len(rows), 42)
        self.assertEqual({r['link_status'] for r in rows}, {'PENDING'})
        self.assertEqual({r['map_coordinate_status'] for r in rows if r['gate_code'] in
                          {'DTG013', 'DTG014', 'DTG015'}}, {'PLACEHOLDER'})
        with CROSSWALK.open(encoding='utf-8-sig', newline='') as stream:
            pairs = list(csv.DictReader(stream))
        self.assertTrue(pairs)
        self.assertEqual({r['status'] for r in pairs}, {'PENDING'})

    def test_pending_gates_have_null_ec_in_daily_and_monthly_modes(self):
        for frame in [self.frame(STRICT_DAY_5), simulation.simulation_frame('2024-04'),
                      simulation.simulation_frame('2016-03')]:
            self.assertTrue(frame['gates'])
            for gate in frame['gates']:
                with self.subTest(mode=frame.get('mode'), gate=gate['gate_code']):
                    self.assertIsNone(gate['simulated_outside_ec_mS_m'])
                    self.assertIsNone(gate['simulated_outside_salinity_g_l'])
                    self.assertIsNone(gate['simulated_gate_state'])
                    self.assertEqual(gate['ec_status'], 'NO_ESTIMATE')
                    self.assertEqual(gate['ec_status_reason'], 'GATE_LINK_NOT_VERIFIED')
                    self.assertEqual(gate['advisory_label'], 'Chưa có ước tính')
                    self.assertEqual(gate['gate_link_status'], 'PENDING')
                    self.assertIsNone(gate['actuator_command'])
                    self.assertFalse(gate['gate_decision_eligible'])

    def write_links(self, folder, rows):
        with GATE_LINKS.open(encoding='utf-8-sig', newline='') as stream:
            source = list(csv.DictReader(stream))
        fields = list(source[0])
        updates = {r['gate_code']: r for r in rows}
        path = Path(folder) / 'links.csv'
        with path.open('w', encoding='utf-8', newline='') as stream:
            writer = csv.DictWriter(stream, fieldnames=fields)
            writer.writeheader()
            for row in source:
                writer.writerow(dict(row, **updates.get(row['gate_code'], {})))
        return path

    def test_verified_gate_between_anchors_gets_exact_value(self):
        verified = dict(gate_code='GATE_TG_094', link_status='VERIFIED', measured_side='RIVER', route_id='CUA_TIEU',
                        route_chainage_km='5.0', link_evidence='TEST')
        outside = dict(gate_code='GATE_TG_005', link_status='VERIFIED', measured_side='RIVER', route_id='CUA_TIEU',
                       route_chainage_km='60.0', link_evidence='TEST')
        inland = dict(gate_code='GATE_TG_006', link_status='VERIFIED', measured_side='UNKNOWN', route_id='CUA_TIEU',
                      route_chainage_km='6.0', link_evidence='TEST')
        with tempfile.TemporaryDirectory() as folder:
            path = self.write_links(folder, [verified, outside, inland])
            for method in ('LINEAR', 'LOGLINEAR'):
                with patch.dict(os.environ, {'WEBGIS_GATE_RIVER_LINK_FILE': str(path),
                                             'WEBGIS_DAILY_INTERPOLATION_METHOD': method}):
                    simulation.clear_daily_caches()
                    frame = self.frame(STRICT_DAY_5)
                anchors = {a['station']: a for a in self.route(frame, 'CUA_TIEU')['anchors']}
                vk, lh = anchors['VAM_KENH'], anchors['LONG_HAI']
                expected = da.interpolate_pair(5.0, (vk['chainage_km'], vk['ec_mS_m']),
                                               (lh['chainage_km'], lh['ec_mS_m']), method)
                gates = {g['gate_code']: g for g in frame['gates']}
                with self.subTest(method=method):
                    self.assertEqual(frame['interpolation_method'], method)
                    self.assertAlmostEqual(gates['GATE_TG_094']['simulated_outside_ec_mS_m'], round(expected, 6), places=6)
                    self.assertEqual(gates['GATE_TG_094']['ec_status'], 'INTERPOLATED')
                    self.assertEqual(gates['GATE_TG_094']['left_anchor']['station'], 'VAM_KENH')
                    self.assertEqual(gates['GATE_TG_094']['right_anchor']['station'], 'LONG_HAI')
                    self.assertIsNotNone(gates['GATE_TG_094']['simulated_gate_state'])
                    self.assertIsNone(gates['GATE_TG_005']['simulated_outside_ec_mS_m'])
                    self.assertEqual(gates['GATE_TG_005']['ec_status_reason'], 'OUTSIDE_ANCHOR_DOMAIN')
                    self.assertIsNone(gates['GATE_TG_006']['simulated_outside_ec_mS_m'])
                    self.assertEqual(gates['GATE_TG_006']['ec_status_reason'], 'MEASURED_SIDE_UNKNOWN')
            # Monthly mode: a verified gate is still not on the monthly axis unless the owner says so.
            with patch.dict(os.environ, {'WEBGIS_GATE_RIVER_LINK_FILE': str(path)}):
                simulation.clear_daily_caches()
                month = {g['gate_code']: g for g in simulation.simulation_frame('2024-04')['gates']}
            self.assertIsNone(month['GATE_TG_094']['simulated_outside_ec_mS_m'])
            self.assertEqual(month['GATE_TG_094']['ec_status_reason'], 'NOT_ON_MONTHLY_AXIS')

    def test_monthly_axis_gate_keeps_previous_projection_value(self):
        snapshot = json.loads(SNAPSHOT.read_text(encoding='utf-8'))['months']['2024-04']
        row = dict(gate_code='GATE_TG_094', link_status='VERIFIED', measured_side='RIVER', route_id='CUA_TIEU',
                   route_chainage_km='5.0', monthly_axis_eligible='TRUE', link_evidence='TEST')
        with tempfile.TemporaryDirectory() as folder:
            path = self.write_links(folder, [row])
            with patch.dict(os.environ, {'WEBGIS_GATE_RIVER_LINK_FILE': str(path)}):
                simulation.clear_daily_caches()
                frame = simulation.simulation_frame('2024-04')
        gate = next(g for g in frame['gates'] if g['gate_code'] == 'GATE_TG_094')
        anchors = [(r['chainage_km'], r['ec_mS_m']) for r in frame['boundary_conditions']]
        chainage = snapshot['gate_projection']['GATE_TG_094'][0]
        self.assertEqual(gate['chainage_km'], chainage)
        self.assertEqual(gate['simulated_outside_ec_mS_m'],
                         round(simulation.interpolate_anchors(chainage, anchors), 6))
        self.assertEqual(gate['ec_status'], 'MONTHLY_CONTEXT_ESTIMATE')

    def test_placeholder_gates_hidden_records_kept_and_nothing_merged(self):
        corridor = json.loads(simulation.CORRIDOR_PATH.read_text(encoding='utf-8-sig'))
        bundle = {'storage_mode': 'postgres', 'gates': []}
        database_rows = [
            dict(gate_code='DTG001', gate_name='Cống Vàm Giồng',
                 geometry=dict(type='Point', coordinates=[106.547889, 10.302])),
            *[dict(gate_code=f'DTG0{n}', gate_name=f'Cống giữ chỗ {n}',
                   geometry=dict(type='Point', coordinates=[106.37, 10.36])) for n in (13, 14, 15)],
        ]
        with patch.object(simulation.store, 'database_gates', return_value={'items': database_rows}):
            gates, audit = simulation._catalog_gates(bundle, corridor)
        codes = [g['gate_code'] for g in gates]
        self.assertIn('DTG001', codes)
        self.assertIn('GATE_TG_005', codes)
        self.assertEqual(len(codes), len(set(codes)))
        for code in ('DTG013', 'DTG014', 'DTG015'):
            self.assertNotIn(code, codes)
        self.assertEqual(audit['excluded_placeholder_gate_codes'], ['DTG013', 'DTG014', 'DTG015'])
        self.assertEqual(audit['gate_count'], 28)
        self.assertEqual(len(database_rows), 4)  # records untouched
        dtg001 = next(g for g in gates if g['gate_code'] == 'DTG001')
        self.assertEqual(dtg001['reconciliation']['status'], 'PENDING')
        self.assertEqual(dtg001['reconciliation']['proposed_counterpart'], 'GATE_TG_005')


class MonthlyContextTests(StrictEnvironment):
    def test_monthly_values_unchanged_against_snapshot(self):
        snapshot = json.loads(SNAPSHOT.read_text(encoding='utf-8'))
        for month, expected in snapshot['months'].items():
            frame = simulation.simulation_frame(month)
            with self.subTest(month=month):
                self.assertEqual(moved(frame['inputs']), moved(expected['inputs']))
                self.assertEqual(h(frame['river_segments']), expected['river_segments_sha256'])
                self.assertEqual(frame['boundary_conditions'], expected['boundary_conditions'])
                self.assertEqual(h(frame['isohaline_boundaries']), expected['isohaline_boundaries_sha256'])
                self.assertEqual(h(frame['assumptions']), expected['assumptions_sha256'])
                self.assertEqual([g['gate_code'] for g in frame['gates']], expected['gate_codes'])
                self.assertEqual({g['gate_code']: [g['chainage_km'], g['distance_to_axis_km']] for g in frame['gates']},
                                 {k: v for k, v in expected['gate_projection'].items()})
        timeline = [i for i in simulation.simulation_timeline()['items'] if i['year_month'] <= '2026-02']
        self.assertEqual(h(moved(timeline, recorded_path)), snapshot['timeline_items_sha256_upto_2026_02'])

    def test_monthly_frame_gains_context_labels(self):
        model = simulation.simulation_frame('2024-04')
        observed = simulation.simulation_frame('2016-03')
        self.assertEqual(model['mode'], 'MONTHLY_CONTEXT')
        codes = {label['code'] for label in model['context_labels']}
        self.assertIn('MODEL_ESTIMATE_FROM_2024', codes)
        self.assertIn('ESTUARY_BOUNDARY_IS_MODEL', codes)
        self.assertIn('ước tính mô hình từ 2024',
                      ' '.join(label['text'] for label in model['context_labels']).lower())
        observed_codes = {label['code'] for label in observed['context_labels']}
        self.assertNotIn('MODEL_ESTIMATE_FROM_2024', observed_codes)
        self.assertIn('ESTUARY_BOUNDARY_IS_MODEL', observed_codes)


if __name__ == '__main__':
    unittest.main()


class DatabaseGateAnnotationTests(StrictEnvironment):
    def test_database_gates_carry_placeholder_status_without_dropping_records(self):
        from backend.services import workspace
        rows = [dict(gate_code='DTG001', geometry=dict(type='Point', coordinates=[106.547889, 10.302])),
                dict(gate_code='DTG013', geometry=dict(type='Point', coordinates=[106.37, 10.36]))]
        with patch.object(workspace.store, 'database_gates', return_value={'items': rows, 'total': 2}):
            result = workspace.database_gates()
        self.assertEqual([r['gate_code'] for r in result['items']], ['DTG001', 'DTG013'])
        self.assertEqual({r['gate_code']: r['map_coordinate_status'] for r in result['items']},
                         {'DTG001': 'AS_SUPPLIED', 'DTG013': 'PLACEHOLDER'})
        self.assertEqual(result['total'], 2)
