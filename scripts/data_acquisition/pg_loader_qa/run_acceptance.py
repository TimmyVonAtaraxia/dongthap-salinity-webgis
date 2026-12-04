"""PostgreSQL acceptance of the idempotent staging loader inside an ISOLATED QA schema of dongthap_gis_acc.

Run by an account that may CREATE a schema in dongthap_gis_acc (ideally a dedicated qa_* role; the password must come from
the owner-managed pgpass file - this script never reads, prints or accepts a password):

  python -X utf8 -I scripts/data_acquisition/pg_loader_qa/run_acceptance.py --user <qa_role> --create-schema
  python -X utf8 -I scripts/data_acquisition/pg_loader_qa/run_acceptance.py --user <qa_role> --preflight-only

Guarantees: database name is pinned to dongthap_gis_acc; superuser accounts are refused unless --allow-superuser; DDL/DML only
in the schema qa_observation_loader_YYYYMMDD*; every name is schema-qualified; business-schema statistics are snapshotted
before/after; the schema is dropped only if its COMMENT carries this run's tag. No migration, no real data (synthetic fixture).
"""
from __future__ import annotations

import argparse
import json
import sys
import threading
import time
import traceback
import uuid
from pathlib import Path

import psycopg

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
import staging_loader_pg as pl  # noqa: E402

ROOT = HERE.parents[2]
OUT_DIR = ROOT / 'outputs/data_acquisition_20261203/round5'
DB = 'dongthap_gis_acc'
SHA = 'a' * 64
SHA2 = 'b' * 64


def rec(value=1.0, **kw):
    base = dict(station_id='QA_ST1', parameter='salinity', unit='g/L', aggregation_type='instant', source_id='QA_SRC1', data_type='OBSERVED',
                source_file='f1.csv', source_row_number=1, source_sha256=SHA, value=value, observation_date='2026-01-05', time_precision='date_only')
    base.update(kw)
    return pl.PgRecord(**base)


def connect(args):
    info = f'host={args.host} port={args.port} dbname={DB} user={args.user} application_name=qa_observation_loader_acceptance connect_timeout=5'
    return psycopg.connect(info, autocommit=True)


def q1(conn, sql, params=None):
    with conn.cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchone()


def preflight(conn, args):
    info = {}
    info['server_version'] = q1(conn, 'SHOW server_version')[0]
    info['server_version_num'] = int(q1(conn, 'SHOW server_version_num')[0])
    info['version()'] = q1(conn, 'SELECT version()')[0]
    cu, cd, su, sp = q1(conn, 'SELECT current_user, current_database(), session_user, current_setting(\'search_path\')')
    info.update(current_user=cu, current_database=cd, session_user=su, search_path=sp, host=args.host, port=args.port)
    info['port_reported_by_server'] = q1(conn, "SELECT inet_server_port()")[0]
    role = q1(conn, 'SELECT rolsuper, rolcreatedb, rolcreaterole FROM pg_roles WHERE rolname = current_user')
    info['role_flags'] = dict(superuser=role[0], createdb=role[1], createrole=role[2])
    info['can_create_in_db'] = q1(conn, "SELECT has_database_privilege(current_user, current_database(), 'CREATE')")[0]
    info['in_recovery'] = q1(conn, 'SELECT pg_is_in_recovery()')[0]
    with conn.cursor() as cur:
        cur.execute("SELECT usename, state, count(*) FROM pg_stat_activity WHERE datname = current_database() AND pid <> pg_backend_pid() GROUP BY 1,2")
        info['other_sessions_on_db'] = [list(r) for r in cur.fetchall()]
        cur.execute('SELECT count(*) FROM pg_prepared_xacts')
        info['prepared_transactions'] = cur.fetchone()[0]
        cur.execute("SELECT nspname FROM pg_namespace WHERE nspname !~ '^pg_' AND nspname <> 'information_schema' ORDER BY 1")
        info['schemas_present'] = [r[0] for r in cur.fetchall()]
    problems = []
    if cd != DB:
        problems.append(f'connected to {cd!r}, expected {DB!r}')
    if role[0] and not args.allow_superuser:
        problems.append('account is superuser: refused (use a least-privilege qa role or pass --allow-superuser knowingly)')
    if info['in_recovery']:
        problems.append('server is in recovery (read-only standby)')
    return info, problems


