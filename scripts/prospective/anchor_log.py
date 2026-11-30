"""Append-only hash anchors for the prospective issue log.

verify_log only proves the chain is internally consistent. A truncated log, or a log rewritten with all hashes
recomputed, still passes. Each anchor records how many rows the log had and the row_sha256 of its last row,
so a later log must contain that exact row at that position. Anchors are chained like the issue log. They are
an external anchor only once log_anchors.csv is committed (and pushed) to Git: see commit_snapshot.ps1.
"""
import csv
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from scripts.live.collect_live import read_rows, stamp  # noqa: E402

ANCHORS = ROOT / 'data/prospective/log_anchors.csv'
PROTOCOL_FILES = (ROOT / 'data/holdout/prospective_2026_27_protocol.json',
                  ROOT / 'data/holdout/prospective_2026_27_protocol_v2.json')
ANCHOR_COLUMNS = ['anchored_at_utc', 'protocol_files_sha256', 'log_rows', 'last_row_sha256', 'log_file_sha256',
                  'live_rows', 'live_file_sha256', 'prev_anchor_sha256', 'anchor_sha256']


class AnchorMismatch(ValueError):
    def __init__(self, errors):
        super().__init__('; '.join(errors))
        self.errors = list(errors)


def file_sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def protocol_files_sha256(paths=PROTOCOL_FILES):
    mapping = {Path(p).name: file_sha256(p) for p in paths if Path(p).exists()}
    return hashlib.sha256(json.dumps(mapping, sort_keys=True).encode()).hexdigest()


def anchor_hash(row):
    return hashlib.sha256(json.dumps({k: str(row.get(k, '')) for k in ANCHOR_COLUMNS if k != 'anchor_sha256'},
                                     sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def read_anchors(path):
    path = Path(path)
    if not path.exists():
        return []
    with path.open(encoding='utf-8', newline='') as stream:
        return list(csv.DictReader(stream))


def count_rows(path):
    return len(read_rows(Path(path))) if Path(path).exists() else 0


def write_anchor(log, live, anchors, now_utc, protocol_files=PROTOCOL_FILES):
    """Verify the log, then append one anchor row. Returns False when the last anchor already covers this state."""
    from scripts.prospective.run_daily_cycle import verify_log
    rows = verify_log(log)
    existing = read_anchors(anchors)
    last_row = rows[-1]['row_sha256'] if rows else ''
    live_sha = file_sha256(live) if Path(live).exists() else ''
    if existing and existing[-1]['last_row_sha256'] == last_row and existing[-1]['live_file_sha256'] == live_sha:
        return False
    row = {'anchored_at_utc': stamp(now_utc), 'protocol_files_sha256': protocol_files_sha256(protocol_files),
           'log_rows': str(len(rows)), 'last_row_sha256': last_row, 'log_file_sha256': file_sha256(log),
           'live_rows': str(count_rows(live)), 'live_file_sha256': live_sha,
           'prev_anchor_sha256': existing[-1]['anchor_sha256'] if existing else ''}
    row['anchor_sha256'] = anchor_hash(row)
    path = Path(anchors)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a', encoding='utf-8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=ANCHOR_COLUMNS, lineterminator='\n')
        if stream.tell() == 0:
            writer.writeheader()
        writer.writerow(row)
    return True


def verify_anchors(log, anchors):
    """Check the anchor chain and that the current log still contains every anchored row. Raises AnchorMismatch."""
    rows = read_rows(Path(log)) if Path(log).exists() else []
    errors, previous = [], ''
    for index, anchor in enumerate(read_anchors(anchors), 1):
        if anchor.get('prev_anchor_sha256', '') != previous or anchor_hash(anchor) != anchor.get('anchor_sha256'):
            errors.append(f'anchor {index}: anchor chain broken')
        previous = anchor.get('anchor_sha256', '')
        try:
            n = int(anchor['log_rows'])
        except (KeyError, ValueError):
            errors.append(f'anchor {index}: invalid log_rows')
            continue
        if len(rows) < n:
            errors.append(f'anchor {index}: log has {len(rows)} rows, anchor recorded {n}')
        elif n and rows[n - 1].get('row_sha256') != anchor.get('last_row_sha256'):
            errors.append(f'anchor {index}: row {n} row_sha256 differs from anchored value')
    if errors:
        raise AnchorMismatch(errors)
    return errors


if __name__ == '__main__':
    from scripts.prospective.run_daily_cycle import LOG, verify_log
    verify_log(LOG)
    print(json.dumps({'log_rows': count_rows(LOG), 'anchors': len(read_anchors(ANCHORS)),
                      'errors': verify_anchors(LOG, ANCHORS)}))
