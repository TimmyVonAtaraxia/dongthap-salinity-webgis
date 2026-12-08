"""Reverse migration 52 (schema meteo_etl). Default is a plan only.

Refuses to drop the schema when it already holds collected weather data,
unless --force-drop-data is given on purpose.
"""
import argparse
import hashlib
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from run_webgis import load_local_env

VERSION = '52_meteo_daily_etl'
FORWARD = ROOT / 'sql/52_meteo_daily_etl.sql'
REVERSE = ROOT / 'sql/52_meteo_daily_etl_down.sql'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true', help='Commit rollback; default is plan only.')
    parser.add_argument('--force-drop-data', action='store_true',
                        help='Also drop collected weather rows (irreversible).')
    args = parser.parse_args()
    digest = hashlib.sha256(FORWARD.read_bytes()).hexdigest()
    print(f'Rollback: {VERSION}; forward sha256={digest}')
    if not args.apply:
        print('Plan only. Will refuse rollback if meteo_etl holds data (unless --force-drop-data).')
        return
    load_local_env()
    import psycopg
    with psycopg.connect(host=os.getenv('PGHOST', '127.0.0.1'),
            port=os.getenv('PGPORT', '5432'), dbname=os.getenv('PGDATABASE', 'dongthap_gis'),
            user=os.getenv('PGUSER', 'postgres'), connect_timeout=5,
            application_name='webgis_dss_migration',
            options='-c statement_timeout=30000 -c lock_timeout=5000') as conn:
        conn.execute("SELECT pg_advisory_xact_lock(hashtext('webgis_dss_migration'))")
        existing = conn.execute('SELECT sha256 FROM dss_reference.schema_migrations WHERE version=%s',
                                (VERSION,)).fetchone()
        if existing is None or existing[0] != digest:
            raise ValueError('Migration 52 is not recorded with this checksum; refusing rollback.')
        if args.force_drop_data:
            conn.execute("SET LOCAL meteo_etl.force_drop_data = 'on'")
        conn.execute(REVERSE.read_text(encoding='utf-8'))
        conn.execute('DELETE FROM dss_reference.schema_migrations WHERE version=%s', (VERSION,))
    print('Committed rollback of schema meteo_etl.')


if __name__ == '__main__':
    main()