def snapshot(conn, qa_schema):
    snap = {}
    with conn.cursor() as cur:
        cur.execute("""SELECT schemaname, relname, n_tup_ins, n_tup_upd, n_tup_del, n_live_tup FROM pg_stat_user_tables
                       WHERE schemaname <> %s ORDER BY 1,2""", (qa_schema,))
        snap['table_stats'] = {f'{r[0]}.{r[1]}': list(r[2:]) for r in cur.fetchall()}
        cur.execute("""SELECT n.nspname, count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                       WHERE n.nspname !~ '^pg_' AND n.nspname NOT IN ('information_schema', %s) GROUP BY 1 ORDER BY 1""", (qa_schema,))
        snap['relation_counts'] = {r[0]: r[1] for r in cur.fetchall()}
        cur.execute("""SELECT n.nspname, md5(string_agg(c.relname || ':' || a.attname || ':' || format_type(a.atttypid, a.atttypmod), ',' ORDER BY c.relname, a.attnum))
                       FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
                       WHERE c.relkind IN ('r','p') AND n.nspname !~ '^pg_' AND n.nspname NOT IN ('information_schema', %s) GROUP BY 1 ORDER BY 1""", (qa_schema,))
        snap['column_catalog_md5'] = {r[0]: r[1] for r in cur.fetchall()}
    try:
        snap['frozen_dataset_versions'] = q1(conn, 'SELECT count(*) FROM dss_reference.dataset_version WHERE frozen')[0]
    except Exception as e:  # permission or absence is itself evidence
        snap['frozen_dataset_versions'] = f'not readable: {type(e).__name__}'
    return snap


# --------------------------------------------------------------------------- scenarios (each returns details dict, raises on failure)
def n_cur(conn, S):
    return q1(conn, f'SELECT count(*) FROM {S}.observation_staging WHERE superseded_at IS NULL')[0]


def n_all(conn, S):
    return q1(conn, f'SELECT count(*) FROM {S}.observation_staging')[0]


def reset(conn, S):
    with conn.cursor() as cur:
        cur.execute(f'TRUNCATE {S}.observation_staging')  # QA schema only


def sc1_first_load(conn, S, args):
    st = pl.load(conn, S, [rec(1.0, source_row_number=i + 1, event_discriminator=f'e{i}') for i in range(20)])
    assert st['insert'] == 20 and n_cur(conn, S) == 20, st
    return st


def sc2_rerun(conn, S, args):
    batch = [rec(1.0, source_row_number=i + 1, event_discriminator=f'e{i}') for i in range(20)]
    pl.load(conn, S, batch)
    st = pl.load(conn, S, batch)
    assert st['insert'] == 0 and st['noop'] == 20 and n_all(conn, S) == 20, st
    return st


def sc3_multi_parameter_one_source_row(conn, S, args):
    batch = [rec(1.0, parameter=p, source_row_number=7) for p in ('salinity', 'ec', 'temperature')]
    st = pl.load(conn, S, batch)
    assert st['insert'] == 3, st
    assert pl.load(conn, S, batch)['insert'] == 0
    return st


def sc4_same_day_two_events(conn, S, args):
    st = pl.load(conn, S, [rec(1.0, event_discriminator='visit-1', source_row_number=1), rec(3.0, event_discriminator='visit-2', source_row_number=2)])
    assert st['insert'] == 2, st
    st2 = pl.load(conn, S, [rec(1.0, station_id='QA_ST2', source_row_number=1), rec(3.0, station_id='QA_ST2', source_row_number=2)])
    assert st2['quarantine'] == 2 and st2['insert'] == 0, st2  # no discriminator, no published_at: never merged silently
    return dict(with_discriminator=st, without=st2)


