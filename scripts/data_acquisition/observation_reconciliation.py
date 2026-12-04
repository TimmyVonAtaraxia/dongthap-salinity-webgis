"""Reconciliation of the candidate observation layer (read-only): row accounting, GFZ count reconciliation, conflict
classification, and a source/ETL hash register. Never edits or deletes source data.

Outputs (round5/): observation_reconciliation_36926.csv, gfz_reconciliation.csv, observation_conflict_classification.csv,
source_hash_register.csv
"""
import hashlib
import json
import sys
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import station_entity_model as m  # noqa: E402

ROOT, R5 = m.ROOT, m.R5
d = pd.read_csv(R5 / 'observations_candidate.csv', low_memory=False)
q = d.quality_flag.astype(str)
d['row_status'] = 'NORMALIZED_SOURCE'
d.loc[d.source_dataset.str.contains('derived'), 'row_status'] = 'DERIVED_FROM_RAW'
d.loc[q.str.startswith('IDENTITY_CONFLICT'), 'row_status'] = 'CONFLICT'
d['unit_derived'] = d.unit_native.astype(str).str.contains('derived from ec_unified')
d['no_usable_coordinate'] = d.coordinate_tier == 'UNPLACED'
d['chainage_only'] = d.coordinate_tier == 'SOURCE_CHAINAGE'
d['survey_gps_not_station'] = d.coordinate_tier == 'SURVEY_GPS'
d['spatial_eligible'] = (d.row_status != 'CONFLICT') & d.coordinate_tier.isin(['STRICT', 'RESEARCH', 'RESEARCH_CANDIDATE']) & d.support_km.notna() & (d.support_km.astype(str) != '')
rec = d.groupby('source_dataset').agg(
    rows_in_layer=('observation_id', 'size'),
    normalized_source=('row_status', lambda s: (s == 'NORMALIZED_SOURCE').sum()),
    derived_from_raw=('row_status', lambda s: (s == 'DERIVED_FROM_RAW').sum()),
    conflict=('row_status', lambda s: (s == 'CONFLICT').sum()),
    unit_derived_g_per_L=('unit_derived', 'sum'),
    no_usable_coordinate=('no_usable_coordinate', 'sum'),
    chainage_only=('chainage_only', 'sum'),
    survey_gps_not_station=('survey_gps_not_station', 'sum'),
    spatial_eligible=('spatial_eligible', 'sum')).reset_index()
src = pd.read_csv(R5 / 'observation_source_reconciliation.csv')
tot = rec.drop(columns='source_dataset').sum()
tot['source_dataset'] = 'TOTAL'
rec = pd.concat([rec, pd.DataFrame([tot])], ignore_index=True)
rec['republished_records'] = 0
rec['correction_versions_in_source'] = 0
rec.to_csv(R5 / 'observation_reconciliation_36926.csv', index=False, encoding='utf-8')
assert int(tot.rows_in_layer) == len(d) == int(tot.normalized_source + tot.derived_from_raw + tot.conflict), 'row accounting does not close'

