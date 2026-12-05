"""Verify migration 51 (schema meteo_etl): objects, seed stations, triggers, and role privileges."""
import hashlib
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from run_webgis import load_local_env

VERSION = '51_meteo_daily_etl'
FORWARD = ROOT / 'sql/51_meteo_daily_etl.sql'

EXPECTED_TABLES = {
    'meteo_station',
    'etl_run',
    'daily_observed',
    'daily_forecast_snapshot',
    'daily_feature_mart',
}
EXPECTED_VIEWS = {
    'v_daily_observed_best',
    'v_etl_freshness',
}


def main():
    load_local_env()
    import psycopg

    expected_sha = hashlib.sha256(FORWARD.read_bytes()).hexdigest()
    checks = []

    with psycopg.connect(
        host=os.getenv('PGHOST', '127.0.0.1'),
        port=os.getenv('PGPORT', '5432'),
        dbname=os.getenv('PGDATABASE', 'dongthap_gis'),
        user=os.getenv('PGUSER', 'postgres'),
        connect_timeout=5,
        options='-c statement_timeout=15000',
    ) as conn:
        # 1. Migration checksum recorded
        rec = conn.execute(
            'SELECT sha256 FROM dss_reference.schema_migrations WHERE version = %s',
            (VERSION,),
        ).fetchone()
        checks.append((rec is not None and rec[0] == expected_sha, 'schema_migrations checksum', str(rec[0] if rec else None)[:16]))

        # 2. Tables & views
        objs = conn.execute(
            """SELECT table_name, table_type FROM information_schema.tables
               WHERE table_schema = 'meteo_etl' ORDER BY table_name"""
        ).fetchall()
        found_tables = {name for name, typ in objs if typ == 'BASE TABLE'}
        found_views = {name for name, typ in objs if typ == 'VIEW'}
        checks.append((found_tables == EXPECTED_TABLES, '5 base tables exist', sorted(found_tables)))
        checks.append((found_views == EXPECTED_VIEWS, '2 views exist', sorted(found_views)))

        # 3. Seed stations
        st_count, geom_count = conn.execute(
            'SELECT count(*), count(geom) FROM meteo_etl.meteo_station WHERE is_active'
        ).fetchone()
        checks.append((st_count == 9 and geom_count == 9, '9 active stations with PostGIS geom', f'{st_count}/{geom_count}'))

        # 4. Append-only triggers on daily_forecast_snapshot
        trigs = {
            r[0]
            for r in conn.execute(
                """SELECT tgname FROM pg_trigger t
                   JOIN pg_class c ON c.oid = t.tgrelid
                   JOIN pg_namespace n ON n.oid = c.relnamespace
                   WHERE n.nspname = 'meteo_etl' AND c.relname = 'daily_forecast_snapshot' AND NOT t.tgisinternal"""
            ).fetchall()
        }
        checks.append(
            ({'forecast_snapshot_append_only', 'forecast_snapshot_no_truncate'}.issubset(trigs),
             'append-only triggers on daily_forecast_snapshot', sorted(trigs))
        )

        # 5. Privilege checks
        def priv(role, obj, p):
            return conn.execute('SELECT has_table_privilege(%s, %s, %s)', (role, obj, p)).fetchone()[0]

        def spriv(role, p):
            return conn.execute('SELECT has_schema_privilege(%s, %s, %s)', (role, 'meteo_etl', p)).fetchone()[0]

        checks.append((spriv('webgis_reader', 'USAGE'), 'webgis_reader USAGE on meteo_etl', True))
        checks.append((all(priv('webgis_reader', f'meteo_etl.{t}', 'SELECT') for t in EXPECTED_TABLES | EXPECTED_VIEWS),
                       'webgis_reader SELECT all meteo_etl objects', True))
        checks.append((not any(priv('webgis_reader', f'meteo_etl.{t}', 'INSERT') for t in EXPECTED_TABLES),
                       'webgis_reader NO INSERT on meteo_etl', True))
        checks.append((not spriv('webgis_writer', 'USAGE'), 'webgis_writer NO access to meteo_etl', True))
        checks.append((spriv('meteo_etl_writer', 'USAGE'), 'meteo_etl_writer USAGE on meteo_etl', True))
        checks.append((priv('meteo_etl_writer', 'meteo_etl.daily_observed', 'INSERT')
                       and priv('meteo_etl_writer', 'meteo_etl.daily_observed', 'UPDATE')
                       and not priv('meteo_etl_writer', 'meteo_etl.daily_observed', 'DELETE'),
                       'meteo_etl_writer INSERT/UPDATE only on daily_observed', True))
        checks.append((priv('meteo_etl_writer', 'meteo_etl.daily_forecast_snapshot', 'INSERT')
                       and not priv('meteo_etl_writer', 'meteo_etl.daily_forecast_snapshot', 'UPDATE')
                       and not priv('meteo_etl_writer', 'meteo_etl.daily_forecast_snapshot', 'DELETE'),
                       'meteo_etl_writer INSERT only on daily_forecast_snapshot', True))
        checks.append((priv('meteo_etl_writer', 'meteo_etl.daily_feature_mart', 'INSERT')
                       and priv('meteo_etl_writer', 'meteo_etl.daily_feature_mart', 'UPDATE')
                       and priv('meteo_etl_writer', 'meteo_etl.daily_feature_mart', 'DELETE'),
                       'meteo_etl_writer INSERT/UPDATE/DELETE on daily_feature_mart', True))
        checks.append((not priv('meteo_etl_writer', 'meteo_etl.meteo_station', 'INSERT')
                       and not priv('meteo_etl_writer', 'meteo_etl.meteo_station', 'DELETE'),
                       'meteo_etl_writer read-only on meteo_station', True))

        # 6. Freshness view returns 9 rows
        fresh_rows = conn.execute('SELECT count(*) FROM meteo_etl.v_etl_freshness').fetchone()[0]
        checks.append((fresh_rows == 9, 'v_etl_freshness returns 9 stations', fresh_rows))

    failed = 0
    for ok, label, detail in checks:
        print(('PASS' if ok else 'FAIL'), '|', label, '|', detail)
        if not ok:
            failed += 1
    print(f'SUMMARY: {len(checks) - failed}/{len(checks)} passed')
    sys.exit(1 if failed else 0)


if __name__ == '__main__':
    main()