def sc5_multi_depth(conn, S, args):
    st = pl.load(conn, S, [rec(v, depth_m=d, source_row_number=i + 1) for i, (v, d) in enumerate([(1.0, 0.5), (2.0, 3), (3.0, 10)])])
    assert st['insert'] == 3 and n_cur(conn, S) == 3, st
    return st


def sc6_nulls(conn, S, args):
    a, b = rec(1.0, depth_m=None), rec(1.0, depth_m=0.5)
    c = rec(1.0, observation_date=None, observation_time='2026-01-05T07:00:00+07:00', time_precision='instant_with_offset')
    st = pl.load(conn, S, [a, b, c])
    again = pl.load(conn, S, [a, b, c])
    assert st['insert'] == 3 and again['insert'] == 0 and again['noop'] == 3, (st, again)
    return dict(first=st, rerun=again)


def sc7_republished(conn, S, args):
    pl.load(conn, S, [rec(1.0)])
    same_src = pl.load(conn, S, [rec(1.0, source_file='reprint.pdf', source_row_number=9, source_sha256=SHA2)])
    assert same_src['insert'] == 0 and same_src['noop'] == 1, same_src
    other_src = pl.load(conn, S, [rec(1.0, source_id='QA_SRC2', source_file='other.csv', source_sha256=SHA2)])
    assert other_src['insert'] == 1 and n_cur(conn, S) == 2
    dup = q1(conn, f"""SELECT count(*) FROM (SELECT observation_key FROM {S}.observation_staging WHERE superseded_at IS NULL
                       GROUP BY 1 HAVING count(DISTINCT source_id) > 1) t""")[0]
    assert dup == 1
    return dict(same_source_republished=same_src, other_source=other_src, cross_source_duplicate_keys=dup)


def sc8_correction(conn, S, args):
    pl.load(conn, S, [rec(1.0)])
    st = pl.load(conn, S, [rec(1.5, source_sha256=SHA2)])
    assert st['supersede'] == 1 and n_all(conn, S) == 2 and n_cur(conn, S) == 1, st
    v = q1(conn, f'SELECT value, version FROM {S}.observation_staging WHERE superseded_at IS NULL')
    assert float(v[0]) == 1.5 and v[1] == 2
    assert pl.invariants(conn, S) == []
    # republication ordered by published_at inside one batch becomes two versions, not a quarantine
    st2 = pl.load(conn, S, [rec(2.0, station_id='QA_PUB', published_at='2026-02-02T00:00:00+07:00'), rec(2.4, station_id='QA_PUB', published_at='2026-02-03T00:00:00+07:00')])
    assert st2['insert'] == 1 and st2['supersede'] == 1, st2
    return dict(correction=st, ordered_republication=st2)


def _two_writers(args, S, jobs):
    """Run each job in its own independent connection (distinct backend pid), started together."""
    barrier, results, errors, pids = threading.Barrier(len(jobs)), [None] * len(jobs), [], [None] * len(jobs)

    def run(i):
        c = connect(args)
        try:
            pids[i] = q1(c, 'SELECT pg_backend_pid()')[0]
            barrier.wait()
            results[i] = jobs[i](c)
        except Exception as e:
            errors.append(repr(e))
        finally:
            c.close()
    ts = [threading.Thread(target=run, args=(i,)) for i in range(len(jobs))]
    [t.start() for t in ts]
    [t.join(60) for t in ts]
    return results, errors, pids


def sc9_concurrent_writers(conn, S, args):
    batch = [rec(float(i), source_row_number=i + 1, event_discriminator=f'e{i}') for i in range(60)]
    res, errs, pids = _two_writers(args, S, [lambda c: pl.load(c, S, batch)] * 2)
    assert not errs, errs
    assert len(set(pids)) == 2, pids
    assert n_cur(conn, S) == 60 and n_all(conn, S) == 60
    assert sum(r['insert'] for r in res) == 60 and sum(r['noop'] for r in res) == 60, res
    # forced blocking evidence: writer 1 holds an uncommitted INSERT, writer 2 INSERT ... ON CONFLICT DO NOTHING must wait, then add nothing
    held = rec(9.9, station_id='QA_BLOCK')
    c1 = connect(args)
    c1.autocommit = False
    with c1.cursor() as cur:
        pl._insert(cur, S, held)
    out = {}

    def second():
        c2 = connect(args)
        t0 = time.time()
        out['inserted'] = pl.load(c2, S, [held])
        out['waited_s'] = round(time.time() - t0, 2)
        c2.close()
    t = threading.Thread(target=second)
    t.start()
    time.sleep(1.5)
    c1.commit()
    c1.close()
    t.join(30)
    assert out['inserted']['insert'] == 0 and out['inserted']['noop'] == 1 and out['waited_s'] >= 1.0, out
    return dict(backend_pids=pids, both_writers=res, blocking=out)


