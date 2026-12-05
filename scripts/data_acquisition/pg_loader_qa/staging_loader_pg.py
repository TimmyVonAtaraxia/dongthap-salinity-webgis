"""PostgreSQL port of the idempotent staging loader (psycopg 3). NOT a connection-string swap of the SQLite fixture:
  * dedup is decided by INSERT ... ON CONFLICT DO NOTHING (no target: every unique index of the table is an arbiter; the partial
    unique index on record_key WHERE superseded_at IS NULL is the one that matters), never by SELECT-first;
  * a correction takes a row lock (SELECT ... FOR UPDATE) on the current version, supersedes it and inserts version+1 guarded by
    UNIQUE (record_key, version); a lost race re-reads and retries (READ COMMITTED re-evaluates after the other writer commits);
  * records are applied in record_key order so two writers acquire locks in the same order (no deadlock between loaders);
  * a batch is one transaction; any exception rolls the whole batch back;
  * inside one batch, same record_key with different values is ordered by published_at when every statement has a distinct
    published_at (republication/correction), otherwise quarantined - never silently merged or overwritten.
All table names are schema-qualified; the schema name is validated against the QA pattern.
"""
from __future__ import annotations

import re
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import psycopg

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import staging_loader as sl  # noqa: E402  (key functions shared with the SQLite fixture: identical identity definition)

SCHEMA_RE = re.compile(r'^qa_observation_loader_[0-9]{8}[a-z0-9_]{0,30}$')
MAX_RETRY = 6


IDENT = re.compile(r'^[a-z_][a-z0-9_]{0,62}$')


@dataclass
class PgRecord(sl.Record):
    published_at: str | None = None
    extra: dict | None = None   # additional table columns (research staging); keys validated as identifiers


def check_schema(schema: str) -> str:
    if not SCHEMA_RE.match(schema):
        raise ValueError(f'refusing schema {schema!r}: only qa_observation_loader_YYYYMMDD[...] is writable')
    return schema


_COLS = ('station_id, observation_time, observation_date, time_precision, parameter, value, unit, depth_m, aggregation_type, source_id, '
         'event_discriminator, quality_flag, data_type, source_file, source_row_number, source_sha256, published_at, observation_key, '
         'record_key, version, prev_version')


def _insert(cur, schema, r: PgRecord, version=1, prev=None, table='observation_staging'):
    # Target-less ON CONFLICT DO NOTHING on purpose: a concurrent first insert of the same record_key violates BOTH uq_current_record
    # and uq_record_version; naming only one arbiter lets the other raise UniqueViolation (found by the PostgreSQL acceptance run, scenario 9).
    extra = r.extra or {}
    for k in extra:
        if not IDENT.match(k):
            raise ValueError(f'bad extra column name {k!r}')
    cols = _COLS + ''.join(f', {k}' for k in extra)
    ph = '%s,%s::timestamptz,%s::date,%s,%s,%s::numeric,%s,%s::numeric,%s,%s,%s,%s,%s,%s,%s,%s,%s::timestamptz,%s,%s,%s,%s' + ',%s' * len(extra)
    cur.execute(
        f"""INSERT INTO {schema}.{table} ({cols})
            VALUES ({ph})
            ON CONFLICT DO NOTHING RETURNING staging_id""",
        (r.station_id, r.observation_time, r.observation_date, r.time_precision, r.parameter, r.value, r.unit, r.depth_m,
         r.aggregation_type, r.source_id, r.event_discriminator, r.quality_flag, r.data_type, r.source_file, r.source_row_number,
         r.source_sha256, r.published_at, sl.observation_key(r), sl.record_key(r), version, prev) + tuple(extra.values()))
    return cur.fetchone() is not None


def _plan_batch(records):
    """-> (ordered records, quarantined[(record, reason)]). Same key + different value: order by published_at or quarantine."""
    by_key, order = {}, []
    for r in records:
        k = sl.record_key(r)
        by_key.setdefault(k, []).append(r)
    ordered, quarantined = [], []
    for k in sorted(by_key):
        grp = by_key[k]
        vals = {None if g.value is None else float(g.value) for g in grp}
        if len(vals) == 1:
            ordered.append(grp[0])
            continue
        pubs = [g.published_at for g in grp]
        if all(pubs) and len(set(pubs)) == len(pubs):
            ordered.extend(sorted(grp, key=lambda g: g.published_at))
        else:
            quarantined.extend((g, 'same record key, different values and no distinct published_at') for g in grp)
    return ordered, quarantined


def load(conn: psycopg.Connection, schema: str, records, fail_after: int | None = None, table: str = 'observation_staging') -> dict:
    check_schema(schema)
    if not IDENT.match(table):
        raise ValueError(f'bad table name {table!r}')
    ordered, quarantined = _plan_batch(records)
    stats = dict(insert=0, noop=0, supersede=0, quarantine=len(quarantined), retries=0)
    with conn.transaction():
        with conn.cursor() as cur:
            applied = 0
            for r in ordered:
                if _insert(cur, schema, r, table=table):
                    stats['insert'] += 1
                else:
                    for attempt in range(MAX_RETRY):
                        cur.execute(f"""SELECT staging_id, value, version FROM {schema}.{table}
                                        WHERE record_key = %s AND superseded_at IS NULL FOR UPDATE""", (sl.record_key(r),))
                        cur_row = cur.fetchone()
                        if cur_row is None:  # superseded/replaced by a concurrent writer between statements
                            stats['retries'] += 1
                            if _insert(cur, schema, r, table=table):
                                stats['insert'] += 1
                                break
                            continue
                        sid, val, ver = cur_row
                        same = (val is None and r.value is None) or (val is not None and r.value is not None and float(val) == float(r.value))
                        if same:
                            stats['noop'] += 1
                            break
                        cur.execute(f"UPDATE {schema}.{table} SET superseded_at = clock_timestamp() "
                                    f"WHERE staging_id = %s AND superseded_at IS NULL", (sid,))
                        if _insert(cur, schema, r, version=ver + 1, prev=ver, table=table):
                            stats['supersede'] += 1
                            break
                        stats['retries'] += 1
                    else:
                        raise RuntimeError('correction retry limit reached')
                applied += 1
                if fail_after is not None and applied >= fail_after:
                    raise RuntimeError('simulated failure mid-load')
    return stats


def invariants(conn, schema, table='observation_staging'):
    """History integrity: exactly one current per record_key, current = max version, versions contiguous from 1."""
    check_schema(schema)
    with conn.cursor() as cur:
        cur.execute(f"""
            SELECT record_key,
                   count(*) FILTER (WHERE superseded_at IS NULL) AS n_current,
                   max(version) AS max_v, count(*) AS n_versions,
                   max(version) FILTER (WHERE superseded_at IS NULL) AS current_v
            FROM {schema}.{table} GROUP BY record_key""")
        bad = [r for r in cur.fetchall() if r[1] != 1 or r[2] != r[3] or r[4] != r[2]]
    return bad
