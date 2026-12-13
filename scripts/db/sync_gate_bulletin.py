"""Load the field-side gate bulletin store into dss_reference.gate_bulletin_* (needs sql/55 applied).

Reads data/derived/tiengiang_gate_bulletin_v1 after checking its sha256 manifest. Default is a dry-run plan;
--apply replaces the three tables in one transaction as PGUSER. Rebuild the store first with
scripts/processing/build_gate_bulletin.py when new bulletins were collected.
"""
from __future__ import annotations

import argparse
import json
import os
from datetime import date
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from run_webgis import load_local_env  # noqa: E402
from backend.domain import publication  # noqa: E402
from backend.services import gate_bulletin  # noqa: E402

SOURCE_DATASETS = ('tiengiang_dry_bulletins_20261129', 'tiengiang_live_2026_27')


def rights_class():
    """Bulletin readings follow the owner publication decision of 05/12 for the Tiền Giang bulletin datasets."""
    public = publication.PUBLIC_WATER_READINGS and all(d in publication.PUBLIC_READING_DATASETS for d in SOURCE_DATASETS)
    return 'PUBLIC' if public else 'INTERNAL'


def _day(text):
    return date.fromisoformat(text) if text else None


def rows():
    manifest, readings, operations, points = gate_bulletin.file_store()
    rights = rights_class()
    point_rows = [(p['point_key'], p['point_name'], p['section'], p['project'] or None, p['match_status'], p['gate_ids'],
                   _day(p['first']), _day(p['last']), p['readings'], p['salinity_readings'], rights) for p in points]
    reading_rows = [(int(r['report_id']), _day(r['observed_date']), r['section'], r['project'] or None, r['point_name'], r['point_key'],
                     r['water_level_m'], r['gate_status'] or None, r['level_text'] or None, r['range_min_m'], r['range_max_m'],
                     r['change_m'], r['change_text'] or None, r['salinity_gate_g_l'], r['salinity_200m_g_l'], r['salinity_columns'],
                     r['rain_mm'], r['source_url'], r['source_file'], rights) for r in readings]
    operation_rows = [(int(o['report_id']), _day(o['operation_date']), o['area'] or None, o['gate_name'], o['point_key'], o['action'],
                       o['planned'], o['sentence'], o['source_url'], rights) for o in operations]
    return manifest, point_rows, reading_rows, operation_rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true', help='Replace the gate bulletin tables (default is dry-run).')
    args = parser.parse_args()
    manifest, points, readings, operations = rows()
    print('SYNC_PLAN:', json.dumps(dict(dataset=manifest['dataset'], built_at_utc=manifest['built_at_utc'], rights_class=rights_class(),
                                        gate_bulletin_point=len(points), gate_bulletin_reading=len(readings),
                                        gate_bulletin_operation=len(operations)), ensure_ascii=False))
    if not args.apply:
        print('Dry-run only. Pass --apply to commit.')
        return
    load_local_env()
    import psycopg
    with psycopg.connect(host=os.getenv('PGHOST', '127.0.0.1'), port=os.getenv('PGPORT', '5432'),
                         dbname=os.getenv('PGDATABASE', 'dongthap_gis'), user=os.getenv('PGUSER', 'postgres'),
                         connect_timeout=5, application_name='webgis_gate_bulletin_sync',
                         options='-c statement_timeout=60000 -c lock_timeout=5000 -c timezone=Asia/Ho_Chi_Minh') as conn:
        with conn.transaction():
            conn.execute('TRUNCATE TABLE dss_reference.gate_bulletin_operation, dss_reference.gate_bulletin_reading, '
                         'dss_reference.gate_bulletin_point RESTART IDENTITY')
            with conn.cursor().copy("""COPY dss_reference.gate_bulletin_point (point_key, point_name, section, project, match_status,
                gate_ids, first_date, last_date, readings, salinity_readings, rights_class) FROM STDIN""") as copy:
                for row in points:
                    copy.write_row(row)
            with conn.cursor().copy("""COPY dss_reference.gate_bulletin_reading (report_id, observed_date, section, project, point_name,
                point_key, water_level_m, gate_status, level_text, range_min_m, range_max_m, change_m, change_text, salinity_gate_g_l,
                salinity_200m_g_l, salinity_columns, rain_mm, source_url, source_file, rights_class) FROM STDIN""") as copy:
                for row in readings:
                    copy.write_row(row)
            with conn.cursor().copy("""COPY dss_reference.gate_bulletin_operation (report_id, operation_date, area, gate_name, point_key,
                action, planned, sentence, source_url, rights_class) FROM STDIN""") as copy:
                for row in operations:
                    copy.write_row(row)
            counts = {t: conn.execute(f'SELECT count(*) FROM dss_reference.{t}').fetchone()[0]
                      for t in ('gate_bulletin_point', 'gate_bulletin_reading', 'gate_bulletin_operation')}
    print('SYNC_COMMITTED:', json.dumps(counts, ensure_ascii=False))


if __name__ == '__main__':
    main()