# ---------------------------------------------------------------- GFZ reconciliation (exact)
GFZ = ROOT / 'data/research/source_discovery/new_data_search_20261029/gfz_apel_2024/2024-004_Apel_salinity_SONDOC_1996-2016.csv'
EXT = ROOT / 'data/research/source_discovery/research_tls_20261010_215230/sondoc_observations.csv'
lines = GFZ.read_text(encoding='utf-8-sig').splitlines()
raw = pd.DataFrame([l.split(';') for l in lines[9:] if ';' in l], columns=['t', 'v'])
raw['blank'] = raw.v.str.strip() == ''
val = raw[~raw.blank]
ext = pd.read_csv(EXT)
ext['t'] = ext.observed_at.str[:19].str.replace('T', ' ')
cmp = val.drop_duplicates('t', keep=False).merge(ext[['t', 'salinity_g_per_l']], on='t', how='outer', indicator=True)
dupes = val[val.t.duplicated(keep=False)]
g = [
    ('raw data lines in publisher CSV (after 9 header lines)', len(raw)),
    ('  of which blank value (gaps: 2000-05-31 x11, 2002-03-31 x1)', int(raw.blank.sum())),
    ('rows with a value (= class A rows loaded in the layer)', len(val)),
    ('  of which rows sharing a timestamp with another row (2008-02-02, 12 timestamps x 2 differing values)', len(dupes)),
    ('unique timestamps with a value', val.t.nunique()),
    ('project extraction sondoc_observations.csv rows (source of the earlier "18.300" figure)', len(ext)),
    ('  rows of the extraction on 2008-02-02', int((ext.t.str[:10] == '2008-02-02').sum())),
    ('timestamps present in raw (unique) but absent in extraction', int(((cmp._merge == 'left_only')).sum())),
    ('timestamps present in extraction but absent in raw', int(((cmp._merge == 'right_only')).sum())),
    ('raw (non-duplicated) vs extraction value mismatches', int(((cmp._merge == 'both') & ((pd.to_numeric(cmp.v, errors='coerce') - cmp.salinity_g_per_l).abs() > 1e-9)).sum())),
    ('difference raw values 18.324 - extraction 18.300', len(val) - len(ext)),
    ('project-derived daily max days (class C, max_eligible) built from the 18.300 extraction', int(d[d.source_dataset == 'gfz_4_4_2024_004_daily_derived'].shape[0])),
    ('distinct days in class A (raw values) / in extraction', f"{d[d.source_dataset == 'gfz_4_4_2024_004'].observation_date.nunique()} / {ext.t.str[:10].nunique()}"),
]
pd.DataFrame(g, columns=['item', 'value']).to_csv(R5 / 'gfz_reconciliation.csv', index=False, encoding='utf-8')

# ---------------------------------------------------------------- conflict classification (42 rows, 21 groups)
c = d[d.row_status == 'CONFLICT'].copy()
key = ['source_dataset', 'source_station_id', 'observation_date', 'observation_time_local', 'statistic', 'parameter', 'depth_m', 'sampling_position']
c['grp'] = c.groupby(key, dropna=False).ngroup()
rows = []
for gid, x in c.groupby('grp'):
    ds = x.source_dataset.iloc[0]
    vals = x.value_native.tolist()
    if ds.startswith('tiengiang'):
        kind, why = 'CORRECTION_OR_REPUBLICATION_CANDIDATE', ('same station/time/statistic published in two bulletin issues (different bulletin_date and article id) with revised value; '
                                                                'later issue may supersede: needs published_at ordering, not a different measurement')
    elif ds.startswith('gfz'):
        kind, why = 'TIMESTAMP_LABEL_AMBIGUITY', ('12 consecutive timestamps on 2008-02-02 each appear twice, adjacent lines, interleaved alternate values (e.g. 1.125 vs 2.9): '
                                                   'source does not say whether these are two series, two days or a double entry; unresolved')
    elif ds.startswith('jica'):
        kind, why = 'TIMESTAMP_LABEL_AMBIGUITY', 'day key 2000-06-09 Tra Vinh occurs twice in the extracted table with very different values: duplicate day label (known DUPLICATE_DAY_KEY in the table-4.6 QA)'
    else:
        kind, why = 'VALUE_CONFLICT_SAME_EVENT', 'adjacent rows with same station/time/depth/bank and different Sal (replicate reading or entry error); no event discriminator in the source'
    rows.append(dict(conflict_group=int(gid), source_dataset=ds, source_station_id=x.source_station_id.iloc[0], observation_date=x.observation_date.iloc[0],
                     observation_time_local=x.observation_time_local.iloc[0], statistic=x.statistic.iloc[0], n_rows=len(x), values=';'.join(str(v) for v in vals),
                     abs_diff=round(max(vals) - min(vals), 4), source_record_ids=';'.join(x.source_record_id), classification=kind, evidence=why,
                     handling='kept in QA layer; excluded from coverage, labels and anchors until resolved; never averaged or deleted'))
pd.DataFrame(rows).to_csv(R5 / 'observation_conflict_classification.csv', index=False, encoding='utf-8')

# ---------------------------------------------------------------- hash register: source originals vs ETL products
def sha(p):
    h = hashlib.sha256()
    with open(p, 'rb') as f:
        for b in iter(lambda: f.read(1 << 20), b''):
            h.update(b)
    return h.hexdigest()


reg = []


