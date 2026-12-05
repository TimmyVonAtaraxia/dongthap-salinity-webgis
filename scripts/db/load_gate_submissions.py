"""Copy the file store of citizen submissions into the tables of migration 51. Dry run unless --apply.

Idempotent: existing rows are left as they are. Prints a reconciliation of source and database counts.
The connection string is given explicitly; this script never reads .env or a password file.
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import psycopg  # noqa: E402
from backend.services import gate_submissions as store  # noqa: E402

TABLES = ('gate_submission', 'gate_submission_event', 'gate_submission_file')


def rows_for(record):
    f = record['fields']
    point = None if f.get('latitude') is None else f'SRID=4326;POINT({f["longitude"]} {f["latitude"]})'
    head = (record['id'], record['code_sha256'], f['kind'], f.get('gate_id'), f['gate_name'], f['locality'], point,
            f['description'], f.get('contact'), record['created_at'])
    events = []
    for number, h in enumerate(record['history'], 1):
        kind = {'Người gửi': 'SUBMITTER', 'Hệ thống': 'SYSTEM'}.get(h['actor'], 'REVIEWER')
        events.append((record['id'], number, h['at'], kind, h['actor'] if kind == 'REVIEWER' else None, h['action'], h['note']))
    files = [(record['id'], x['stored'], x['name'], x['media_type'], x['bytes'], x['sha256'],
              x.get('scan', 'NOT_SCANNED'), x['uploaded_at']) for x in record['files']]
    return head, events, files


def load(connection, records, apply):
    inserted = dict.fromkeys(TABLES, 0)
    with connection.transaction(force_rollback=not apply):
        for record in records:
            head, events, files = rows_for(record)
            inserted['gate_submission'] += connection.execute(
                '''INSERT INTO dss_reference.gate_submission VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                   ON CONFLICT (submission_id) DO NOTHING''', head).rowcount
            for event in events:
                inserted['gate_submission_event'] += connection.execute(
                    '''INSERT INTO dss_reference.gate_submission_event
                       (submission_id,sequence_no,at,actor_kind,actor_username,action,note)
                       VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (submission_id,sequence_no) DO NOTHING''', event).rowcount
            for item in files:
                inserted['gate_submission_file'] += connection.execute(
                    '''INSERT INTO dss_reference.gate_submission_file
                       (submission_id,storage_key,original_name,media_type,byte_count,sha256,scan_status,uploaded_at)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (submission_id,storage_key) DO NOTHING''', item).rowcount
        ids = [r['id'] for r in records]
        found = {t: connection.execute(f'SELECT count(*) FROM dss_reference.{t} WHERE submission_id = ANY(%s::uuid[])',
                                       (ids,)).fetchone()[0] for t in TABLES}
    expected = {'gate_submission': len(records), 'gate_submission_event': sum(len(r['history']) for r in records),
                'gate_submission_file': sum(len(r['files']) for r in records)}
    return {'applied': apply, 'source': expected, 'inserted': inserted, 'in_database': found,
            'reconciled': found == expected}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dsn', required=True, help='libpq string without a password; psql-style prompts apply')
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    with psycopg.connect(args.dsn, autocommit=True) as connection:
        result = load(connection, store._all(), args.apply)
    print(json.dumps(result, indent=1))
    raise SystemExit(0 if result['reconciled'] else 1)


if __name__ == '__main__':
    main()
