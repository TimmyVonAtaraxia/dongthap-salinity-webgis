"""WP C+D integration against a private acceptance cluster: PostgreSQL -> repository -> API -> spatial service.

Skipped unless ACC_DB_DSN (owner role, for fixtures) and ACC_APP_DSN (reader login role used by the app)
point to a database named dongthap_gis_acc with migrations 42-49 applied. Tests that read real loaded
rows also need ACC_EXPECT_DAILY_DATA=1 and ACC_OBSERVATION_DATASETS (comma-separated dataset codes of the
loaded ec_unified version). Synthetic cases use a separate, non-frozen dataset version TESTFX_SYNTHETIC_DAILY
on future dates (2030), committed in setUpClass and deleted in tearDownClass.
"""
import csv
import hashlib
import json
import os
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.domain import daily_anchors as da
from backend.main import app
from backend.services import spatial_simulation as simulation

ROOT = Path(__file__).resolve().parents[1]
OWNER_DSN = os.environ.get('ACC_DB_DSN')
APP_DSN = os.environ.get('ACC_APP_DSN')
REAL = os.environ.get('ACC_EXPECT_DAILY_DATA') == '1'
OBS_DATASETS = os.environ.get('ACC_OBSERVATION_DATASETS', 'EC_UNIFIED_20261129')
V4 = ROOT / 'data/archive/metadata/station_location_v4_20261201/station_location_v4.csv'
# The approved location file of the acceptance load (owner decision 01/12/2026 section 3).
V5 = ROOT / 'data/metadata/stations/station_location_v5_20261201/station_location_v5.csv'
PEAK_DIR = Path(__file__).resolve().parents[1] / 'data/derived/ec_peak_events_20261201'
EVIDENCE = ROOT / 'outputs/acceptance/acceptance_integration_20261201'
FRAME = '/api/v1/workspace/simulation/daily-frame'
DATES = '/api/v1/workspace/simulation/daily-dates'
FX = 'TESTFX_SYNTHETIC_DAILY'
FX_SOURCE = 'tiengiang_dry_bulletins_20261129'
LOCAL = timezone(timedelta(hours=7))
EQUIVALENCE_DAYS = ('2026-01-15', '2026-02-20', '2026-05-28', '2026-09-18')
TYPES = ('daily_max_2peaks', 'tidal_peak_am', 'tidal_peak_pm', 'at_07h')


def database_ready():
    if not (OWNER_DSN and APP_DSN):
        return False
    try:
        import psycopg
        with psycopg.connect(OWNER_DSN, connect_timeout=3) as conn:
            name = conn.execute('SELECT current_database()').fetchone()[0]
            view = conn.execute("SELECT to_regclass('dss_reference.v_daily_anchor_v4')").fetchone()[0]
        return name == 'dongthap_gis_acc'
    except Exception:  # noqa: BLE001 - any failure means "no database", the tests are skipped
        return False


READY = database_ready()


def owner():
    import psycopg
    return psycopg.connect(OWNER_DSN, autocommit=False)


def strip(frame):
    """Frame without the parts that name the source; everything else must be identical."""
    return {k: v for k, v in frame.items() if k not in ('data_source', 'location_file')}


@unittest.skipUnless(READY, 'acceptance cluster not configured (ACC_DB_DSN / ACC_APP_DSN)')
class AcceptanceEnvironment(unittest.TestCase):
    datasets = OBS_DATASETS

    def setUp(self):
        environment = {k: v for k, v in os.environ.items()
                       if not k.startswith(('WEBGIS_DAILY', 'WEBGIS_ACC', 'WEBGIS_PEAK', 'WEBGIS_STATION_LOCATION'))}
        environment.update(WEBGIS_RESEARCH_MODE='snapshot', WEBGIS_STATION_LOCATION_FILE=str(V5),
                           WEBGIS_PEAK_EVENT_DIR=str(PEAK_DIR), WEBGIS_ACC_DSN=APP_DSN,
                           WEBGIS_ACC_OBSERVATION_DATASETS=self.datasets)
        configured = patch.dict(os.environ, environment, clear=True)
        configured.start()
        self.addCleanup(configured.stop)
        simulation.clear_daily_caches()
        self.addCleanup(simulation.clear_daily_caches)
        self.client = TestClient(app)

    def get(self, path, source, **params):
        with patch.dict(os.environ, WEBGIS_DAILY_SOURCE=source):
            response = self.client.get(path, params=params)
        self.assertEqual(response.status_code, 200, response.text[:500])
        return response.json()

    def pg(self, day, policy='RESEARCH', observation_type='daily_max_2peaks', label_rule='LEGACY'):
        return self.get(FRAME, 'POSTGRES_ACCEPTANCE', date=day, anchor_policy=policy,
                        observation_type=observation_type, label_rule=label_rule)

    def csv(self, day, policy='RESEARCH', observation_type='daily_max_2peaks', label_rule='LEGACY'):
        return self.get(FRAME, 'CSV', date=day, anchor_policy=policy, observation_type=observation_type,
                        label_rule=label_rule)