def add(dataset, kind, rel, pub='no'):
    p = ROOT / rel
    if p.exists():
        reg.append(dict(dataset=dataset, kind=kind, path=rel, bytes=p.stat().st_size, sha256_self_computed=sha(p), publisher_checksum_recorded=pub))
    else:
        reg.append(dict(dataset=dataset, kind=kind, path=rel, bytes='', sha256_self_computed='FILE_NOT_FOUND', publisher_checksum_recorded=pub))


add('GFZ Son Doc', 'source_original', str(GFZ.relative_to(ROOT)).replace('\\', '/'))
add('GFZ Son Doc', 'etl_intermediate', str(EXT.relative_to(ROOT)).replace('\\', '/'))
add('GFZ Son Doc', 'etl_product', 'data/staging/sondoc_20261203/sondoc_daily_research.csv')
for f in ('file_919210.bin', 'file_919211.bin'):
    add('BDJ e105314', 'source_original', f'data/staging/research_20261203r5/bdj_e105314/{f}', 'yes (Zenodo record; verified in round 5)')
add('BDJ e105314', 'etl_product', 'outputs/data_acquisition_20261203/round5/bdj_static_surface.csv')
add('JICA WUP-2004', 'source_original', 'data/staging/research_20261203r5/jica_11755576/11755576_04.pdf')
add('JICA WUP-2004', 'etl_product', 'outputs/data_acquisition_20261203/round5/jica_table46_hourly.csv')
add('World Bank P153544', 'source_original', 'data/staging/research_20261203r5/worldbank_p153544/SFG1698.pdf')
add('World Bank P153544', 'source_original', 'data/staging/research_20261203r5/worldbank_p153544/V3_SouthMangThit.pdf')
add('World Bank P153544', 'etl_product', 'outputs/data_acquisition_20261203/round5/worldbank_batri_table2_9.csv')
for p in sorted((ROOT / 'data/staging/vinhlong_20261203/raw').glob('*.pdf')):
    add('XMAN Vinh Long bulletins', 'source_original', str(p.relative_to(ROOT)).replace('\\', '/'))
add('XMAN bulletins', 'etl_product', 'outputs/data_acquisition_20261203/period_max_observations.csv')
for p in sorted((ROOT / 'data/staging/nammangthit_20261203/raw').glob('03-BT_NMT_tuan_03_2026*.pdf')):
    add('Nam Mang Thit week 03/2026', 'source_original', str(p.relative_to(ROOT)).replace('\\', '/'))
add('Nam Mang Thit week 03/2026', 'etl_product', 'data/staging/nammangthit_20261203/observations.csv')
add('ec_unified_20261129 (locked)', 'etl_product', 'data/derived/ec_unified_20261129/ec_unified.csv')
man = json.loads((ROOT / 'data/derived/ec_unified_20261129/manifest.json').read_text(encoding='utf-8'))
manifest_sha = next(f['sha256'] for f in man['files'] if f['file'] == 'ec_unified.csv')
reg[-1]['publisher_checksum_recorded'] = 'manifest sha256 (project-internal, not a publisher checksum): ' + ('MATCH' if manifest_sha == reg[-1]['sha256_self_computed'] else 'MISMATCH')
ecu = pd.read_csv(ROOT / 'data/derived/ec_unified_20261129/ec_unified.csv', usecols=['source_file'])
for f in sorted(ecu.source_file.dropna().unique()):
    rel = f.replace('\\', '/')
    if not (ROOT / rel).exists():
        hits = [h for h in (ROOT / 'data').rglob(Path(rel).name) if h.is_file()]
        if len(hits) == 1:
            add('ec_unified upstream source', 'source_original_as_staged', str(hits[0].relative_to(ROOT)).replace('\\', '/'),
                'path recorded in ec_unified is STALE (file moved): ' + rel)
            continue
    add('ec_unified upstream source', 'source_original_as_staged', rel)
pd.DataFrame(reg).to_csv(R5 / 'source_hash_register.csv', index=False, encoding='utf-8')
print(rec.to_string(index=False))
print(pd.DataFrame(g, columns=['item', 'value']).to_string(index=False))
print(pd.DataFrame(rows)[['source_dataset', 'classification']].value_counts().to_string())
print('hash register rows:', len(reg), ' missing:', sum(1 for r in reg if r['sha256_self_computed'] == 'FILE_NOT_FOUND'))
