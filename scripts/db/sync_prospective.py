"""Copy the prospective issue logs, scores, anchors, live EC and run events into schema prospective.

The CSV/JSONL files stay the source of truth (hash chain + weekly Git commit). This script only appends to
PostgreSQL what the files hold, after checking:
  * every issue log's hash chain (and its anchors) before anything is written;
  * the rows already in the database are an unchanged prefix of each file (a rewritten or truncated file
    stops the sync instead of being copied);
  * live EC rows already loaded keep their content (a changed row stops the sync);
  * after inserting, the chain recomputed from the database matches the file.
It never edits the files. Plan only (reads the database, writes nothing) unless --apply.

    python -I scripts/db/sync_prospective.py            # plan
    python -I scripts/db/sync_prospective.py --apply    # append new rows

Exit codes: 0 done, 2 check failed (nothing written), 3 a cycle holds cycle.lock (try later).
"""
from __future__ import annotations

import argparse
import csv
from dataclasses import dataclass, field
import hashlib
import io
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import uuid

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

TRACKS = ('V2', 'V4_SHADOW', 'V5_SHADOW')


class SyncError(RuntimeError):
    """A check failed; the database is left unchanged for this run."""


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def content_hash(row: dict) -> str:
    return sha256_bytes(json.dumps(row, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode('utf-8'))


@dataclass
class Snapshot:
    """One file read once: its bytes, hash and parsed rows, so every check sees the same content."""
    path: Path
    data: bytes
    rows: list = field(default_factory=list)

    @property
    def sha256(self) -> str:
        return sha256_bytes(self.data)

    def describe(self) -> dict:
        return {'path': display_path(self.path), 'sha256': self.sha256, 'rows': len(self.rows)}


def display_path(path: Path) -> str:
    try:
        return path.resolve().relative_to(ROOT.parent).as_posix()
    except ValueError:
        return str(path)


def read_csv(path: Path) -> Snapshot | None:
    if not path.exists():
        return None
    data = path.read_bytes()
    rows = list(csv.DictReader(io.StringIO(data.decode('utf-8-sig'), newline='')))
    return Snapshot(path, data, rows)


def read_jsonl(path: Path) -> Snapshot | None:
    if not path.exists():
        return None
    data = path.read_bytes()
    rows = []
    for line in data.decode('utf-8').splitlines():
        if line.strip():
            rows.append((sha256_bytes(line.encode('utf-8')), json.loads(line)))
    return Snapshot(path, data, rows)


def track_roots() -> dict:
    return {
        'V2': ROOT,
        'V4_SHADOW': Path(os.getenv('PROSPECTIVE_V4_ROOT', str(ROOT.parent / 'TLCN-v4'))),
        'V5_SHADOW': Path(os.getenv('PROSPECTIVE_V5_ROOT', str(ROOT.parent / 'TLCN-v5'))),
    }


def track_files(track: str, root: Path) -> dict:
    if track == 'V2':
        return {'issue': root / 'data/prospective/daily_issue_log.csv',
                'anchors': root / 'data/prospective/log_anchors.csv',
                'scores': root / 'data/prospective/scores.csv',
                'partial_scores': root / 'data/prospective/partial_scores.csv',
                'events_jsonl': root / 'data/prospective/runs/events.jsonl',
                'live': root / 'data/live/ec_live_2026_27.csv'}
    folder = root / ('data/prospective_v4' if track == 'V4_SHADOW' else 'data/prospective_v5')
    files = {'issue': folder / 'shadow_issue_log.csv', 'anchors': folder / 'log_anchors.csv'}
    if track == 'V5_SHADOW':
        files['events_csv'] = folder / 'shadow_events.csv'
    return files


def verify_chain(snapshot: Snapshot, track: str) -> None:
    from scripts.prospective.run_daily_cycle import COLUMNS, row_hash
    previous, keys = '', set()
    for number, row in enumerate(snapshot.rows, start=1):
        if list(row) != COLUMNS:
            raise SyncError(f'{track}: unexpected issue log columns in {display_path(snapshot.path)}')
        if row['prev_row_sha256'] != previous or row_hash(row) != row['row_sha256']:
            raise SyncError(f'{track}: issue log hash chain broken at line {number}')
        key = (row['protocol_id'], row['issue_date'], row['station'], row['h'])
        if key in keys:
            raise SyncError(f'{track}: duplicate issue key at line {number}')
        keys.add(key)
        previous = row['row_sha256']


def verify_anchor_rows(anchors: Snapshot, issues: Snapshot, track: str) -> None:
    from scripts.prospective.anchor_log import ANCHOR_COLUMNS, anchor_hash
    chain = {row['row_sha256']: number for number, row in enumerate(issues.rows, start=1)}
    previous = ''
    for number, row in enumerate(anchors.rows, start=1):
        if list(row) != ANCHOR_COLUMNS:
            raise SyncError(f'{track}: unexpected anchor columns in {display_path(anchors.path)}')
        if anchor_hash(row) != row['anchor_sha256'] or row['prev_anchor_sha256'] != previous:
            raise SyncError(f'{track}: anchor chain broken at line {number}')
        rows = int(row['log_rows'])
        if rows and chain.get(row['last_row_sha256']) != rows:
            raise SyncError(f'{track}: anchor line {number} does not match issue log row {rows}')
        previous = row['anchor_sha256']


def load_track(track: str, root: Path) -> dict | None:
    files = track_files(track, root)
    issues = read_csv(files['issue'])
    if issues is None:
        return None
    verify_chain(issues, track)
    loaded = {'issue': issues}
    anchors = read_csv(files['anchors'])
    if anchors is not None:
        verify_anchor_rows(anchors, issues, track)
        loaded['anchors'] = anchors
    for name in ('scores', 'partial_scores', 'live', 'events_csv'):
        if name in files and (snapshot := read_csv(files[name])) is not None:
            loaded[name] = snapshot
    if 'events_jsonl' in files and (snapshot := read_jsonl(files['events_jsonl'])) is not None:
        loaded['events_jsonl'] = snapshot
    return loaded


def blank_none(value):
    return None if value in ('', None) else value


def as_bool(value):
    return None if value in ('', None) else str(value).strip().lower() == 'true'


def check_prefix(db_keys: list, file_keys: list, what: str = "rows") -> list:
    """Return the indexes of file rows to insert; refuse when the database is not a prefix of the file."""
    if len(db_keys) > len(file_keys):
        raise SyncError(f'{what}: database holds {len(db_keys)} rows, file only {len(file_keys)} (file truncated?)')
    for index, key in enumerate(db_keys):
        if key != file_keys[index]:
            raise SyncError(f'{what}: line {index + 1} differs from the copy already loaded (file rewritten?)')
    return list(range(len(db_keys), len(file_keys)))


def plan_and_insert(conn, track: str, data: dict, run_id, apply: bool) -> dict:
    counts = {}
    issues = data['issue']
    db = [r[0].strip() for r in conn.execute(
        'SELECT row_sha256 FROM prospective.issue WHERE track=%s ORDER BY line_no', (track,)).fetchall()]
    new = check_prefix(db, [r['row_sha256'] for r in issues.rows], f'{track} issue log')
    counts['issue'] = len(new)
    if apply:
        for index in new:
            row = issues.rows[index]
            conn.execute(
                '''INSERT INTO prospective.issue (track, line_no, issue_id, protocol_id, issued_at_utc, issue_date,
                       station, h, target_date, status, model, ec_ms_m, persistence_ec_ms_m, ec_age_days,
                       model_sha256, prev_row_sha256, row_sha256, raw_row, source_file, sync_run_id)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
                (track, index + 1, row['issue_id'], row['protocol_id'], row['issued_at_utc'], row['issue_date'],
                 row['station'], int(row['h']), row['target_date'], row['status'], blank_none(row['model']),
                 blank_none(row['ec_mS_m']), blank_none(row['persistence_ec_mS_m']), blank_none(row['ec_age_days']),
                 blank_none(row['model_sha256']), row['prev_row_sha256'], row['row_sha256'], json.dumps(row),
                 display_path(issues.path), run_id))

    if 'anchors' in data:
        anchors = data['anchors']
        db = [r[0].strip() for r in conn.execute(
            'SELECT anchor_sha256 FROM prospective.log_anchor WHERE track=%s ORDER BY line_no', (track,)).fetchall()]
        new = check_prefix(db, [r['anchor_sha256'] for r in anchors.rows], f'{track} anchors')
        counts['log_anchor'] = len(new)
        if apply:
            for index in new:
                row = anchors.rows[index]
                conn.execute('''INSERT INTO prospective.log_anchor (track, line_no, anchor_sha256, anchored_at_utc,
                                    raw_row, sync_run_id) VALUES (%s,%s,%s,%s,%s,%s)''',
                             (track, index + 1, row['anchor_sha256'], blank_none(row['anchored_at_utc']),
                              json.dumps(row), run_id))

    for score_file in ('scores', 'partial_scores'):
        if score_file not in data:
            continue
        latest = {r[0]: r[1].strip() for r in conn.execute(
            'SELECT issue_id, row_sha256 FROM prospective.v_score_latest WHERE track=%s AND score_file=%s',
            (track, score_file)).fetchall()}
        changed = [row for row in data[score_file].rows if latest.get(row['issue_id']) != content_hash(row)]
        counts['score_event:' + score_file] = len(changed)
        if apply:
            for row in changed:
                conn.execute('''INSERT INTO prospective.score_event (track, score_file, issue_id, label_status,
                                    observed_ec_ms_m, abs_error, persistence_abs_error, eligible, row_sha256,
                                    raw_row, sync_run_id) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
                             (track, score_file, row['issue_id'], blank_none(row.get('label_status')),
                              blank_none(row.get('observed_ec_mS_m')), blank_none(row.get('abs_error')),
                              blank_none(row.get('persistence_abs_error')), as_bool(row.get('eligible')),
                              content_hash(row), json.dumps(row), run_id))

    if 'live' in data:
        live = data['live']
        loaded = {(r[0], r[1].isoformat(), r[2], r[3], r[4]): r[5].strip() for r in conn.execute(
            '''SELECT station, observation_date, aggregation, source_id,
                      to_char(retrieved_at_utc AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'), row_sha256
               FROM prospective.live_ec''').fetchall()}
        fresh, seen = [], set()
        for row in live.rows:
            key = (row['station'], row['observation_date'], row['aggregation'], row['source_id'],
                   normalize_utc(row['retrieved_at_utc']))
            if key in seen:
                raise SyncError(f'live EC: duplicate key {key} in {display_path(live.path)}')
            seen.add(key)
            if key in loaded:
                if loaded[key] != content_hash(row):
                    raise SyncError(f'live EC: row {key} changed after it was loaded')
                continue
            fresh.append(row)
        counts['live_ec'] = len(fresh)
        counts['live_ec_missing_from_file'] = len(set(loaded) - seen)
        if apply:
            for row in fresh:
                conn.execute('''INSERT INTO prospective.live_ec (station, observation_date, observation_time_local,
                                    aggregation, ec_ms_m, source_id, source_file, source_row, retrieved_at_utc,
                                    first_seen_utc, revised, row_sha256, raw_row, sync_run_id)
                                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
                             (row['station'], row['observation_date'], blank_none(row['observation_time_local']),
                              row['aggregation'], blank_none(row['ec_mS_m']), row['source_id'],
                              blank_none(row['source_file']), blank_none(row['source_row']), row['retrieved_at_utc'],
                              blank_none(row['first_seen_utc']), as_bool(row['revised']), content_hash(row),
                              json.dumps(row), run_id))

    for name in ('events_jsonl', 'events_csv'):
        if name not in data:
            continue
        snapshot = data[name]
        if name == 'events_jsonl':
            events = snapshot.rows
        else:
            events = [(content_hash(row), row) for row in snapshot.rows]
        source = display_path(snapshot.path)
        db = [r[0].strip() for r in conn.execute(
            'SELECT event_sha256 FROM prospective.run_event WHERE track=%s AND source_file=%s ORDER BY line_no',
            (track, source)).fetchall()]
        new = check_prefix(db, [digest for digest, _ in events], f'{track} {name}')
        counts['run_event'] = counts.get('run_event', 0) + len(new)
        if apply:
            for index in new:
                digest, payload = events[index]
                conn.execute('''INSERT INTO prospective.run_event (track, source_file, line_no, event_sha256, at_utc,
                                    event, run_id, payload, sync_run_id) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
                             (track, source, index + 1, digest, blank_none(payload.get('at_utc')),
                              blank_none(payload.get('event')), blank_none(payload.get('run_id')),
                              json.dumps(payload, ensure_ascii=False), run_id))
    return counts


def normalize_utc(value: str) -> str:
    """Spell a file timestamp the way PostgreSQL returns it (microseconds, Z) so keys compare equal."""
    from datetime import datetime, timezone
    parsed = datetime.fromisoformat(value.replace('Z', '+00:00')).astimezone(timezone.utc)
    return parsed.strftime('%Y-%m-%dT%H:%M:%S.%fZ')


def verify_database(conn, track: str, issues: Snapshot) -> None:
    """Recompute the chain from raw_row as stored, and compare it with the file."""
    from scripts.prospective.run_daily_cycle import row_hash
    rows = [r[0] for r in conn.execute(
        'SELECT raw_row FROM prospective.issue WHERE track=%s ORDER BY line_no', (track,)).fetchall()]
    if len(rows) != len(issues.rows):
        raise SyncError(f'{track}: database holds {len(rows)} issues after sync, file {len(issues.rows)}')
    previous = ''
    for number, (stored, original) in enumerate(zip(rows, issues.rows), start=1):
        if stored != original or row_hash(stored) != stored['row_sha256'] or stored['prev_row_sha256'] != previous:
            raise SyncError(f'{track}: database copy differs from the file at line {number}')
        previous = stored['row_sha256']


def git_commit() -> str | None:
    try:
        return subprocess.check_output(['git', '-C', str(ROOT), 'rev-parse', 'HEAD'], text=True,
                                       stderr=subprocess.DEVNULL).strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def main(argv=None) -> int:
    sys.stdout.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--apply', action='store_true', help='Append new rows (default: plan only).')
    parser.add_argument('--tracks', default=','.join(TRACKS), help='Comma-separated subset of ' + ', '.join(TRACKS))
    args = parser.parse_args(argv)
    tracks = [t.strip() for t in args.tracks.split(',') if t.strip()]
    if any(t not in TRACKS for t in tracks):
        parser.error('Unknown track.')
    if (ROOT / 'data/prospective/cycle.lock').exists():
        print('cycle.lock exists: a daily cycle is running. Nothing done; try later.')
        return 3

    from scripts.db.pipeline_conn import connect_pipeline

    roots = track_roots()
    loaded, failure = {}, None
    try:
        for track in tracks:
            data = load_track(track, roots[track])
            if data is None:
                print(f'{track}: no issue log under {roots[track]}; skipped.')
                continue
            loaded[track] = data
    except (SyncError, OSError, ValueError, KeyError) as exc:
        failure = str(exc)

    files = [snap.describe() for data in loaded.values() for snap in data.values()]
    conn = connect_pipeline('PROSPECTIVE', 'prospective_loader', 'prospective_sync', statement_timeout_ms=120000)
    conn.autocommit = True  # each conn.transaction() below is its own BEGIN/COMMIT
    run_id = uuid.uuid4()
    with conn:
        if args.apply:
            with conn.transaction():
                conn.execute('INSERT INTO prospective.sync_run (sync_run_id, git_commit, host, files) '
                             'VALUES (%s,%s,%s,%s)', (run_id, git_commit(), socket.gethostname(), json.dumps(files)))
        counts = {}
        try:
            if failure:
                raise SyncError(failure)
            with conn.transaction():
                conn.execute("SELECT pg_advisory_xact_lock(hashtext('prospective_sync'))")
                for track, data in loaded.items():
                    counts[track] = plan_and_insert(conn, track, data, run_id, args.apply)
                    if args.apply:
                        verify_database(conn, track, data['issue'])
                if args.apply:
                    conn.execute("UPDATE prospective.sync_run SET status='OK', finished_at=now(), inserted=%s "
                                 'WHERE sync_run_id=%s', (json.dumps(counts), run_id))
        except Exception as exc:  # record the failure, then report it
            if args.apply:
                with conn.transaction():
                    conn.execute("UPDATE prospective.sync_run SET status='FAILED', finished_at=now(), message=%s "
                                 'WHERE sync_run_id=%s', (str(exc)[:2000], run_id))
            print('FAILED:', exc)
            return 2
    for snap in files:
        print('file', snap['path'], snap['rows'], 'rows', snap['sha256'][:12])
    print(('Appended' if args.apply else 'Would append') + ':', json.dumps(counts, ensure_ascii=False))
    if not args.apply:
        print('Plan only. No database changes. Use --apply to append.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
