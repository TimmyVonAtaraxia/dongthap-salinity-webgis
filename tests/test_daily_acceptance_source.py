"""Acceptance integration: data source switch and label rule of the strict daily layer (no database needed).

Written before the implementation (TDD). Database-backed cases are in tests/test_db_daily_acceptance.py.
"""
import os
import re
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.auth.current_user import AuthenticatedUser, read_optional_user
from backend.auth.roles import Role
from backend.main import app
from backend.domain import daily_anchors as da
from backend.services import spatial_simulation as simulation

ROOT = Path(__file__).resolve().parents[1]
SQL = ROOT / 'sql'
V4 = ROOT / 'data/archive/metadata/station_location_v4_20261201/station_location_v4.csv'
PEAK_DIR = Path(__file__).resolve().parents[1] / 'data/derived/ec_peak_events_20261201'
DAY = '2026-01-15'
FRAME = '/api/v1/workspace/simulation/daily-frame'
DATES = '/api/v1/workspace/simulation/daily-dates'
# Migrations 45-48 as merged from research/db-acceptance (dc634e2); they must never be edited.
REVIEWED_45_48 = {
    '45_tide_peak_events_acc.sql', '45_tide_peak_events_acc_down.sql', '46_frozen_insert_guard_acc.sql',
    '46_frozen_insert_guard_acc_down.sql', '47_station_location_v4_acc.sql', '47_station_location_v4_acc_down.sql',
    '48_river_structure_acc.sql', '48_river_structure_acc_down.sql'}
UNREACHABLE_DSN = 'host=127.0.0.1 port=1 dbname=dongthap_gis_acc user=acc_app_reader connect_timeout=2'


class SourceEnvironment(unittest.TestCase):
    extra_env = {}

    def setUp(self):
        environment = {k: v for k, v in os.environ.items()
                       if not k.startswith(('WEBGIS_DAILY', 'WEBGIS_ACC', 'WEBGIS_PEAK', 'WEBGIS_STATION_LOCATION'))}
        environment.update(WEBGIS_RESEARCH_MODE='snapshot', WEBGIS_STATION_LOCATION_FILE=str(V4), **self.extra_env)
        configured = patch.dict(os.environ, environment, clear=True)
        configured.start()
        self.addCleanup(configured.stop)
        simulation.clear_daily_caches()
        self.addCleanup(simulation.clear_daily_caches)
        # values of the bulletin layer need internal access since 04/12: simulate a staff user (mock, not a login)
        app.dependency_overrides[read_optional_user] = lambda: AuthenticatedUser('0', 'synthetic', 'Synthetic', Role.FIELD_STAFF)
        self.addCleanup(app.dependency_overrides.pop, read_optional_user, None)
        self.client = TestClient(app)

    def frame(self, **params):
        return self.client.get(FRAME, params=dict(dict(date=DAY, anchor_policy='RESEARCH'), **params))


class RouterRegistrationTests(unittest.TestCase):
    def test_acceptance_router_is_registered(self):
        paths = set(app.openapi()['paths'])
        self.assertIn('/api/v1/acceptance/anchors', paths)
        self.assertIn('/api/v1/acceptance/daily-anchors', paths)


class CsvSourceTests(SourceEnvironment):
    def test_csv_frame_states_source_and_legacy_rule(self):
        response = self.frame()
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body['label_rule'], 'LEGACY')
        source = body['data_source']
        self.assertEqual(source['kind'], 'CSV')
        self.assertEqual(source['label_rule'], 'LEGACY')
        self.assertTrue(source['observations']['path'].endswith('ec_unified.csv'))
        self.assertRegex(source['observations']['sha256'], r'^[0-9a-f]{64}$')
        self.assertEqual(source['locations']['status'], 'LOADED')
        self.assertEqual(source['network']['route_artifact_version'], body['route_artifact']['version'])

    def test_default_rule_is_legacy_and_unchanged(self):
        default, legacy = self.frame().json(), self.frame(label_rule='LEGACY').json()
        self.assertEqual(default['strict_segments'], legacy['strict_segments'])
        self.assertEqual(default['routes'], legacy['routes'])

    def test_daily_dates_state_source(self):
        body = self.client.get(DATES, params=dict(anchor_policy='RESEARCH')).json()
        self.assertEqual(body['data_source']['kind'], 'CSV')
        self.assertEqual(body['label_rule'], 'LEGACY')

    def test_bad_label_rule_is_422(self):
        self.assertEqual(self.frame(label_rule='LATEST').status_code, 422)
        self.assertEqual(self.frame(label_rule='CORRECTED', observation_type='at_07h').status_code, 422)

    def test_corrected_without_label_files_is_explicit_503(self):
        with patch.dict(os.environ, WEBGIS_PEAK_EVENT_DIR=str(ROOT / 'no_such_peak_dir')):
            response = self.frame(label_rule='CORRECTED')
        self.assertEqual(response.status_code, 503)
        detail = response.json()['detail']
        self.assertEqual(detail['code'], 'CORRECTED_LABELS_UNAVAILABLE')
        self.assertEqual(detail['data_source'], 'CSV')

    def test_unknown_daily_source_is_503(self):
        with patch.dict(os.environ, WEBGIS_DAILY_SOURCE='SQLITE'):
            response = self.frame()
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()['detail']['code'], 'DAILY_SOURCE_INVALID')


