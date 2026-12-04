"""Dry-run of the candidate observation layer through the idempotent staging loader FIXTURE (SQLite, in memory).
No PostgreSQL, no database file, nothing written outside round5/. Shows what real records do to the identity model:
insert / noop on rerun / quarantine (same key, different value, no discriminator), and which datasets are ready.
"""
import hashlib
import re
import sys
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import staging_loader as sl  # noqa: E402
import station_entity_model as m  # noqa: E402

ROOT, R5 = m.ROOT, m.R5
SRC = {
    'ec_unified_20261129': 'data/derived/ec_unified_20261129/ec_unified.csv',
    'gfz': 'data/research/source_discovery/new_data_search_20261029/gfz_apel_2024/2024-004_Apel_salinity_SONDOC_1996-2016.csv',
    'gfz_daily': 'data/staging/sondoc_20261203/sondoc_daily_research.csv',
    'xman_bulletins': 'outputs/data_acquisition_20261203/period_max_observations.csv',
    'jica_wup2004_table4_6': 'outputs/data_acquisition_20261203/round5/jica_table46_hourly.csv',
    'bdj_e105314_static': 'data/staging/research_20261203r5/bdj_e105314/file_919210.bin',
    'worldbank_p153544_batri': 'outputs/data_acquisition_20261203/round5/worldbank_batri_table2_9.csv',
    'nammangthit_siwrp_week03_2026': 'data/staging/nammangthit_20261203/observations.csv',
}
SHA = {k: hashlib.sha256((ROOT / v).read_bytes()).hexdigest() for k, v in SRC.items()}  # self-computed, NOT publisher checksums


def sha_for(ds):
    if ds.startswith('gfz_4_4_2024_004_daily'):
        return SHA['gfz_daily']
    if ds.startswith('gfz'):
        return SHA['gfz']
    return SHA.get(ds, SHA['ec_unified_20261129'] if ds.endswith('_20261129') or ds.startswith(('mrc', 'new_data')) else None)


df = pd.read_csv(R5 / 'observations_candidate.csv', low_memory=False)
recs, skipped = [], []
for i, r in enumerate(df.itertuples(index=False), 1):
    ds = r.source_dataset
    sha = SHA['ec_unified_20261129'] if ds in ('mrc_raw', 'mrc_inventory_20261129', 'odm_salinity_20261129', 'nchmf_salinity_20261129',
                                                'tiengiang_dry_bulletins_20261129', 'tiengiang_dry_notices_20261129', 'new_data_search_20261029') else sha_for(ds)
    if not sha or pd.isna(r.value_native):
        skipped.append((ds, 'no source hash' if not sha else 'no value'))
        continue
    t = r.observation_time_local if isinstance(r.observation_time_local, str) and r.observation_time_local else None
    when_time = f'{r.observation_date}T{t}:00+07:00' if t and len(t) == 5 else (f'{r.observation_date}T{t}+07:00' if t else None)
    m_row = re.search(r'(\d+)(?:[:@]|$)', str(r.source_record_id).split('#')[-1])
    disc = None
    if ds == 'bdj_e105314_static':
        disc = str(r.source_record_id).split(':', 1)[-1]
    try:
        depth = float(r.depth_m) if str(r.depth_m) not in ('', 'nan', 'surface') else None
    except ValueError:
        depth = None
    recs.append((ds, sl.Record(station_id=str(r.source_station_id), parameter=str(r.parameter), unit=str(r.unit_native),
                               aggregation_type=str(r.statistic), source_id=ds,
                               data_type='OBSERVED' if r.parameter_family.endswith('MEASURED') else 'REPORTED_BULLETIN',
                               source_file=str(r.source_record_id).split('#')[0], source_row_number=int(m_row.group(1)) if m_row else i,
                               source_sha256=sha, value=float(r.value_native),
                               observation_time=when_time if when_time else None, observation_date=None if when_time else str(r.observation_date)[:10],
                               time_precision='instant_with_offset' if when_time else ('month_only' if len(str(r.observation_date)) == 7 else 'date_only'),
                               depth_m=depth, event_discriminator=disc)))

conn = sl.connect()
report = []
for ds in sorted({d for d, _ in recs}):
    batch = [x for d, x in recs if d == ds]
    first = sl.load(conn, batch)
    again = sl.load(conn, batch)
    sample = sl._batch_conflicts(batch)
    report.append(dict(dataset=ds, records=len(batch), first_insert=first['insert'], first_noop=first['noop'], first_quarantine=first['quarantine'],
                       rerun_insert=again['insert'], rerun_noop=again['noop'], rerun_quarantine=again['quarantine'],
                       idempotent_rerun=again['insert'] == 0 and again['supersede'] == 0,
                       quarantine_example=sample[0][1][:120] if sample else ''))
rep = pd.DataFrame(report)
rep['ready_for_postgres_staging_after_review'] = (rep.first_quarantine == 0) & rep.idempotent_rerun
rep['blocking_issue'] = rep.apply(lambda x: ('identity ambiguity: ' + x.quarantine_example) if x.first_quarantine else
                                  ('NO source discriminator needed' if False else ''), axis=1)
rep.to_csv(R5 / 'postgres_readiness_dryrun.csv', index=False, encoding='utf-8')
print(rep.drop(columns=['quarantine_example']).to_string(index=False))
print('skipped:', pd.Series([s for s in skipped]).value_counts().to_dict() if skipped else 'none')
print('cross-source duplicate observation keys in fixture:', len(sl.cross_source_duplicates(conn)))
