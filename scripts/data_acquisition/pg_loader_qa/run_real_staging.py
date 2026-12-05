"""Real-data STAGING pilot / full load into the isolated QA schema of dongthap_gis_acc (no business schema, no main DB).

  python -X utf8 -I scripts/data_acquisition/pg_loader_qa/run_real_staging.py --user webgis_loader_qa --mode pilot
  python -X utf8 -I scripts/data_acquisition/pg_loader_qa/run_real_staging.py --user webgis_loader_qa --mode full
  python -X utf8 -I scripts/data_acquisition/pg_loader_qa/run_real_staging.py --user webgis_loader_qa --mode verify

Password: libpq reads pgpass (PGPASSFILE); this script never reads or prints it. Tables are NEVER dropped by this script.
Rights gate (default): load only (a) sources with an open licence (GFZ CC BY 4.0, BDJ CC0) and (b) series already held in the project's own
locked ec_unified (no new storage exposure). Newly collected public-document sources whose storage/redistribution terms are unconfirmed
(XMAN, JICA, Nam Mang Thit, World Bank) are DEFERRED unless --include-rights-unconfirmed is passed after the owner confirms.
Conflicting rows (42) go to observation_conflict_qa, never to the research staging table.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
import re
import sys
import time
import uuid
from pathlib import Path

import pandas as pd
import psycopg

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
import run_acceptance as ra  # noqa: E402  (connect/preflight/snapshot helpers)
import staging_loader_pg as pl  # noqa: E402

ROOT = HERE.parents[2]
R5 = ROOT / 'outputs/data_acquisition_20261203/round5'
T = 'observation_research_staging'
BATCH = 2000
EC_UNIFIED_DS = {'mrc_raw', 'mrc_inventory_20261129', 'odm_salinity_20261129', 'nchmf_salinity_20261129', 'tiengiang_dry_bulletins_20261129',
                 'tiengiang_dry_notices_20261129', 'new_data_search_20261029'}
OPEN_DS = {'gfz_4_4_2024_004', 'gfz_4_4_2024_004_daily_derived', 'bdj_e105314_static'}
UNCONFIRMED_DS = {'xman_bulletins', 'jica_wup2004_table4_6', 'nammangthit_siwrp_week03_2026', 'worldbank_p153544_batri'}
SRC_FILE = {
    'ec': 'data/derived/ec_unified_20261129/ec_unified.csv',
    'gfz_4_4_2024_004': 'data/research/source_discovery/new_data_search_20261029/gfz_apel_2024/2024-004_Apel_salinity_SONDOC_1996-2016.csv',
    'gfz_4_4_2024_004_daily_derived': 'data/staging/sondoc_20261203/sondoc_daily_research.csv',
    'xman_bulletins': 'outputs/data_acquisition_20261203/period_max_observations.csv',
    'jica_wup2004_table4_6': 'outputs/data_acquisition_20261203/round5/jica_table46_hourly.csv',
    'bdj_e105314_static': 'data/staging/research_20261203r5/bdj_e105314/file_919210.bin',
    'worldbank_p153544_batri': 'outputs/data_acquisition_20261203/round5/worldbank_batri_table2_9.csv',
    'nammangthit_siwrp_week03_2026': 'data/staging/nammangthit_20261203/observations.csv',
}
_sha_cache = {}


def sha_of(ds):
    key = 'ec' if ds in EC_UNIFIED_DS else ds
    if key not in _sha_cache:
        h = hashlib.sha256()
        with open(ROOT / SRC_FILE[key], 'rb') as f:
            for b in iter(lambda: f.read(1 << 20), b''):
                h.update(b)
        _sha_cache[key] = h.hexdigest()  # self-computed hash of the staged file, NOT a publisher checksum
    return _sha_cache[key]


def nn(x):
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return None
    if isinstance(x, str) and x.strip() == '':
        return None
    return x


def fnum(x):
    x = nn(x)
    try:
        return None if x is None else float(x)
    except (TypeError, ValueError):
        return None


def tz_status(ds, has_time):
    if not has_time:
        return None
    if ds.startswith('gfz'):
        return 'ASSUMED_UTC+7 (source does not declare a time zone)'
    if ds in EC_UNIFIED_DS:
        return 'LOCAL_CLOCK_UTC+7 (ec_unified convention)'
    return 'LOCAL_CLOCK_UTC+7_ASSUMED'


def to_record(r, line_no):
    """layer row (namedtuple/Series) -> PgRecord, or (None, reason) when the row cannot be represented without inventing data."""
    ds = r['source_dataset']
    val = fnum(r['value_native'])
    if val is None:
        return None, 'no numeric value'
    date = str(r['observation_date'])[:10] if len(str(r['observation_date'])) >= 10 else (str(r['observation_date']) + '-01')
    t = nn(r['observation_time_local'])
    if ds in ('mrc_raw', 'mrc_inventory_20261129') or r['observation_class'] == 'D':
        t = None  # MRC monthly samples carry a date only; a 00:00 stamp is not evidence of a sampling hour
    if t is not None:
        t = str(t)
        t = t + ':00' if len(t) == 5 else t
    m_row = re.search(r'#L?(\d+)', str(r['source_record_id']))
    row_num = int(m_row.group(1)) if m_row else int(r['_row'])
    disc = None
    if ds == 'bdj_e105314_static':
        disc = str(r['source_record_id']).split(':', 1)[-1]
    elif r['observation_class'] == 'E':
        disc = str(nn(r['period_start']) or '')
    depth = fnum(r['depth_m']) if str(r['depth_m']) not in ('surface', '') else None
    if ds.startswith('gfz_4_4_2024_004_daily'):
        dtype = 'DERIVED_FROM_OBSERVED'
    elif r['parameter_family'].endswith('MEASURED'):
        dtype = 'OBSERVED'
    else:
        dtype = 'REPORTED_BULLETIN'
    prec = 'instant_with_offset' if t else ('period_dates_only' if r['observation_class'] == 'E' else ('month_only' if len(str(r['observation_date'])) == 7 else 'date_only'))
    extra = dict(observation_id=r['observation_id'], canonical_entity_id=nn(r['canonical_entity_id']), series_link_basis=nn(r['series_link_basis']),
                 observation_class=r['observation_class'], parameter_family=r['parameter_family'],
                 value_ec_ms_m_in_ec_unified=fnum(r['value_ec_mS_m_in_ec_unified']), unit_derived='derived from ec_unified' in str(r['unit_native']),
                 row_status='DERIVED_FROM_RAW' if 'derived' in ds else 'NORMALIZED_SOURCE', measured_side=nn(r['measured_side']),
                 sampling_position=nn(r['sampling_position']), depth_label=nn(r['depth_m']) if depth is None and nn(r['depth_m']) else None,
                 period_start=str(r['period_start'])[:10] if nn(r['period_start']) else None, period_end=str(r['period_end'])[:10] if nn(r['period_end']) else None,
                 source_lat=fnum(r['source_lat']), source_lon=fnum(r['source_lon']), coord_link_note=nn(r['coord_link_note']),
                 representative_coordinate_applied=bool(r['representative_coordinate_applied']), source_chainage_km=fnum(r['source_chainage_km']),
                 support_km=fnum(r['support_km']), support_km_basis=nn(r['support_km_basis']), branch=nn(r['branch']), branch_link_status=nn(r['branch_link_status']),
                 branch_conflict_note=nn(r['branch_conflict_note']), coordinate_tier=r['coordinate_tier'], rights_status=r['rights_status'],
                 provenance=r['provenance'], time_zone_status=tz_status(ds, t is not None))
    rec = pl.PgRecord(station_id=str(r['source_station_id']), parameter=str(r['parameter']), unit=str(r['unit_native']), aggregation_type=str(r['statistic']),
                      source_id=ds, data_type=dtype, source_file=str(r['source_record_id']).split('#')[0], source_row_number=row_num, source_sha256=sha_of(ds),
                      value=val, observation_time=f'{date}T{t}+07:00' if t else None, observation_date=None if t else date, time_precision=prec,
                      depth_m=depth, event_discriminator=disc, quality_flag=str(r['quality_flag']), extra=extra)
    return rec, None


def load_layer():
    df = pd.read_csv(R5 / 'observations_candidate.csv', low_memory=False)
    df['_row'] = range(2, len(df) + 2)  # CSV line number of the candidate layer (stable provenance inside the layer)
    cls = pd.read_csv(R5 / 'observation_conflict_classification.csv')
    conflict = {}
    for _, c in cls.iterrows():
        for rid in str(c.source_record_ids).split(';'):
            conflict[rid] = c
    df['is_conflict'] = df.quality_flag.astype(str).str.startswith('IDENTITY_CONFLICT')
    return df, conflict


def classify(df, include_unconfirmed, allowed=()):
    deferred_mask = df.source_dataset.isin(UNCONFIRMED_DS - set(allowed)) & (not include_unconfirmed)
    return df.is_conflict, deferred_mask & ~df.is_conflict


def table_exists(conn, S, name):
    return ra.q1(conn, "select count(*) from pg_class c join pg_namespace n on n.oid=c.relnamespace where n.nspname=%s and c.relname=%s", (S, name))[0] == 1


def ensure_tables(conn, S):
    have = table_exists(conn, S, T)
    n_obj = ra.q1(conn, "select count(*) from pg_class c join pg_namespace n on n.oid=c.relnamespace where n.nspname=%s", (S,))[0]
    if have:
        return 'existing'
    if n_obj:
        raise SystemExit(f'BLOCKER: schema {S} contains {n_obj} foreign objects and not {T}; refusing to guess')
    ddl = (HERE / 'ddl_real.sql').read_text(encoding='utf-8').replace('{schema}', S)
    with conn.cursor() as cur:
        cur.execute(ddl)
        cur.execute(f"COMMENT ON TABLE {S}.{T} IS 'real-data research staging (QA schema) - not a business table'")
    return 'created'


def table_stats(conn, S):
    n = ra.q1(conn, f'select count(*) from {S}.{T}')[0]
    h = ra.q1(conn, f"""select md5(coalesce(string_agg(md5(concat_ws('|', record_key, version, value::text, observation_time::text, observation_date::text, unit, parameter,
                         aggregation_type, canonical_entity_id, coordinate_tier, quality_flag, rights_status, provenance, branch, support_km::text, source_lat::text)), '' order by record_key, version), ''))
                         from {S}.{T}""")[0]
    return dict(rows=n, content_md5=h)


def load_batches(conn, S, recs):
    tot = dict(insert=0, noop=0, supersede=0, quarantine=0, retries=0)
    for i in range(0, len(recs), BATCH):
        st = pl.load(conn, S, recs[i:i + BATCH], table=T)
        for k in tot:
            tot[k] += st[k]
    return tot


def load_conflicts(conn, S, df, conflict):
    c = df[df.is_conflict]
    rows = []
    for _, r in c.iterrows():
        g = conflict[r.source_record_id]
        rows.append((r.observation_id, r.source_dataset, r.source_station_id, str(r.observation_date), nn(r.observation_time_local), r.statistic, r.parameter, fnum(r.value_native),
                     r.unit_native, r.source_record_id, int(g.conflict_group), g.classification, g.evidence, g.handling))
    with conn.transaction():
        with conn.cursor() as cur:
            n_new = 0
            for row in rows:
                cur.execute(f"""INSERT INTO {S}.observation_conflict_qa (observation_id, source_dataset, source_station_id, observation_date, observation_time_local, statistic, parameter,
                                value_native, unit_native, source_record_id, conflict_group, classification, evidence, handling)
                                VALUES (%s,%s,%s,%s,%s,%s,%s,%s::numeric,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING conflict_row_id""", row)
                n_new += cur.fetchone() is not None
    return dict(conflict_rows=len(rows), newly_inserted=n_new)


CMP = ['station_id', 'parameter', 'unit', 'aggregation_type', 'source_id', 'data_type', 'source_sha256', 'time_precision', 'quality_flag', 'depth_m', 'event_discriminator']


def same(v, g):
    if v is None or g is None:
        return v is None and g is None
    if isinstance(v, bool) or isinstance(g, bool):
        return bool(v) == bool(g)
    if isinstance(v, (int, float)):
        return abs(float(g) - float(v)) < 1e-9
    return str(v) == str(g)


def verify_rows(conn, S, idx_to_rec):
    """Compare each expected record (built from the layer) with the PostgreSQL row, field by field."""
    ids = [rec.extra['observation_id'] for rec in idx_to_rec]
    got = {}
    with conn.cursor(row_factory=psycopg.rows.dict_row) as cur:
        for i in range(0, len(ids), 5000):
            cur.execute(f"""select *, extract(epoch from observation_time) as epoch, observation_date::text as odate, period_start::text as ps, period_end::text as pe
                            from {S}.{T} where observation_id = any(%s) and superseded_at is null""", (ids[i:i + 5000],))
            for r in cur.fetchall():
                got[r['observation_id']] = r
    bad = []
    for rec in idx_to_rec:
        oid = rec.extra['observation_id']
        r = got.get(oid)
        if r is None:
            bad.append((oid, 'missing in PostgreSQL'))
            continue
        for f in CMP:
            e, g = getattr(rec, f), r[f]
            if f == 'depth_m':
                ok = (e is None and g is None) or (e is not None and g is not None and abs(float(g) - float(e)) < 1e-9)
            elif f == 'source_sha256':
                ok = e == g
            else:
                ok = (e == g) or (e is None and g is None)
            if not ok:
                bad.append((oid, f'{f}: expected {e!r} got {g!r}'))
        if abs(float(r['value']) - float(rec.value)) > 1e-9:
            bad.append((oid, f"value expected {rec.value} got {r['value']}"))
        if rec.observation_date:
            if r['odate'] != rec.observation_date or r['observation_time'] is not None:
                bad.append((oid, f"date {rec.observation_date} vs {r['odate']}"))
        else:
            from datetime import datetime
            exp = datetime.fromisoformat(rec.observation_time).timestamp()
            if r['epoch'] is None or abs(float(r['epoch']) - exp) > 0.5:
                bad.append((oid, f'time {rec.observation_time} vs epoch {r["epoch"]}'))
        for k, v in rec.extra.items():
            if k == 'observation_id':
                continue
            g = r['ps'] if k == 'period_start' else (r['pe'] if k == 'period_end' else r[k])
            if not same(v, g):
                bad.append((oid, f'{k}: expected {v!r} got {g!r}'))
    return dict(checked=len(idx_to_rec), mismatches=len(bad), examples=bad[:15])


def pilot_sample(df_ok, per_stratum=4, cap_per_dataset=70):
    d = df_ok.copy()
    d['linked'] = d.canonical_entity_id.fillna('') != ''
    d['unit_derived_flag'] = d.unit_native.astype(str).str.contains('derived from ec_unified')
    d = d.sort_values('observation_id')
    parts = []
    for _, g in d.groupby(['source_dataset', 'coordinate_tier', 'observation_class', 'statistic', 'linked'], sort=True):
        parts.append(g.head(per_stratum))
    s = pd.concat(parts)
    s = s.groupby('source_dataset', group_keys=False).head(cap_per_dataset)
    return s


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--user', required=True)
    ap.add_argument('--host', default='127.0.0.1')
    ap.add_argument('--port', default='5432')
    ap.add_argument('--schema', default='qa_observation_loader_20261203')
    ap.add_argument('--mode', choices=['pilot', 'full', 'verify'], required=True)
    ap.add_argument('--include-rights-unconfirmed', action='store_true')
    ap.add_argument('--allow-superuser', action='store_true')
    ap.add_argument('--allow-datasets', nargs='*', default=[], help='deferred datasets whose internal-research use now has a recorded basis')
    a = ap.parse_args()
    if set(a.allow_datasets) - UNCONFIRMED_DS:
        raise SystemExit(f'unknown dataset in --allow-datasets: {set(a.allow_datasets) - UNCONFIRMED_DS}')
    S = pl.check_schema(a.schema)
    conn = ra.connect(a)
    info, problems = ra.preflight(conn, a)
    if problems:
        print('BLOCKER', problems)
        sys.exit(3)
    run_id = uuid.uuid4().hex[:12]
    ev = dict(run_id=run_id, mode=a.mode, started=time.strftime('%Y-%m-%d %H:%M:%S%z'), server=info['server_version'], user=info['current_user'], database=info['current_database'],
              include_rights_unconfirmed=a.include_rights_unconfirmed)
    ev['business_snapshot_before'] = ra.snapshot(conn, S)
    ev['tables'] = ensure_tables(conn, S)
    df, conflict = load_layer()
    allowed = set(a.allow_datasets)
    flag = df.source_dataset.isin(allowed)
    df.loc[flag, 'rights_status'] = df.loc[flag, 'rights_status'].astype(str) + '; INTERNAL_RESEARCH_ONLY, attribution required, no redistribution or public API'
    ev['allowed_deferred_datasets'] = sorted(allowed)
    old_md5_sql = f"select count(*), md5(coalesce(string_agg(md5(t::text), '' order by staging_id), '')) from {S}.{T} t where not (source_id = any(%s))"
    ev['pre_existing_rows_fingerprint_before'] = list(ra.q1(conn, old_md5_sql, (sorted(allowed),)))
    is_conf, is_def = classify(df, a.include_rights_unconfirmed, allowed)
    ok = df[~is_conf & ~is_def]
    recs, rejected = [], []
    for _, r in ok.iterrows():
        rec, why = to_record(r, 0)
        (recs if rec else rejected).append(rec if rec else (r.observation_id, why))
    ev['pre_existing_rows_from_earlier_runs'] = ra.q1(conn, f'select count(*) from {S}.{T}')[0] if table_exists(conn, S, T) else 0
    import staging_loader as sl
    by_key = {}
    for r_ in recs:
        by_key.setdefault(sl.record_key(r_), []).append(r_)
    dup_groups = [g for g in by_key.values() if len(g) > 1]
    ev['in_input_identical_duplicates'] = [dict(record_key=sl.record_key(g[0])[:12], observation_ids=[x.extra['observation_id'] for x in g], values=[x.value for x in g],
                                                 same_value=len({x.value for x in g}) == 1, source_records=[(x.source_file, x.source_row_number) for x in g]) for g in dup_groups]
    n_collapsed = sum(len(g) - 1 for g in dup_groups if len({x.value for x in g}) == 1)
    recs = [g[0] for g in by_key.values()] if all(len({x.value for x in g}) == 1 for g in dup_groups) else recs
    ev['reconciliation_input'] = dict(input=len(df), conflicts_to_qa=int(is_conf.sum()), deferred_rights=int(is_def.sum()), rejected_before_load=len(rejected), eligible_records=len(recs) + n_collapsed, unique_records_after_identical_dedup=len(recs), identical_duplicates_collapsed=n_collapsed)
    ev['deferred_by_dataset'] = df[is_def].source_dataset.value_counts().to_dict()
    if a.mode == 'pilot':
        sample = pilot_sample(ok)
        sample_ids = set(sample.observation_id)
        recs = [r for r in recs if r.extra['observation_id'] in sample_ids]
        ev['pilot_sample'] = dict(rows=len(recs), by_dataset=sample.source_dataset.value_counts().to_dict(),
                                  by_tier=sample.coordinate_tier.value_counts().to_dict(), by_class=sample.observation_class.value_counts().to_dict(),
                                  requested_groups_missing_for_rights=sorted(UNCONFIRMED_DS) if not a.include_rights_unconfirmed else [])
    before = table_stats(conn, S)
    t0 = time.time()
    if a.mode in ('pilot', 'full'):
        ev['load_1'] = load_batches(conn, S, recs)
        ev['seconds_1'] = round(time.time() - t0, 1)
        mid = table_stats(conn, S)
        ev['load_2_rerun'] = load_batches(conn, S, recs)
        after = table_stats(conn, S)
        ev['table_before'], ev['table_after_load1'], ev['table_after_load2'] = before, mid, after
        ev['idempotent_rerun'] = (mid == after) and ev['load_2_rerun']['insert'] == 0 and ev['load_2_rerun']['supersede'] == 0
        if a.mode == 'full':
            ev['conflict_qa'] = load_conflicts(conn, S, df, conflict)
    cur_stats = table_stats(conn, S)
    ev['table_final'] = cur_stats
    # ---- verification: pilot = every row; full/verify = every row too (field by field) plus aggregate checks
    ev['verification'] = verify_rows(conn, S, recs if a.mode != 'verify' else recs)
    if a.mode in ('full', 'verify'):
        q = lambda sql, p=None: (conn.execute(sql, p).fetchall())
        by_ds = {r[0]: r[1] for r in q(f'select source_id, count(*) from {S}.{T} where superseded_at is null group by 1')}
        exp_ds = pd.Series([r.source_id for r in recs]).value_counts().to_dict()
        ev['checks'] = dict(
            rows_by_dataset_match=by_ds == exp_ds, rows_by_dataset=by_ds,
            duplicate_current_record_keys=q(f'select count(*) from (select record_key from {S}.{T} where superseded_at is null group by 1 having count(*)>1) t')[0][0],
            duplicate_observation_ids=q(f'select count(*) from (select observation_id from {S}.{T} group by 1 having count(*)>1) t')[0][0],
            history_invariant_violations=len(pl.invariants(conn, S, T)),
            null_provenance=q(f"select count(*) from {S}.{T} where provenance is null or btrim(provenance)=''")[0][0],
            null_entity_rows=q(f'select count(*) from {S}.{T} where canonical_entity_id is null')[0][0],
            expected_null_entity_rows=int(sum(1 for r in recs if r.extra['canonical_entity_id'] is None)),
            value_ranges=[list(map(str, r)) for r in q(f'select parameter_family, unit, count(*), min(value), max(value), count(*) filter (where value<0) from {S}.{T} group by 1,2 order by 1,2')],
            time_ranges=[list(map(str, r)) for r in q(f"select source_id, min(coalesce(observation_date, observation_time::date)), max(coalesce(observation_date, observation_time::date)) from {S}.{T} group by 1 order by 1")],
            tier_counts={r[0]: r[1] for r in q(f'select coordinate_tier, count(*) from {S}.{T} group by 1')},
            class_counts={r[0]: r[1] for r in q(f'select observation_class, count(*) from {S}.{T} group by 1')},
            value_sum_by_dataset={r[0]: float(r[1]) for r in q(f'select source_id, sum(value) from {S}.{T} group by 1')},
            expected_value_sum_by_dataset=pd.Series({k: sum(r.value for r in recs if r.source_id == k) for k in {r.source_id for r in recs}}).to_dict(),
            param_unit_combos=[list(map(str, r)) for r in q(f'select source_id, parameter, unit, aggregation_type, count(*) from {S}.{T} group by 1,2,3,4 order by 1,2,3,4')])
        ev['checks']['value_sums_match'] = all(abs(ev['checks']['value_sum_by_dataset'].get(k, 0) - v) <= 1e-6 * max(1, abs(v)) for k, v in ev['checks']['expected_value_sum_by_dataset'].items())
        ev['checks']['tier_counts_match'] = ev['checks']['tier_counts'] == pd.Series([r.extra['coordinate_tier'] for r in recs]).value_counts().to_dict()
        ev['checks']['class_counts_match'] = ev['checks']['class_counts'] == pd.Series([r.extra['observation_class'] for r in recs]).value_counts().to_dict()
        random.seed(20261203)
        ev['sample_500_compare'] = verify_rows(conn, S, random.sample(recs, min(500, len(recs))))
    if a.mode in ('full', 'verify'):
        loaded_total = ra.q1(conn, f'select count(*) from {S}.{T} where superseded_at is null')[0]
        qa_rows = ra.q1(conn, f'select count(*) from {S}.observation_conflict_qa')[0]
        ri = ev['reconciliation_input']
        rec_ = dict(input=len(df), loaded=loaded_total, deduplicated=ri['identical_duplicates_collapsed'], quarantined=qa_rows, deferred=ri['deferred_rights'], rejected=ri['rejected_before_load'])
        rec_['closes'] = rec_['input'] == rec_['loaded'] + rec_['deduplicated'] + rec_['quarantined'] + rec_['deferred'] + rec_['rejected']
        ev['reconciliation'] = rec_
    if a.mode == 'pilot':
        ev['reconciliation'] = dict(input=len(recs), loaded=ev['load_1']['insert'], deduplicated=ev['load_1']['noop'], quarantined=ev['load_1']['quarantine'])
    ev['pre_existing_rows_fingerprint_after'] = list(ra.q1(conn, old_md5_sql, (sorted(allowed),)))
    ev['pre_existing_rows_unchanged'] = ev['pre_existing_rows_fingerprint_before'] == ev['pre_existing_rows_fingerprint_after']
    after_snap = ra.snapshot(conn, S)
    b = ev['business_snapshot_before']
    ev['business_schema_diff'] = {k: dict(before=b[k], after=after_snap[k]) for k in b if b[k] != after_snap[k]}
    ev['business_schemas_unchanged'] = not ev['business_schema_diff']
    ev['finished'] = time.strftime('%Y-%m-%d %H:%M:%S%z')
    out = R5 / (f'real_staging_{a.mode}_report.json' if not allowed else f'real_staging_{a.mode}_plus_{"_".join(sorted(allowed))}_report.json')
    out.write_text(json.dumps(ev, indent=1, default=str), encoding='utf-8')
    show = {k: ev[k] for k in ev if k not in ('business_snapshot_before', 'checks', 'verification', 'sample_500_compare', 'deferred_by_dataset')}
    print(json.dumps(show, indent=1, default=str)[:6000])
    print('verification:', {k: ev['verification'][k] for k in ('checked', 'mismatches')})
    if 'checks' in ev:
        c = ev['checks']
        print({k: c[k] for k in ('rows_by_dataset_match', 'duplicate_current_record_keys', 'duplicate_observation_ids', 'history_invariant_violations', 'null_provenance', 'value_sums_match', 'tier_counts_match', 'class_counts_match')})
        print('sample500:', ev['sample_500_compare']['checked'], ev['sample_500_compare']['mismatches'])
    print('pre-existing rows unchanged:', ev['pre_existing_rows_unchanged'], ev['pre_existing_rows_fingerprint_after'][0])
    print('business schemas unchanged:', ev['business_schemas_unchanged'], '| report:', out)


if __name__ == '__main__':
    main()