# ------------------------------------------------------------------ synthetic fixtures
def coordinate_at(network, route_id, km):
    for line in network.lines:
        if list(line['routes']) != [route_id]:
            continue
        up, down = line['routes'][route_id]
        if min(up, down) + 0.5 < km < max(up, down) - 0.5:
            return network.point_at(line, abs(km - up))
    raise ValueError(f'no exclusive line of {route_id} at km {km}')


SYNTHETIC_LOCATIONS = {
    # station: (route, km, research_use, scope_aggregations, anchor_eligibility, quality, review_state)
    'FX_T05': ('CUA_TIEU', 5.0, 'DAILY_ANCHOR_RESEARCH', 'tidal_peak_am;tidal_peak_pm;at_07h', 'RESEARCH_IF_APPROVED',
               'APPROXIMATE', 'APPROVED'),
    'FX_T12': ('CUA_TIEU', 12.0, 'DAILY_ANCHOR_RESEARCH', 'tidal_peak_am;tidal_peak_pm;at_07h', 'RESEARCH_IF_APPROVED',
               'APPROXIMATE', 'APPROVED'),
    'FX_T20': ('CUA_TIEU', 20.0, 'DAILY_ANCHOR_RESEARCH', 'tidal_peak_am;tidal_peak_pm;at_07h', 'RESEARCH_IF_APPROVED',
               'APPROXIMATE', 'APPROVED'),
    'FX_T30': ('CUA_TIEU', 30.0, 'DAILY_ANCHOR_RESEARCH', 'tidal_peak_am;tidal_peak_pm;at_07h', 'RESEARCH_IF_APPROVED',
               'APPROXIMATE', 'APPROVED'),
    'FX_D20': ('CUA_DAI', 20.0, 'DAILY_ANCHOR_RESEARCH', 'tidal_peak_am;tidal_peak_pm;at_07h', 'RESEARCH_IF_APPROVED',
               'APPROXIMATE', 'APPROVED'),
    # period_max-only location used outside its scope, and the same coordinate with an open scope.
    'FX_PMAX': ('CUA_TIEU', 16.0, 'PERIOD_MAX_ONLY', 'period_max', 'RESEARCH_IF_APPROVED', 'APPROXIMATE', 'APPROVED'),
    'FX_PMAX_ANY': ('CUA_TIEU', 16.0, 'PERIOD_MAX_ONLY', '', 'RESEARCH_IF_APPROVED', 'APPROXIMATE', 'APPROVED'),
    # Display-only coordinate (as Cầu Trường Chính Trị): eligibility NONE.
    'FX_DISPLAY': ('CUA_TIEU', 14.0, 'DISPLAY_ONLY_UNTIL_ROUTE_CONFIRMED', 'tidal_peak_am;tidal_peak_pm;at_07h', 'NONE',
                   'APPROXIMATE', 'APPROVED'),
    # No coordinate at all.
    'FX_NOCOORD': (None, None, 'NONE', 'tidal_peak_am;tidal_peak_pm;at_07h', 'NONE', 'PENDING', 'PENDING'),
}
# FX_NOLOC has observations and no location row.
SYNTHETIC_DAYS = {
    '2030-01-01': {'FX_T12': 100.0},
    '2030-01-02': {'FX_T12': 100.0, 'FX_T20': 200.0, 'FX_PMAX': 900.0, 'FX_PMAX_ANY': 900.0, 'FX_DISPLAY': 700.0,
                   'FX_NOCOORD': 650.0, 'FX_NOLOC': 600.0},
    '2030-01-03': {'FX_T05': 400.0, 'FX_T12': 300.0, 'FX_T20': 200.0, 'FX_T30': 50.0},
    '2030-01-04': {'FX_T05': 400.0, 'FX_T30': 50.0},
    '2030-01-05': {'FX_T12': 100.0, 'FX_D20': 300.0},
}


