"""Idempotent staging loader — FIXTURE-ONLY implementation (no PostgreSQL, no main/acceptance DB writes).

Mirrors the proposed identity model for dss_reference.enrichment_observation_staging. The real table has no natural
key (staging_id IDENTITY only), so a future migration would add the two derived columns used here (record_key,
superseded_at) plus a PARTIAL UNIQUE index; this module proves the logic against an in-process SQLite fixture with the
same constraints. It is NOT applied anywhere.

Identity layers (kept apart on purpose):
  observation_key  physical observation: station, time-or-date, parameter, depth, aggregation, event discriminator.
                   Excludes source, so the same observation republished by two sources shares it (cross-source
                   duplicate is flagged at read time, both source records are kept with provenance).
  record_key       one source's statement of that observation: observation_key + source_id. Stable across file
                   re-exports; excludes value, source_file, source_row_number and sha (those are provenance only).
  version          correction history under one record_key; exactly one current row (superseded_at IS NULL).

Rules:
  * NULL observation_time/observation_date/depth_m are encoded with explicit sentinels in the keys (NULL-safe);
  * two same-day records without a clock time are distinct ONLY if the source gives an event discriminator; without
    one, differing values under the same key inside a batch are quarantined, never silently merged or overwritten;
  * a republished identical value is a no-op; a different value creates a new version and supersedes (no DELETE);
  * the whole batch is one transaction: failure mid-load rolls back completely, a rerun is safe;
  * concurrency safety comes from INSERT ... ON CONFLICT DO NOTHING on the partial unique index, not from SELECT-first.
"""
from __future__ import annotations

import hashlib
import sqlite3
from dataclasses import dataclass, field

NULL = '\x00NULL\x00'

DDL = """
CREATE TABLE IF NOT EXISTS enrichment_observation_staging (
    staging_id INTEGER PRIMARY KEY AUTOINCREMENT,
    station_id TEXT NOT NULL CHECK (trim(station_id) <> ''),
    observation_time TEXT,
    observation_date TEXT,
    time_precision TEXT NOT NULL,
    parameter TEXT NOT NULL CHECK (trim(parameter) <> ''),
    value REAL,
    unit TEXT NOT NULL,
    depth_m REAL,
    aggregation_type TEXT NOT NULL,
    source_id TEXT NOT NULL,
    event_discriminator TEXT,
    quality_flag TEXT NOT NULL DEFAULT 'UNVERIFIED',
    data_type TEXT NOT NULL,
    source_file TEXT NOT NULL,
    source_row_number INTEGER NOT NULL CHECK (source_row_number > 0),
    source_sha256 TEXT NOT NULL CHECK (length(source_sha256) = 64),
    observation_key TEXT NOT NULL,
    record_key TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1,
    superseded_at TEXT,
    CHECK ((observation_time IS NOT NULL) <> (observation_date IS NOT NULL))
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_staging_current_record
    ON enrichment_observation_staging(record_key) WHERE superseded_at IS NULL;
CREATE INDEX IF NOT EXISTS ix_staging_observation_key ON enrichment_observation_staging(observation_key);
"""


class AmbiguousIdentity(Exception):
    pass


@dataclass
class Record:
    station_id: str
    parameter: str
    unit: str
    aggregation_type: str
    source_id: str
    data_type: str
    source_file: str
    source_row_number: int
    source_sha256: str
    value: float | None
    observation_time: str | None = None
    observation_date: str | None = None
    time_precision: str = 'date_only'
    depth_m: float | None = None
    event_discriminator: str | None = None
    quality_flag: str = 'UNVERIFIED'


def _h(*parts):
    return hashlib.sha256('\x1f'.join(parts).encode('utf-8')).hexdigest()


def observation_key(r: Record) -> str:
    when = r.observation_time if r.observation_time is not None else 'D:' + (r.observation_date or NULL)
    depth = NULL if r.depth_m is None else f'{r.depth_m:.4f}'
    return _h(r.station_id, when, r.parameter, depth, r.aggregation_type, r.event_discriminator or NULL)


def record_key(r: Record) -> str:
    return _h(observation_key(r), r.source_id)


@dataclass
class Plan:
    inserts: list = field(default_factory=list)
    noops: list = field(default_factory=list)
    supersedes: list = field(default_factory=list)
    quarantined: list = field(default_factory=list)

    def counts(self):
        return dict(insert=len(self.inserts), noop=len(self.noops), supersede=len(self.supersedes),
                    quarantine=len(self.quarantined))


