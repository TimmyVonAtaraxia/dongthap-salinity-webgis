"""Live PostgreSQL/PostGIS warehouse, RLS, parity, and export audit tests.

Skips cleanly if PostgreSQL is unreachable or migration 54 has not been applied.
"""
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from dotenv import dotenv_values
import psycopg
from psycopg.rows import dict_row

from backend.repositories import workspace as ws_store
from backend.services import station_page

ROOT = Path(__file__).resolve().parents[1]


def _pg_env() -> dict[str, str]:
    file_env = {k: str(v) for k, v in dotenv_values(ROOT / '.env').items() if v is not None} if (ROOT / '.env').is_file() else {}
    return {**file_env, **os.environ}


def _reader_connect(env: dict[str, str]):
    return psycopg.connect(
        host=env.get('PGHOST', '127.0.0.1'),
        port=env.get('PGPORT', '5432'),
        dbname=env.get('PGDATABASE', 'dongthap_gis'),
        user=env.get('WEBGIS_DB_USER', 'webgis_reader'),
        password=env.get('WEBGIS_DB_PASSWORD'),
        connect_timeout=3,
        row_factory=dict_row,
    )


def _admin_connect(env: dict[str, str]):
    kwargs = dict(
        host=env.get('PGHOST', '127.0.0.1'),
        port=env.get('PGPORT', '5432'),
        dbname=env.get('PGDATABASE', 'dongthap_gis'),
        user=env.get('PGUSER', 'postgres'),
        connect_timeout=3,
        row_factory=dict_row,
    )
    if env.get('PGPASSWORD') is not None:
        kwargs['password'] = env['PGPASSWORD']
    return psycopg.connect(**kwargs)


class SalinityWarehousePgTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.env = _pg_env()
        try:
            with _reader_connect(cls.env) as conn:
                exists = conn.execute("SELECT to_regclass('dss_reference.salinity_daily_obs') IS NOT NULL AS ok").fetchone()['ok']
                if not exists:
                    raise unittest.SkipTest('Migration 54_salinity_warehouse_rls_audit has not been applied.')
        except psycopg.Error as exc:
            raise unittest.SkipTest(f'PostgreSQL unavailable: {type(exc).__name__}')

    def test_populated_row_counts(self):
        with _reader_connect(self.env) as conn:
            # 102 communes + the province from TLQ (26/09) + the GADM province outline (14/12): two sources, never loaded twice
            levels = {r['admin_level']: r['n'] for r in conn.execute("SELECT admin_level, count(*) AS n FROM public.admin_boundary GROUP BY 1")}
            self.assertEqual(levels, {'COMMUNE': 102, 'PROVINCE': 2})
            self.assertEqual(conn.execute("SELECT count(*) - count(DISTINCT boundary_code) AS n FROM public.admin_boundary").fetchone()['n'], 0)
            # 27 Tiền Giang headworks (14/12) + 15 Đồng Tháp gates (26/09)
            self.assertEqual(conn.execute("SELECT count(*) AS n FROM public.irrigation_gate").fetchone()['n'], 42)
            self.assertEqual(conn.execute("SELECT count(*) - count(DISTINCT gate_code) AS n FROM public.irrigation_gate").fetchone()['n'], 0)
            self.assertEqual(conn.execute("SELECT count(*) AS n FROM public.salinity_station").fetchone()['n'], 125)
            self.assertGreater(conn.execute("SELECT count(*) AS n FROM public.salinity_observation").fetchone()['n'], 11000)
            self.assertGreater(conn.execute("SELECT count(*) AS n FROM dss_reference.salinity_daily_forecast").fetchone()['n'], 5000)
            self.assertEqual(conn.execute("SELECT count(*) AS n FROM dss_reference.tide_daily_fes").fetchone()['n'], 14244)
            conn.execute("SELECT set_config('webgis.access_scope', 'INTERNAL', true)")
            self.assertGreater(conn.execute("SELECT count(*) AS n FROM dss_reference.salinity_daily_obs").fetchone()['n'], 48000)

    def test_rls_enforces_public_vs_internal_on_webgis_reader(self):
        with _reader_connect(self.env) as conn:
            conn.read_only = False
            # Default/unset scope hides INTERNAL rows
            self.assertEqual(
                conn.execute("SELECT count(*) AS n FROM dss_reference.salinity_daily_obs WHERE rights_class = 'INTERNAL'").fetchone()['n'],
                0,
            )
            # Explicit PUBLIC scope hides INTERNAL rows
            conn.execute("SELECT set_config('webgis.access_scope', 'PUBLIC', true)")
            self.assertEqual(
                conn.execute("SELECT count(*) AS n FROM dss_reference.salinity_daily_obs WHERE rights_class = 'INTERNAL'").fetchone()['n'],
                0,
            )
            # Explicit INTERNAL scope exposes INTERNAL rows
            conn.execute("SELECT set_config('webgis.access_scope', 'INTERNAL', true)")
            internal_cnt = conn.execute(
                "SELECT count(*) AS n FROM dss_reference.salinity_daily_obs WHERE rights_class = 'INTERNAL'"
            ).fetchone()['n']
            self.assertGreater(internal_cnt, 0)
            # Reader remains strictly read-only
            for sql in (
                "INSERT INTO dss_reference.salinity_daily_obs(station_id,obs_date,statistic,source_dataset,rights_class) VALUES ('X','2026-01-01','at_07h','X','PUBLIC')",
                "DELETE FROM dss_reference.salinity_daily_obs WHERE false",
            ):
                with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                    with conn.transaction():
                        conn.execute(sql)

    def test_postgis_gates_and_candidate_stations(self):
        with patch.dict(os.environ, self.env):
            gates = ws_store.database_gates()
            self.assertEqual(gates['source'], 'POSTGRESQL')
            by_source = {}
            for item in gates['items']:
                by_source[item['source_code']] = by_source.get(item['source_code'], 0) + 1
            self.assertEqual(by_source, {'TIENGIANG_HEADWORKS_27': 27, 'SLICEGATE_DONGTHAPMOI_2026': 15})
            self.assertEqual(len({item['gate_code'] for item in gates['items']}), len(gates['items']))
            candidates = ws_store.candidate_stations('GATE_TG_001', radius_km=50)
            self.assertEqual(candidates['gate_code'], 'GATE_TG_001')

    def test_station_page_postgres_vs_snapshot_parity_and_rls(self):
        # Verify continuous dataset matches identically across snapshot vs postgres modes
        pg_env = dict(self.env, WEBGIS_RESEARCH_MODE='postgres')
        pg_env.pop('WEBGIS_EC_LIVE_FILE', None)
        pg_env.pop('WEBGIS_STATION_RESEARCH_DIR', None)
        with patch.dict(os.environ, pg_env, clear=True):
            pg_res = station_page.continuous_dataset('VAM_KENH', True, '2026-11-15', '2026-12-14', 'day', 'at_07h')
        snap_env = dict(self.env, WEBGIS_RESEARCH_MODE='snapshot')
        with patch.dict(os.environ, snap_env, clear=True):
            snap_res = station_page.continuous_dataset('VAM_KENH', True, '2026-11-15', '2026-12-14', 'day', 'at_07h')

        self.assertEqual(pg_res['salinity_backend'], 'POSTGRESQL_RLS')
        self.assertEqual(snap_res['salinity_backend'], 'SNAPSHOT_FILE')
        compare_keys = (
            'bucket_date', 'salinity_obs_avg_g_l', 'salinity_obs_max_g_l', 'salinity_obs_source',
            'salinity_rf_avg_g_l', 'rf_model_flag', 'tide_max_peak_cm', 'tide_range_avg_cm',
        )
        pg_rows = [{k: r[k] for k in compare_keys} for r in pg_res['rows']]
        snap_rows = [{k: r[k] for k in compare_keys} for r in snap_res['rows']]
        self.assertEqual(pg_rows, snap_rows)

        # Guest access vs staff access on a station with INTERNAL supplement readings
        with _reader_connect(self.env) as conn:
            conn.execute("SELECT set_config('webgis.access_scope', 'INTERNAL', true)")
            sample = conn.execute(
                "SELECT station_id, min(obs_date) AS d0 FROM dss_reference.salinity_daily_obs WHERE rights_class='INTERNAL' AND statistic IN ('fixed_time_07h','max_to_morning') GROUP BY station_id LIMIT 1"
            ).fetchone()
        if sample:
            sid, d0 = sample['station_id'], sample['d0'].isoformat()
            with patch.dict(os.environ, pg_env, clear=True):
                guest = station_page.continuous_dataset(sid, False, d0, d0, 'day', 'bulletin_max')
                staff = station_page.continuous_dataset(sid, True, d0, d0, 'day', 'bulletin_max')
            if staff['rows'][0]['salinity_obs_avg_g_l'] is not None:
                self.assertIsNone(guest['rows'][0]['salinity_obs_avg_g_l'])

    def test_export_audit_via_security_definer_blocks_direct_insert(self):
        with _admin_connect(self.env) as conn:
            with conn.transaction(force_rollback=True):
                conn.execute('SET LOCAL SESSION AUTHORIZATION webgis_writer')
                with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                    with conn.transaction():
                        conn.execute(
                            "INSERT INTO webgis_security.audit_log(database_actor,application_actor,table_name,action,record_id) VALUES ('x','x','x','EXPORT_CSV','x')"
                        )
                conn.execute("SELECT set_config('webgis.actor', 'TEST_AUDITOR', true)")
                conn.execute("SELECT webgis_security.record_data_access('EXPORT_CSV', 'dss_reference.salinity_daily_obs', 'VAM_KENH:2026-12-01')")
                conn.execute('RESET SESSION AUTHORIZATION')
                row = conn.execute(
                    "SELECT database_actor, application_actor, action, record_id FROM webgis_security.audit_log WHERE application_actor='TEST_AUDITOR' ORDER BY audit_id DESC LIMIT 1"
                ).fetchone()
                self.assertEqual(row['database_actor'], 'webgis_writer')
                self.assertEqual(row['action'], 'EXPORT_CSV')
                self.assertEqual(row['record_id'], 'VAM_KENH:2026-12-01')