def sc10_concurrent_corrections(conn, S, args):
    pl.load(conn, S, [rec(1.0)])
    same = [lambda c: pl.load(c, S, [rec(2.0, source_sha256=SHA2)])] * 2
    res, errs, pids = _two_writers(args, S, same)
    assert not errs, errs
    assert sum(r['supersede'] for r in res) == 1 and sum(r['noop'] for r in res) == 1, res
    assert n_all(conn, S) == 2 and pl.invariants(conn, S) == []
    reset(conn, S)
    pl.load(conn, S, [rec(1.0)])
    diff = [lambda c: pl.load(c, S, [rec(2.0, source_sha256=SHA2)]), lambda c: pl.load(c, S, [rec(3.0, source_sha256=SHA2)])]
    res2, errs2, pids2 = _two_writers(args, S, diff)
    assert not errs2, errs2
    versions = q1(conn, f'SELECT max(version), count(*), count(*) FILTER (WHERE superseded_at IS NULL) FROM {S}.observation_staging')
    assert versions == (3, 3, 1) and pl.invariants(conn, S) == [], versions
    return dict(identical_corrections=res, different_corrections=res2, versions_after_different=list(versions))


def sc11_12_rollback_and_retry(conn, S, args):
    batch = [rec(float(i), source_row_number=i + 1, event_discriminator=f'e{i}') for i in range(15)]
    try:
        pl.load(conn, S, batch, fail_after=6)
        raise AssertionError('failure was not raised')
    except RuntimeError:
        pass
    assert n_all(conn, S) == 0, 'partial rows survived the rollback'
    st = pl.load(conn, S, batch)
    assert st['insert'] == 15
    again = pl.load(conn, S, batch)
    assert again['insert'] == 0 and again['noop'] == 15
    # a violating row in the middle of the batch (bad sha) also rolls the whole batch back
    bad = batch[:3] + [rec(9.0, source_sha256='nothex', source_row_number=99, event_discriminator='bad')]
    try:
        pl.load(conn, S, [rec(7.0, station_id='QA_X', source_row_number=i + 1, event_discriminator=f'x{i}') for i in range(3)] + [bad[-1]])
        raise AssertionError('constraint violation not raised')
    except psycopg.errors.CheckViolation:
        pass
    assert q1(conn, f"SELECT count(*) FROM {S}.observation_staging WHERE station_id = 'QA_X'")[0] == 0
    return dict(after_rollback_retry=st, rerun=again)