def connect(path=':memory:'):
    conn = sqlite3.connect(path, timeout=30, isolation_level=None)  # explicit transactions
    conn.executescript(DDL)
    return conn


def _same_value(a, b):
    if a is None or b is None:
        return a is None and b is None
    return abs(a - b) <= 1e-12


def _batch_conflicts(records):
    """Within one batch: same record_key with different values and no discriminator => ambiguous."""
    seen, bad = {}, []
    for r in records:
        k = record_key(r)
        if k in seen and not _same_value(seen[k].value, r.value):
            bad.append((r, f'cùng khóa quan trắc trong một đợt nhưng khác giá trị ({seen[k].value} vs {r.value}); '
                           f'cần event_discriminator (đợt đo/mã mẫu) để phân biệt'))
        else:
            seen.setdefault(k, r)
    return bad


def plan_load(conn, records):
    """Read-only dry-run: what a load would do. Never writes."""
    plan = Plan()
    bad = _batch_conflicts(records)
    bad_ids = {id(r) for r, _ in bad}
    plan.quarantined = bad
    done = set()
    for r in records:
        if id(r) in bad_ids:
            continue
        k = record_key(r)
        if k in done:
            plan.noops.append(r)  # identical republication inside the batch
            continue
        done.add(k)
        cur = conn.execute('SELECT value FROM enrichment_observation_staging WHERE record_key=? AND superseded_at IS NULL',
                           (k,)).fetchone()
        if cur is None:
            plan.inserts.append(r)
        elif _same_value(cur[0], r.value):
            plan.noops.append(r)
        else:
            plan.supersedes.append(r)
    return plan


def _insert(conn, r, version=1):
    return conn.execute(
        """INSERT INTO enrichment_observation_staging
           (station_id, observation_time, observation_date, time_precision, parameter, value, unit, depth_m,
            aggregation_type, source_id, event_discriminator, quality_flag, data_type, source_file, source_row_number,
            source_sha256, observation_key, record_key, version)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(record_key) WHERE superseded_at IS NULL DO NOTHING""",
        (r.station_id, r.observation_time, r.observation_date, r.time_precision, r.parameter, r.value, r.unit,
         r.depth_m, r.aggregation_type, r.source_id, r.event_discriminator, r.quality_flag, r.data_type, r.source_file,
         r.source_row_number, r.source_sha256, observation_key(r), record_key(r), version)).rowcount


def load(conn, records, fail_after=None):
    """Apply a batch atomically. fail_after=N raises after N applied records (used by the mid-load failure test)."""
    bad = _batch_conflicts(records)
    bad_ids = {id(r) for r, _ in bad}
    stats = dict(insert=0, noop=0, supersede=0, quarantine=len(bad))
    conn.execute('BEGIN IMMEDIATE')
    try:
        applied = 0
        for r in records:
            if id(r) in bad_ids:
                continue
            k = record_key(r)
            if _insert(conn, r) == 1:
                stats['insert'] += 1
            else:
                cur = conn.execute('SELECT staging_id, value, version FROM enrichment_observation_staging '
                                   'WHERE record_key=? AND superseded_at IS NULL', (k,)).fetchone()
                if _same_value(cur[1], r.value):
                    stats['noop'] += 1
                else:
                    conn.execute("UPDATE enrichment_observation_staging SET superseded_at=datetime('now') "
                                 'WHERE staging_id=? AND superseded_at IS NULL', (cur[0],))
                    _insert(conn, r, version=cur[2] + 1)
                    stats['supersede'] += 1
            applied += 1
            if fail_after is not None and applied >= fail_after:
                raise RuntimeError('simulated failure mid-load')
        conn.execute('COMMIT')
    except Exception:
        conn.execute('ROLLBACK')
        raise
    return stats


def cross_source_duplicates(conn):
    """Observations stated by more than one source (same observation_key, different source_id): flagged, not merged."""
    return conn.execute("""SELECT observation_key, group_concat(DISTINCT source_id), count(DISTINCT source_id), count(DISTINCT value)
                           FROM enrichment_observation_staging WHERE superseded_at IS NULL
                           GROUP BY observation_key HAVING count(DISTINCT source_id) > 1""").fetchall()