@unittest.skipUnless(READY, 'acceptance cluster not configured')
class SyntheticFixtureMixin:
    @classmethod
    def setUpClass(cls):
        network = da.RouteNetwork.from_dir(ROOT / 'data/spatial/river_network/routes_v1')
        cls.network = network
        with owner() as conn:
            cur = conn.cursor()
            cls._cleanup(cur)
            digest = hashlib.sha256(FX.encode()).hexdigest()
            cur.execute("""INSERT INTO dss_reference.dataset_version(dataset_code, source_kind, path, sha256, row_count,
                           frozen, note) VALUES (%s, 'EC_UNIFIED', 'tests/test_db_daily_acceptance.py', %s, 0, false,
                           'SYNTHETIC TEST FIXTURE, not observations') RETURNING dataset_version_id""", (FX, digest))
            dv = cur.fetchone()[0]
            ids = {}
            for name in sorted(set(SYNTHETIC_LOCATIONS) | {'FX_NOLOC'}):
                cur.execute("INSERT INTO dss_reference.station(canonical_station, identity_basis, note) VALUES "
                            "(%s, 'TEST_FIXTURE', 'synthetic') RETURNING station_id", (name,))
                ids[name] = cur.fetchone()[0]
            cur.execute("""INSERT INTO dss_reference.river_network_version(network_code, source_path, sha256,
                           n_segments, note) VALUES ('TESTFX_NET', 'synthetic', %s, 0, 'synthetic')
                           ON CONFLICT (network_code) DO NOTHING""", (digest,))
            cur.execute("SELECT network_version_id FROM dss_reference.river_network_version "
                        "WHERE network_code='TESTFX_NET'")
            net = cur.fetchone()[0]
            for name, (route, km, use, aggs, eligibility, quality, review) in SYNTHETIC_LOCATIONS.items():
                lon, lat = coordinate_at(network, route, km) if route else (None, None)
                cur.execute("""INSERT INTO dss_reference.station_location(location_id, version, station_id,
                               scope_source_ids, scope_aggregations, geom, location_kind, coordinate_quality,
                               uncertainty_m, review_state, link_status, anchor_eligibility, dataset_version_id,
                               content_sha256, research_use, route_condition, display_allowed)
                               VALUES (%s, 1, %s, %s, %s, CASE WHEN %s::float8 IS NULL THEN NULL ELSE
                                       ST_SetSRID(ST_MakePoint(%s::float8, %s::float8), 4326) END,
                                       'SYNTHETIC', %s, 500, %s, %s, %s, %s, %s, %s, %s, true)""",
                            (f'TESTFX_{name}', ids[name], [FX_SOURCE], [a for a in aggs.split(';') if a],
                             lat, lon, lat, quality, review, 'PROVISIONAL' if route else 'UNVERIFIED', eligibility,
                             dv, hashlib.sha256(name.encode()).hexdigest(), use, route))
                if route:
                    cur.execute("""INSERT INTO dss_reference.station_river_association(location_id, location_version,
                                   station_id, network_version_id, resolved_route_code, connectivity_status,
                                   route_review_status, evidence) VALUES (%s, 1, %s, %s, %s, 'ON_ROUTE_MAIN',
                                   'NOT_REVIEWED', 'synthetic fixture')""",
                                (f'TESTFX_{name}', ids[name], net, route))
            row = 2
            for day, values in SYNTHETIC_DAYS.items():
                for name, ec in values.items():
                    for aggregation, clock, factor in (('tidal_peak_am', '03:00', 0.6), ('tidal_peak_pm', '15:00', 1.0),
                                                       ('at_07h', '07:00', 0.5)):
                        value = ec * factor
                        stamp = datetime.fromisoformat(f'{day}T{clock}').replace(tzinfo=LOCAL)
                        cur.execute("""INSERT INTO dss_reference.station_observation(dataset_version_id, source_file,
                                       source_row, source_id, source_station_code, station_id, unified_station,
                                       original_parameter, original_value, original_value_status, original_unit,
                                       ec_ms_m, conversion_rule, conversion_factor, is_converted, aggregation_type,
                                       observation_time, observation_date, time_precision, available_at_status)
                                       VALUES (%s, 'synthetic/fixture.csv', %s, %s, %s, %s, %s, 'salinity', %s,
                                       'SOURCE_ROW', 'g/L', %s, 'EC_MS_M = SALINITY / 0.0064', 0.0064, true, %s,
                                       %s, %s, 'local_clock_utc7', 'unknown')""",
                                    (dv, row, FX_SOURCE, name, ids[name], name, round(value * 0.0064, 10), value,
                                     aggregation, stamp, day))
                        row += 1
            conn.commit()

    @classmethod
    def tearDownClass(cls):
        with owner() as conn:
            cls._cleanup(conn.cursor())
            conn.commit()

    @staticmethod
    def _cleanup(cur):
        cur.execute("DELETE FROM dss_reference.station_river_association WHERE location_id LIKE 'TESTFX_%'")
        cur.execute("DELETE FROM dss_reference.station_location WHERE location_id LIKE 'TESTFX_%'")
        cur.execute("""DELETE FROM dss_reference.station_observation WHERE dataset_version_id IN
                       (SELECT dataset_version_id FROM dss_reference.dataset_version WHERE dataset_code=%s)""", (FX,))
        cur.execute("DELETE FROM dss_reference.dataset_version WHERE dataset_code=%s", (FX,))
        cur.execute("DELETE FROM dss_reference.river_network_version WHERE network_code='TESTFX_NET'")
        cur.execute("DELETE FROM dss_reference.station WHERE canonical_station LIKE 'FX\\_%'")