def sc13_fk_and_history(conn, S, args):
    pl.load(conn, S, [rec(1.0)])
    pl.load(conn, S, [rec(2.0, source_sha256=SHA2)])
    rk = q1(conn, f'SELECT record_key FROM {S}.observation_staging LIMIT 1')[0]
    errors = {}
    for name, sql in {
        'version3_without_version2': f"""INSERT INTO {S}.observation_staging (station_id, observation_date, time_precision, parameter, value, unit, aggregation_type, source_id, data_type,
            source_file, source_row_number, source_sha256, observation_key, record_key, version, prev_version) VALUES ('x','2026-01-05','date_only','p',1,'u','a','s','OBSERVED','f',1,'{SHA}','ok','{rk}',4,3)""",
        'delete_referenced_version1': f"DELETE FROM {S}.observation_staging WHERE record_key = '{rk}' AND version = 1",
        'version_prev_mismatch': f"""INSERT INTO {S}.observation_staging (station_id, observation_date, time_precision, parameter, value, unit, aggregation_type, source_id, data_type,
            source_file, source_row_number, source_sha256, observation_key, record_key, version, prev_version) VALUES ('x','2026-01-05','date_only','p',1,'u','a','s','OBSERVED','f',1,'{SHA}','ok','{rk}',3,1)""",
        'second_current_row': f"""INSERT INTO {S}.observation_staging (station_id, observation_date, time_precision, parameter, value, unit, aggregation_type, source_id, data_type,
            source_file, source_row_number, source_sha256, observation_key, record_key, version, prev_version) VALUES ('x','2026-01-05','date_only','p',1,'u','a','s','OBSERVED','f',1,'{SHA}','ok','{rk}',3,2)""",
    }.items():
        try:
            with conn.cursor() as cur:
                cur.execute(sql)
            raise AssertionError(f'{name}: statement unexpectedly succeeded')
        except (psycopg.errors.ForeignKeyViolation, psycopg.errors.CheckViolation, psycopg.errors.UniqueViolation) as e:
            errors[name] = type(e).__name__
    assert pl.invariants(conn, S) == []
    return errors


def sc14_types_and_constraints(conn, S, args):
    out = {}
    pl.load(conn, S, [rec(0.1, observation_date=None, observation_time='2026-01-05T07:00:00+07:00', time_precision='instant_with_offset', depth_m=0.5)])
    epochs = set()
    for tz in ('UTC', 'Asia/Ho_Chi_Minh', 'America/Los_Angeles'):
        with conn.cursor() as cur:
            cur.execute(f"SET TIME ZONE '{tz}'")
            cur.execute(f"SELECT extract(epoch FROM observation_time), observation_date FROM {S}.observation_staging")
            e, d = cur.fetchone()
            epochs.add(float(e))
            assert d is None
    with conn.cursor() as cur:
        cur.execute('RESET TIME ZONE')
        cur.execute(f"SELECT value::text, depth_m::text, pg_typeof(observation_time)::text, pg_typeof(value)::text FROM {S}.observation_staging")
        out['numeric_roundtrip'] = list(cur.fetchone())
    assert len(epochs) == 1 and out['numeric_roundtrip'][:2] == ['0.1', '0.5'], (epochs, out)
    pl.load(conn, S, [rec(1.0, station_id='QA_DATE', observation_date='2026-01-05')])
    with conn.cursor() as cur:
        cur.execute("SET TIME ZONE 'Pacific/Kiritimati'")
        cur.execute(f"SELECT observation_date::text FROM {S}.observation_staging WHERE station_id = 'QA_DATE'")
        assert cur.fetchone()[0] == '2026-01-05', 'date-only value shifted with session time zone'
        cur.execute('RESET TIME ZONE')
    rejected = {}
    base = "INSERT INTO {S}.observation_staging (station_id, observation_time, observation_date, time_precision, parameter, value, unit, aggregation_type, source_id, data_type, source_file, source_row_number, source_sha256, observation_key, record_key, version) VALUES ('c', {t}, {d}, 'date_only', 'p', {v}, 'u', 'a', 's', 'OBSERVED', 'f', 1, '{sha}', 'ok', '{rk}', 1)"
    for name, (t, d, v, sha) in {'both_time_and_date': ("now()", "'2026-01-05'", '1', SHA), 'neither_time_nor_date': ('NULL', 'NULL', '1', SHA),
                                  'nan_value': ('NULL', "'2026-01-05'", "'NaN'::numeric", SHA), 'bad_sha': ('NULL', "'2026-01-05'", '1', 'xyz')}.items():
        try:
            with conn.cursor() as cur:
                cur.execute(base.format(S=S, t=t, d=d, v=v, sha=sha, rk=f'rk-{name}'))
            raise AssertionError(f'{name} accepted')
        except psycopg.errors.CheckViolation:
            rejected[name] = 'CheckViolation'
    out['rejected'] = rejected
    # NULL semantics in UNIQUE
    with conn.cursor() as cur:
        cur.execute(f"INSERT INTO {S}.null_unique_demo VALUES ('s', '2026-01-05', NULL)")
        cur.execute(f"INSERT INTO {S}.null_unique_demo VALUES ('s', '2026-01-05', NULL)")  # allowed: NULLs are distinct by default
        cur.execute(f"SELECT count(*) FROM {S}.null_unique_demo")
        out['null_unique_default_duplicates_allowed'] = cur.fetchone()[0] == 2
    assert out['null_unique_default_duplicates_allowed']
    if args.version_num >= 150000:
        try:
            with conn.cursor() as cur:
                cur.execute(f"CREATE UNIQUE INDEX uq_demo_nnd ON {S}.null_unique_demo (station_id, observation_date, depth_m) NULLS NOT DISTINCT")
            out['nulls_not_distinct'] = 'index created although duplicates exist?'
        except psycopg.errors.UniqueViolation:
            out['nulls_not_distinct'] = 'NULLS NOT DISTINCT (PG15+) would reject the duplicate; record_key hashing makes identity independent of it'
    return out