@unittest.skipUnless(PEAK_DIR.is_dir(), 'ec_peak_events_20261201 not available')
class CsvCorrectedTests(SourceEnvironment):
    extra_env = dict(WEBGIS_PEAK_EVENT_DIR=str(PEAK_DIR))

    def test_corrected_uses_complete_first_published_labels(self):
        body = self.frame(label_rule='CORRECTED').json()
        self.assertEqual(body['label_rule'], 'CORRECTED')
        self.assertEqual(body['data_source']['labels']['kind'], 'CSV')
        observed = {o['station']: o for o in body['daily_station_observations']}
        # Vàm Kênh 15/01/2026 has only one peak in the corrected labels (INCOMPLETE): no value that day.
        self.assertNotIn('VAM_KENH', observed)
        self.assertEqual(observed['LONG_HAI']['ec_mS_m'], 1562.5)
        self.assertEqual(observed['VAM_GIONG']['ec_mS_m'], 812.5)
        self.assertEqual(observed['LONG_HAI']['label_rule'], 'CORRECTED')
        self.assertTrue(observed['LONG_HAI']['is_anchor'])
        legacy = {o['station']: o for o in self.frame().json()['daily_station_observations']}
        self.assertIn('VAM_KENH', legacy)


class PostgresSourceWithoutDatabaseTests(SourceEnvironment):
    extra_env = dict(WEBGIS_DAILY_SOURCE='POSTGRES_ACCEPTANCE')

    def assert_explicit(self, response, code):
        self.assertEqual(response.status_code, 503, response.text)
        body = response.json()
        self.assertNotIn('strict_segments', body)
        self.assertNotIn('items', body)
        self.assertEqual(body['detail']['code'], code)
        self.assertEqual(body['detail']['data_source'], 'POSTGRES_ACCEPTANCE')
        self.assertEqual(body['detail']['fallback'], 'NONE')

    def test_missing_dsn_is_explicit_error(self):
        self.assert_explicit(self.frame(), 'ACCEPTANCE_DB_NOT_CONFIGURED')

    def test_unreachable_database_is_explicit_error_without_csv_fallback(self):
        with patch.dict(os.environ, WEBGIS_ACC_DSN=UNREACHABLE_DSN):
            self.assert_explicit(self.frame(), 'ACCEPTANCE_DB_UNAVAILABLE')
            self.assert_explicit(self.client.get(DATES, params=dict(anchor_policy='RESEARCH')),
                                 'ACCEPTANCE_DB_UNAVAILABLE')
            self.assert_explicit(self.frame(label_rule='CORRECTED'), 'ACCEPTANCE_DB_UNAVAILABLE')


class CorrectedValuesTests(unittest.TestCase):
    LABELS = [
        dict(station='A', label_date='2026-01-15', status='COMPLETE', value_ec_ms_m=100.0, n_events=2,
             event_ids=['e1', 'e2'], peak_times=['03:00', '15:00'], source_ids=['src'], n_appearances=5),
        dict(station='B', label_date='2026-01-15', status='INCOMPLETE', value_ec_ms_m=None, n_events=1,
             event_ids=['e3'], peak_times=['04:00'], source_ids=['src'], n_appearances=1),
    ]

    def test_only_complete_labels_get_a_value(self):
        values = da.corrected_station_values(self.LABELS, 'labels.csv')
        self.assertEqual(set(values['2026-01-15']), {'A'})
        record = values['2026-01-15']['A']
        self.assertEqual(record['ec_mS_m'], 100.0)
        self.assertEqual(record['observation_type'], 'daily_max_2peaks')
        self.assertEqual(record['label_rule'], 'CORRECTED')
        # Republished peaks: five bulletin appearances, still two events in the label.
        self.assertEqual(record['value_count'], 2)
        self.assertEqual(record['n_appearances'], 5)
        self.assertEqual({(r['source_id'], r['aggregation']) for r in record['source_rows']},
                         {('src', 'tidal_peak_am'), ('src', 'tidal_peak_pm')})
        self.assertTrue(all(r['ec_mS_m'] is None for r in record['source_rows']))

    def test_label_rules(self):
        self.assertEqual(da.LABEL_RULES, ('LEGACY', 'CORRECTED'))