class SyntheticCaseTests(SyntheticFixtureMixin, AcceptanceEnvironment):
    datasets = FX

    def route(self, frame, route_id):
        return next(r for r in frame['routes'] if r['route_id'] == route_id)

    def on_route(self, frame, route_id):
        return [s['properties'] for s in frame['strict_segments'] if route_id in s['properties']['route_ids']]

    def observations(self, frame):
        return {o['station']: o for o in frame['daily_station_observations']}

    def test_frame_states_postgres_source(self):
        frame = self.pg('2030-01-02')
        source = frame['data_source']
        self.assertEqual(source['kind'], 'POSTGRES_ACCEPTANCE')
        self.assertEqual(source['database']['name'], 'dongthap_gis_acc')
        self.assertEqual(source['database']['port'], 55432)
        self.assertEqual([d['dataset_code'] for d in source['observations']['dataset_versions']], [FX])
        self.assertIn('location_dataset_codes', source['locations'])
        self.assertEqual(frame['label_rule'], 'LEGACY')

    def test_one_anchor_gives_no_value(self):
        frame = self.pg('2030-01-01')
        self.assertEqual(self.route(frame, 'CUA_TIEU')['n_anchors'], 1)
        self.assertFalse([p for p in self.on_route(frame, 'CUA_TIEU') if p['ec_mS_m'] is not None])

    def test_two_anchors_interpolate_between_them_only(self):
        frame = self.pg('2030-01-02')
        route = self.route(frame, 'CUA_TIEU')
        self.assertEqual([a['station'] for a in route['anchors']], ['FX_T12', 'FX_T20'])
        self.assertAlmostEqual(route['anchors'][0]['chainage_km'], 12.0, delta=0.05)
        values = [p for p in self.on_route(frame, 'CUA_TIEU') if p['status'] == 'INTERPOLATED']
        self.assertTrue(values)
        for props in values:
            self.assertTrue(100.0 <= props['ec_mS_m'] <= 200.0)
            self.assertEqual((props['left_anchor']['station'], props['right_anchor']['station']), ('FX_T12', 'FX_T20'))

    def test_many_anchors(self):
        route = self.route(self.pg('2030-01-03'), 'CUA_TIEU')
        self.assertEqual([a['station'] for a in route['anchors']], ['FX_T05', 'FX_T12', 'FX_T20', 'FX_T30'])
        self.assertTrue(all(s <= 20.0 for s in route['anchor_spacing_km']))
        statuses = {p['status'] for p in self.on_route(self.pg('2030-01-03'), 'CUA_TIEU')}
        self.assertNotIn('INSUFFICIENT_SPATIAL_SUPPORT', statuses)
        self.assertIn('INTERPOLATED', statuses)

    def test_adjacent_anchors_more_than_20_km_apart_have_no_ec(self):
        frame = self.pg('2030-01-04')
        route = self.route(frame, 'CUA_TIEU')
        self.assertGreater(route['anchor_spacing_km'][0], 20.0)
        pieces = self.on_route(frame, 'CUA_TIEU')
        self.assertFalse([p for p in pieces if p['ec_mS_m'] is not None])
        self.assertIn('INSUFFICIENT_SPATIAL_SUPPORT', {p['status'] for p in pieces})

    def test_anchors_on_different_distributaries_are_never_interpolated(self):
        frame = self.pg('2030-01-05')
        self.assertEqual(self.route(frame, 'CUA_TIEU')['n_anchors'], 1)
        self.assertEqual(self.route(frame, 'CUA_DAI')['n_anchors'], 1)
        self.assertFalse([s for s in frame['strict_segments'] if s['properties']['ec_mS_m'] is not None])

    def test_out_of_scope_display_only_and_missing_coordinates_never_anchor(self):
        observed = self.observations(self.pg('2030-01-02'))
        self.assertEqual(observed['FX_PMAX']['anchor_exclusion_reason'], 'OUT_OF_LOCATION_SCOPE')
        self.assertEqual(observed['FX_PMAX_ANY']['anchor_exclusion_reason'], 'NOT_ELIGIBLE_FOR_POLICY')
        self.assertEqual(observed['FX_DISPLAY']['anchor_exclusion_reason'], 'NOT_ELIGIBLE_FOR_POLICY')
        self.assertEqual(observed['FX_NOCOORD']['anchor_exclusion_reason'], 'NOT_ELIGIBLE_FOR_POLICY')
        self.assertEqual(observed['FX_NOLOC']['anchor_exclusion_reason'], 'NO_LOCATION_RECORD')
        for name in ('FX_PMAX', 'FX_PMAX_ANY', 'FX_DISPLAY', 'FX_NOCOORD', 'FX_NOLOC'):
            self.assertFalse(observed[name]['is_anchor'], name)

    def test_sql_anchor_view_uses_research_use_and_resolved_route(self):
        import psycopg
        with psycopg.connect(APP_DSN) as conn:
            rows = conn.execute("""SELECT policy, canonical_station, resolved_route_code, value_ec_ms_m
                                   FROM dss_reference.v_daily_anchor_v4
                                   WHERE observation_date='2030-01-02' AND value_type='daily_max_2peaks'
                                   ORDER BY 1, 2""").fetchall()
            reasons = dict(conn.execute("""SELECT canonical_station, daily_exclusion_reason
                                           FROM dss_reference.v_daily_anchor_location_v4
                                           WHERE canonical_station LIKE 'FX%%'""").fetchall())
        self.assertEqual(rows, [('RESEARCH', 'FX_T12', 'CUA_TIEU', 100.0), ('RESEARCH', 'FX_T20', 'CUA_TIEU', 200.0)])
        self.assertEqual(reasons['FX_PMAX_ANY'], 'RESEARCH_USE_PERIOD_MAX_ONLY')
        self.assertEqual(reasons['FX_DISPLAY'], 'ANCHOR_ELIGIBILITY_NONE')
        self.assertEqual(reasons['FX_NOCOORD'], 'LOCATION_WITHOUT_COORDINATE')
        response = self.client.get('/api/v1/acceptance/daily-anchors',
                                   params=dict(date='2030-01-02', type='daily_max_2peaks', policy='RESEARCH'))
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual([f['properties']['canonical_station'] for f in response.json()['features']],
                         ['FX_T12', 'FX_T20'])

    def test_view_never_returns_monthly_samples_or_period_max(self):
        import psycopg
        with psycopg.connect(APP_DSN) as conn:
            types = {r[0] for r in conn.execute("SELECT DISTINCT value_type FROM dss_reference.v_daily_anchor_v4")}
        self.assertTrue(types <= {'at_07h', 'tidal_peak_am', 'tidal_peak_pm', 'daily_max_2peaks'})