SCENARIOS = [('1 first load', sc1_first_load), ('2 rerun does not duplicate', sc2_rerun), ('3 one source row -> several parameters', sc3_multi_parameter_one_source_row),
             ('4 same-day events (discriminator vs none)', sc4_same_day_two_events), ('5 several depths', sc5_multi_depth), ('6 NULL time/depth', sc6_nulls),
             ('7 republished in another document / source', sc7_republished), ('8 correction + ordered republication', sc8_correction),
             ('9 two concurrent writers (independent connections)', sc9_concurrent_writers), ('10 two writers, same / different correction', sc10_concurrent_corrections),
             ('11+12 mid-transaction failure, rollback, retry', sc11_12_rollback_and_retry), ('13 FK and correction-history integrity', sc13_fk_and_history),
             ('14 timestamp/timezone/numeric/constraints/NULL-unique', sc14_types_and_constraints)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--host', default='127.0.0.1')
    ap.add_argument('--port', default='5432')
    ap.add_argument('--user', required=True)
    ap.add_argument('--schema', default='qa_observation_loader_20261203')
    ap.add_argument('--create-schema', action='store_true')
    ap.add_argument('--preflight-only', action='store_true')
    ap.add_argument('--keep', action='store_true', help='do not drop the QA objects afterwards')
    ap.add_argument('--use-existing-schema', action='store_true', help='schema was pre-created EMPTY by an admin with USAGE,CREATE granted to this role: this run creates/drops only its own tables, never the schema')
    ap.add_argument('--allow-superuser', action='store_true')
    args = ap.parse_args()
    S = pl.check_schema(args.schema)
    run_id = uuid.uuid4().hex[:12]
    tag = f'qa_loader_run:{run_id}'
    ev = dict(run_id=run_id, schema=S, started=time.strftime('%Y-%m-%d %H:%M:%S%z'))
    conn = connect(args)
    ev['preflight'], problems = preflight(conn, args)
    ev['preflight_problems'] = problems
    args.version_num = ev['preflight']['server_version_num']
    print(json.dumps(ev['preflight'], indent=1, default=str))
    if problems:
        print('BLOCKER:', problems)
        sys.exit(3)
    exists = q1(conn, 'SELECT count(*) FROM pg_namespace WHERE nspname = %s', (S,))[0]
    ev['schema_pre_existing'] = bool(exists)
    if exists and not args.use_existing_schema:
        print(f'BLOCKER: schema {S} already exists; use --use-existing-schema only if an admin pre-created it empty for this test')
        sys.exit(3)
    if exists:
        n_objs = q1(conn, 'SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = %s', (S,))[0]
        owner, can_use, can_create = q1(conn, "SELECT pg_get_userbyid(nspowner), has_schema_privilege(current_user, nspname, 'USAGE'), "
                                              "has_schema_privilege(current_user, nspname, 'CREATE') FROM pg_namespace WHERE nspname = %s", (S,))
        ev['existing_schema'] = dict(owner=owner, objects_before=n_objs, usage=can_use, create=can_create)
        print('existing schema:', ev['existing_schema'])
        if n_objs or not (can_use and can_create) or owner == ev['preflight']['current_user']:
            print('BLOCKER: existing schema must be EMPTY, owned by another role, with USAGE+CREATE for this role')
            sys.exit(3)
    elif not args.create_schema and not args.preflight_only:
        print(f'BLOCKER: schema {S} does not exist and --create-schema was not given')
        sys.exit(3)
    ev['business_snapshot_before'] = snapshot(conn, S)
    if args.preflight_only or not (args.create_schema or args.use_existing_schema):
        print('preflight done (no DDL executed)')
        (OUT_DIR / f'pg_acceptance_{S}_preflight.json').write_text(json.dumps(ev, indent=1, default=str), encoding='utf-8')
        return
    ddl = (HERE / 'ddl.sql').read_text(encoding='utf-8').replace('{schema}', S)
    try:
        with conn.cursor() as cur:
            if not exists:
                cur.execute(f'CREATE SCHEMA {S}')
                cur.execute(f"COMMENT ON SCHEMA {S} IS '{tag}'")
            cur.execute(ddl)
            if exists:  # schema belongs to the admin: tag this run's tables instead
                cur.execute(f"COMMENT ON TABLE {S}.observation_staging IS '{tag}'")
                cur.execute(f"COMMENT ON TABLE {S}.null_unique_demo IS '{tag}'")
    except psycopg.errors.InsufficientPrivilege as e:
        print('BLOCKER: account cannot create the QA schema:', e)
        sys.exit(3)
    ev['ddl'] = ddl
    results = []
    for name, fn in SCENARIOS:
        reset(conn, S)
        t0 = time.time()
        try:
            details = fn(conn, S, args)
            results.append(dict(scenario=name, passed=True, seconds=round(time.time() - t0, 2), details=details))
        except Exception as e:
            results.append(dict(scenario=name, passed=False, seconds=round(time.time() - t0, 2), error=repr(e), trace=traceback.format_exc(limit=4)))
        print(('PASS ' if results[-1]['passed'] else 'FAIL '), name)
    ev['scenarios'] = results
    ev['business_snapshot_after'] = snapshot(conn, S)
    b, a = ev['business_snapshot_before'], ev['business_snapshot_after']
    ev['business_schema_diff'] = {k: dict(before=b[k], after=a[k]) for k in b if b[k] != a[k]}
    ev['business_schemas_unchanged'] = not ev['business_schema_diff']
    ev['cleanup'] = 'kept (--keep)' if args.keep else 'pending'
    if not args.keep and exists:
        t1 = q1(conn, f"SELECT obj_description('{S}.observation_staging'::regclass, 'pg_class')")[0]
        if t1 == tag:
            with conn.cursor() as cur:
                cur.execute(f'DROP TABLE {S}.observation_staging, {S}.null_unique_demo')
            left = q1(conn, 'SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = %s', (S,))[0]
            ev['cleanup'] = f"dropped this run's 2 tables (tag {tag} matched); schema {S} left for the admin, objects remaining: {left}"
        else:
            ev['cleanup'] = f'NOT dropped: table comment {t1!r} != {tag!r}'
    elif not args.keep:
        owner_tag = q1(conn, "SELECT obj_description(oid, 'pg_namespace') FROM pg_namespace WHERE nspname = %s", (S,))[0]
        if owner_tag == tag:
            with conn.cursor() as cur:
                cur.execute(f'DROP SCHEMA {S} CASCADE')
            ev['cleanup'] = f'dropped {S} (tag {tag} matched)'
        else:
            ev['cleanup'] = f'NOT dropped: schema comment {owner_tag!r} != {tag!r}'
    ev['finished'] = time.strftime('%Y-%m-%d %H:%M:%S%z')
    (OUT_DIR / f'pg_acceptance_{S}.json').write_text(json.dumps(ev, indent=1, default=str), encoding='utf-8')
    print('business schemas unchanged:', ev['business_schemas_unchanged'], '| cleanup:', ev['cleanup'])
    sys.exit(0 if all(r['passed'] for r in results) else 1)


if __name__ == '__main__':
    main()