class LocationMappingTests(unittest.TestCase):
    BASE = dict(location_id='L1', location_version=1, canonical_station='S', scope_source_ids=['a', 'b'],
                scope_station_ids=[], scope_aggregations=['tidal_peak_am', 'tidal_peak_pm'], lat=10.1, lon=106.2,
                location_kind='GATE', coordinate_quality='APPROXIMATE', uncertainty_m=500, uncertainty_basis='x',
                review_state='APPROVED', link_status='PROVISIONAL', link_evidence='e',
                anchor_eligibility='RESEARCH_IF_APPROVED', evidence='ev', reason='r', constraints='c', supersedes=[],
                research_use='DAILY_ANCHOR_RESEARCH', daily_strict_ok=False, daily_research_ok=True,
                daily_exclusion_reason=None, resolved_route_code='CUA_TIEU', location_dataset_code='LOC')

    def map(self, **changes):
        from backend.repositories import acceptance as repo
        return repo.location_row_from_db(dict(self.BASE, **changes))

    def test_db_row_has_the_csv_contract_shape(self):
        row = self.map()
        for column in da.CONTRACT_COLUMNS:
            self.assertIn(column, row)
        self.assertEqual(row['review_state'], 'OWNER_APPROVED')
        self.assertEqual(row['scope_source_ids'], 'a;b')
        self.assertEqual(row['scope_station_ids'], '')
        self.assertEqual(row['uncertainty_m'], '500')
        self.assertEqual(row['coordinate'], [106.2, 10.1])
        self.assertEqual(da.location_policy_tier(row), 'RESEARCH')

    def test_vocabulary_round_trip(self):
        self.assertEqual(self.map(link_status='UNVERIFIED')['link_status'], 'NONE')
        self.assertEqual(self.map(review_state='PENDING')['review_state'], 'NOT_PROPOSED')
        self.assertEqual(self.map(uncertainty_m=None)['uncertainty_m'], '')
        self.assertIsNone(self.map(lat=None, lon=None)['coordinate'])

    def test_non_daily_research_use_cannot_anchor(self):
        row = self.map(research_use='PERIOD_MAX_ONLY', daily_research_ok=False,
                       daily_exclusion_reason='RESEARCH_USE_PERIOD_MAX_ONLY')
        self.assertEqual(row['anchor_eligibility'], 'NONE')
        self.assertEqual(row['daily_use_blocked'], 'RESEARCH_USE_PERIOD_MAX_ONLY')
        self.assertIsNone(da.location_policy_tier(row))


class Migration49FileTests(unittest.TestCase):
    def test_guard_down_file_and_grants(self):
        for name in ('49_daily_anchor_v4_acc.sql', '49_daily_anchor_v4_acc_down.sql'):
            text = (SQL / name).read_text(encoding='utf-8')
            self.assertIn("current_database() <> 'dongthap_gis_acc'", text, name)
            self.assertNotRegex(text, r'(?i)grant[^;]*webgis_writer', name)
            self.assertNotRegex(text, r'(?i)(insert\s+into|update\s+\w|delete\s+from|alter\s+table|drop\s+table)', name)
        text = (SQL / '49_daily_anchor_v4_acc.sql').read_text(encoding='utf-8')
        for privilege, role in re.findall(r'(?is)\bgrant\s+(.*?)\s+on\s+.*?\s+to\s+(\w+)', text):
            self.assertEqual((privilege.strip().upper(), role.lower()), ('SELECT', 'webgis_reader'))
        for view in ('v_daily_anchor_location_v4', 'v_daily_anchor_v4', 'v_daily_peak_label_sources_v4',
                     'v_acceptance_source_versions'):
            self.assertIn(f'CREATE VIEW dss_reference.{view}', text)
            self.assertIn(view, (SQL / '49_daily_anchor_v4_acc_down.sql').read_text(encoding='utf-8'))
        self.assertIn('resolved_route_code', text)
        self.assertIn("research_use = 'DAILY_ANCHOR_RESEARCH'", text)

    def test_migrations_41_to_48_are_not_modified(self):
        import subprocess

        def git(*args):
            return subprocess.run(['git', *args], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
        for name in sorted(REVIEWED_45_48):
            # hash-object applies the same clean filter (line endings) as the commit, so this compares content.
            self.assertEqual(git('rev-parse', f'dc634e2:sql/{name}'), git('hash-object', f'sql/{name}'), name)


if __name__ == '__main__':
    unittest.main()
