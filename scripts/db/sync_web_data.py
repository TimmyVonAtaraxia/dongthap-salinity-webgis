"""Load the web's data into PostgreSQL: data files (dss_reference.web_file) and the salinity warehouse tables.

Default is a dry run. --apply writes, as PGUSER. --files-only skips the warehouse rebuild.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from run_webgis import load_local_env
from backend.repositories import web_files


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--files-only', action='store_true')
    args = parser.parse_args()
    load_local_env()
    from scripts.processing import build_canonical_snapshot
    build_canonical_snapshot.ensure()
    files = web_files.repository_files()
    print('WEB_FILES:', json.dumps(dict(files=len(files), MB=round(sum(p.stat().st_size for p in files.values()) / 1e6, 1))))
    if not args.apply:
        print('Dry-run only. Pass --apply to commit.')
        return
    import psycopg
    with psycopg.connect(
        host=os.getenv('PGHOST', '127.0.0.1'), port=os.getenv('PGPORT', '5432'),
        dbname=os.getenv('PGDATABASE', 'dongthap_gis'), user=os.getenv('PGUSER', 'postgres'), connect_timeout=5,
        application_name='webgis_web_data_sync', options='-c statement_timeout=300000 -c lock_timeout=5000',
    ) as connection:
        with connection.transaction():
            if connection.execute("SELECT to_regclass('dss_reference.web_file')").fetchone()[0] is None:
                connection.execute((ROOT / 'sql/56_web_file.sql').read_text(encoding='utf-8'))
            print('PUBLISHED:', json.dumps(web_files.publish(connection)))
    if not args.files_only:
        subprocess.run([sys.executable, str(ROOT / 'scripts/db/sync_salinity_warehouse.py'), '--apply'], check=True)


if __name__ == '__main__':
    main()