# ------------------------------------------------------------------ real (loaded) data
@unittest.skipUnless(REAL, 'real or test-loaded daily rows not present (ACC_EXPECT_DAILY_DATA=1)')
class RealDataTests(AcceptanceEnvironment):
    def test_no_strict_anchor_with_real_v4_metadata(self):
        body = self.get(DATES, 'POSTGRES_ACCEPTANCE', anchor_policy='STRICT')
        self.assertTrue(body['items'])
        self.assertEqual(max(body['anchor_counts'].values()), 0)
        import psycopg
        with psycopg.connect(APP_DSN) as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM dss_reference.v_daily_anchor_location_v4 "
                                          "WHERE daily_strict_ok").fetchone()[0], 0)

    def test_rejected_locations_never_anchor_and_ctct_only_in_research(self):
        """v5: Hoa Dinh (REJECTED) and Tra Vinh (DISPLAY_ONLY) never anchor; Cau Truong Chinh Tri is a RESEARCH anchor
        on the parallel branch and never a STRICT one."""
        import psycopg
        with psycopg.connect(APP_DSN) as conn:
            rows = dict(conn.execute("""SELECT canonical_station, bool_or(daily_research_ok)
                                        FROM dss_reference.v_daily_anchor_location_v4
                                        WHERE canonical_station IN ('HOA_DINH', 'TRA_VINH', 'CAU_TRUONG_CHINH_TRI')
                                        GROUP BY 1""").fetchall())
            strict = conn.execute("""SELECT count(*) FROM dss_reference.v_daily_anchor_location_v4
                                     WHERE canonical_station = 'CAU_TRUONG_CHINH_TRI' AND daily_strict_ok""").fetchone()[0]
            days = [r[0] for r in conn.execute("""SELECT DISTINCT observation_date::text FROM dss_reference.v_observation_analysis
                     WHERE canonical_station IN ('HOA_DINH', 'CAU_TRUONG_CHINH_TRI') AND aggregation_type='tidal_peak_pm'
                     ORDER BY 1 LIMIT 12""")]
        self.assertFalse(rows.get('HOA_DINH'))
        self.assertFalse(rows.get('TRA_VINH'))
        self.assertTrue(rows.get('CAU_TRUONG_CHINH_TRI'))
        self.assertEqual(strict, 0)
        self.assertTrue(days)
        for day in days:
            for policy in ('STRICT', 'RESEARCH'):
                observed = {o['station']: o for o in self.pg(day, policy)['daily_station_observations']}
                if 'HOA_DINH' in observed:
                    self.assertFalse(observed['HOA_DINH']['is_anchor'], (day, policy))
                if policy == 'STRICT' and 'CAU_TRUONG_CHINH_TRI' in observed:
                    self.assertFalse(observed['CAU_TRUONG_CHINH_TRI']['is_anchor'], day)

    def test_insert_into_frozen_dataset_is_rejected(self):
        import psycopg
        code = OBS_DATASETS.split(',')[0]
        with owner() as conn:
            with self.assertRaises(psycopg.Error) as caught:
                conn.execute("""INSERT INTO dss_reference.station_observation(dataset_version_id, source_file, source_row,
                    source_id, source_station_code, station_id, unified_station, original_parameter, original_value,
                    original_value_status, original_unit, ec_ms_m, conversion_rule, conversion_factor, is_converted,
                    aggregation_type, observation_date, time_precision, available_at_status)
                    SELECT dataset_version_id, source_file, source_row + 1000000, source_id, source_station_code,
                    station_id, unified_station, original_parameter, original_value, original_value_status,
                    original_unit, ec_ms_m, conversion_rule, conversion_factor, is_converted, aggregation_type,
                    observation_date, 'date_only', 'unknown' FROM dss_reference.station_observation
                    WHERE dataset_version_id=(SELECT dataset_version_id FROM dss_reference.dataset_version
                    WHERE dataset_code=%s AND frozen) LIMIT 1""", (code,))
            conn.rollback()
        self.assertIn('frozen', str(caught.exception).lower())

    def test_republished_peak_counted_once_and_missing_peak_gives_no_value(self):
        frame = self.pg('2026-01-15', label_rule='CORRECTED')
        self.assertEqual(frame['label_rule'], 'CORRECTED')
        self.assertEqual(frame['data_source']['labels']['dataset_versions'][0]['dataset_code'],
                         'EC_PEAK_EVENTS_20261201')
        observed = {o['station']: o for o in frame['daily_station_observations']}
        self.assertEqual(observed['LONG_HAI']['ec_mS_m'], 1562.5)
        self.assertEqual(observed['LONG_HAI']['value_count'], 2)
        self.assertGreater(observed['LONG_HAI']['n_appearances'], 2)
        self.assertNotIn('VAM_KENH', observed)
        self.assertIn('VAM_KENH', {o['station'] for o in self.pg('2026-01-15')['daily_station_observations']})

    def test_equivalence_legacy_postgres_equals_csv(self):
        compared, differences = 0, []
        for day in EQUIVALENCE_DAYS:
            for policy in ('STRICT', 'RESEARCH'):
                for observation_type in TYPES:
                    pg, csv_frame = self.pg(day, policy, observation_type), self.csv(day, policy, observation_type)
                    compared += 1
                    if strip(pg) != strip(csv_frame):
                        differences.append(dict(day=day, policy=policy, type=observation_type,
                                                keys=sorted(k for k in strip(pg) if strip(pg)[k] != strip(csv_frame).get(k))))
                    self.assertEqual(pg['data_source']['kind'], 'POSTGRES_ACCEPTANCE')
                    self.assertEqual(csv_frame['data_source']['kind'], 'CSV')
        self._evidence('equivalence_legacy.json', dict(frames_compared=compared, differences=differences,
                                                       days=EQUIVALENCE_DAYS, types=TYPES,
                                                       observation_datasets=OBS_DATASETS))
        self.assertEqual(differences, [])

    def test_equivalence_of_every_day_anchor_counts(self):
        """daily-dates over the whole series: same days, same anchor and station counts in both sources."""
        out, differences = {}, []
        for policy in ('STRICT', 'RESEARCH'):
            for observation_type in TYPES:
                for rule in ('LEGACY', 'CORRECTED') if observation_type == 'daily_max_2peaks' else ('LEGACY',):
                    params = dict(anchor_policy=policy, observation_type=observation_type, label_rule=rule)
                    pg = strip(self.get(DATES, 'POSTGRES_ACCEPTANCE', **params))
                    csv_body = strip(self.get(DATES, 'CSV', **params))
                    key = f'{policy}/{observation_type}/{rule}'
                    out[key] = dict(days=len(pg['items']), days_with_2plus_anchors=sum(
                        v >= 2 for v in pg['anchor_counts'].values()), equal=pg == csv_body)
                    if pg != csv_body:
                        differences.append(key)
        self._evidence('equivalence_daily_dates.json', dict(combinations=out, differences=differences))
        self.assertEqual(differences, [])

    def test_equivalence_corrected_postgres_equals_csv_labels(self):
        with (PEAK_DIR / 'daily_peak_corrected.csv').open(encoding='utf-8-sig', newline='') as stream:
            complete = {(r['date'], r['station']): float(r['ec_max_first_published'])
                        for r in csv.DictReader(stream) if r['status'] == 'COMPLETE'}
        compared, differences, values_checked = 0, [], 0
        for day in EQUIVALENCE_DAYS:
            for policy in ('STRICT', 'RESEARCH'):
                pg, csv_frame = self.pg(day, policy, label_rule='CORRECTED'), self.csv(day, policy, label_rule='CORRECTED')
                compared += 1
                if strip(pg) != strip(csv_frame):
                    differences.append(dict(day=day, policy=policy))
                for record in pg['daily_station_observations']:
                    self.assertEqual(record['ec_mS_m'], complete[(day, record['station'])])
                    values_checked += 1
                self.assertEqual({s for d, s in complete if d == day},
                                 {o['station'] for o in pg['daily_station_observations']})
        self._evidence('equivalence_corrected.json', dict(frames_compared=compared, differences=differences,
                                                          station_values_checked_against_csv=values_checked))
        self.assertEqual(differences, [])

    def _evidence(self, name, payload):
        if os.environ.get('ACC_WRITE_EVIDENCE') == '1':
            (EVIDENCE / name).write_text(json.dumps(payload, indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    unittest.main()
