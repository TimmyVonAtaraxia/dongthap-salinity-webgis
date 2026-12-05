"""Canonical observation CANDIDATE layer (research layer, read-only on every source; writes only to round5/).

Reads real observation records from the collected sources and links them to the research station entities
(station_entities.csv / location_candidates.csv). One output row = one source observation, never merged with another:
  * value_native/unit_native keep the source meaning; EC and reported salinity are NEVER pooled (parameter_family);
  * a series is linked to an entity by station code / name (series_link_basis); the representative coordinate is only
    applied when the series' own coordinate candidate belongs to the merged entity (representative_coordinate_applied);
  * reconstructed / forecast / raster model data is excluded (counted separately, class G);
  * nothing here upgrades coordinate quality or defines STRICT/RESEARCH: the tier is read from locked v5 flags.

Classes: A hourly/sub-daily instantaneous, B daily fixed-time, C daily max / tidal peak, D monthly periodic sample,
E period max, F field survey.
"""
from __future__ import annotations

import csv
import hashlib
import json
import sys
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import station_entity_model as m  # noqa: E402

ROOT, R5 = m.ROOT, m.R5
OUT = R5 / 'observations_candidate.csv'
CONV = 0.0064  # owner-approved reporting conversion used by ec_unified (g/L = 0.0064 x EC mS/m): reference only

BRANCH_MAP = {'Sông Tiền': 'Sông Tiền', 'Tien': 'Sông Tiền', 'Sông Tiền?': 'Sông Tiền', 'Sông Tiền (Năm Thôn)': 'Sông Tiền',
              'Sông Tiền (tên trạm)': 'Sông Tiền', 'Cửa Tiểu': 'Cửa Tiểu', 'Cửa Đại': 'Cửa Đại', 'Cua Dai': 'Cửa Đại',
              'Hàm Luông': 'Hàm Luông', 'Ham Luong': 'Hàm Luông', 'Hàm Luông?': 'Hàm Luông', 'Co Chien': 'Cổ Chiên',
              'Cổ Chiên': 'Cổ Chiên', 'Hau': 'Sông Hậu', 'Sông Hậu': 'Sông Hậu', 'Ba Lai': 'Ba Lai',
              'Sông Măng Thít': 'Sông Măng Thít', 'Măng Thít': 'Sông Măng Thít'}


def norm_branch(b):
    b = (b or '').strip()
    if b in BRANCH_MAP:
        return BRANCH_MAP[b]
    for key in ('Hàm Luông', 'Cổ Chiên', 'Cửa Đại', 'Ba Lai', 'Sông Hậu'):
        if b.startswith(key) or b.startswith('CHƯA GÁN (' + key):
            return key
    return 'UNASSIGNED_OR_OTHER'


def bdj_branch(w):
    w = str(w).lower()
    for key, name in (('co chien', 'Cổ Chiên'), ('ham luong', 'Hàm Luông'), ('cua tieu', 'Cửa Tiểu'), ('cua dai', 'Cửa Đại'),
                      ('ba lai', 'Ba Lai'), ('hau', 'Sông Hậu'), ('bassac', 'Sông Hậu'), ('tien', 'Sông Tiền')):
        if key in w:
            return name
    return 'UNASSIGNED_OR_OTHER'


def oid(*parts):
    return hashlib.sha1('|'.join(str(p) for p in parts).encode('utf-8')).hexdigest()[:16]


def read(p):
    return list(csv.DictReader(open(p, encoding='utf-8-sig')))


# ----------------------------------------------------------------------------- linking context
pool = m.load_pool()
ents = {r['entity_id']: r for r in read(R5 / 'station_entities.csv')}
cands = read(R5 / 'location_candidates.csv')
geom = {r['candidate_id']: r for r in read(R5 / 'location_candidate_geometry.csv')}
v5_by_station = {}
for cid, c in pool.items():
    if c.source_key == 'station_location_v5':
        v5_by_station.setdefault(c.name, []).append(c)
cand_row = {c['candidate_id']: c for c in cands}
v5_rows = {r['location_id']: r for r in read(m.V5)}
metrics = {r['cid']: r for r in read(ROOT / 'outputs/spatial/coordinate_verification_20261201/candidate_metrics.csv')}
conflict_notes = {}
try:
    import station_entity_config as cfg
    conflict_notes = {e['entity_id']: e['branch_conflict'] for e in cfg.ENTITIES if e.get('branch_conflict')}
except ImportError:
    pass


def v5_metric(loc_id):
    r = v5_rows[loc_id]
    cid = (r['canonical_station'] + '.' + loc_id.split('__')[-1].lower())
    return metrics.get(cid, {})


def link_station(station_code, source_id=None, force_candidates=None):
    """-> dict with entity_id, series_link_basis, source coordinate, tier, branch, chainage_support, rep applicability."""
    cs = force_candidates if force_candidates is not None else v5_by_station.get(station_code, [])
    scoped = [c for c in cs if (source_id is None or source_id in (c.scope_source_ids or '')) and c.quality != 'REJECTED']
    if not scoped:
        scoped = [c for c in cs if c.quality != 'REJECTED']
    ent_id, basis, merged = '', 'NONE', False
    for c in cs:
        row = cand_row.get('v5:' + c.source_station_id) if c.source_key == 'station_location_v5' else cand_row.get(c.candidate_id)
        if row:
            ent_id = row['entity_id']
            basis = 'STATION_CODE_EXACT'
            break
    if ent_id:
        merged = any(cand_row.get(c.candidate_id, {}).get('link_status') in ('REPRESENTATIVE_SOURCE', 'MERGED_RESEARCH_LAYER')
                     for c in scoped)
    src = scoped[0] if len(scoped) == 1 else None
    out = dict(entity_id=ent_id, series_link_basis=basis, source_candidate_ids=';'.join(c.candidate_id for c in scoped),
               source_lat=src.lat if src else '', source_lon=src.lon if src else '',
               coord_link_note='' if src or not scoped else 'MULTIPLE_SOURCE_COORDINATE_CANDIDATES',
               rep_applied=bool(ent_id and merged and ents[ent_id]['representative_candidate_id']))
    # tier read from locked v5 flags (STRICT = VERIFIED+OWNER_APPROVED; RESEARCH = OWNER_APPROVED anchor-eligible)
    tier, support, support_src = 'UNPLACED', '', ''
    for c in cs:
        r = v5_rows.get(c.source_station_id) if c.source_key == 'station_location_v5' else None
        if r and r['review_state'] == 'OWNER_APPROVED':
            tier = 'STRICT' if r['coordinate_quality'] == 'VERIFIED' else ('RESEARCH' if r['anchor_eligibility'] == 'RESEARCH_IF_APPROVED' else tier)
            mt = v5_metric(c.source_station_id)
            if mt.get('network_km_to_outlet'):
                support, support_src = mt['network_km_to_outlet'], 'GRIT_NETWORK'
            if tier != 'UNPLACED':
                break
    if tier == 'UNPLACED' and ent_id and out['rep_applied'] and ents[ent_id]['anchor_eligible_research'] == 'True':
        tier = 'RESEARCH_CANDIDATE'
        g = geom.get(ents[ent_id]['representative_candidate_id'], {})
        if g.get('network_km_to_outlet'):
            support, support_src = g['network_km_to_outlet'], 'GRIT_NETWORK'
    out.update(tier=tier, support_km=support, support_src=support_src)
    if ent_id:
        out['branch'] = ents[ent_id]['branch']
        out['branch_link_status'] = ('BRANCH_LABEL_CONFLICT_RECORDED' if ent_id in conflict_notes else
                                     ('GRIT_LINKED_RESEARCH' if ents[ent_id]['anchor_eligible_research'] == 'True' else 'ENTITY_BRANCH_UNVERIFIED'))
        out['branch_note'] = conflict_notes.get(ent_id, ents[ent_id]['branch_note'])
    else:
        mt = [metrics.get(c.name + '.' + c.source_station_id.split('__')[-1].lower(), {}) for c in cs if c.source_key == 'station_location_v5']
        b = next((norm_branch(x.get('declared_branch')) for x in mt if x.get('declared_branch')), 'UNASSIGNED_OR_OTHER')
        out['branch'], out['branch_link_status'], out['branch_note'] = b, ('SOURCE_LABEL_ONLY' if b != 'UNASSIGNED_OR_OTHER' else 'UNLINKED'), ''
    return out


COLS = ['observation_id', 'canonical_entity_id', 'series_link_basis', 'source_station_id', 'source_dataset', 'source_record_id',
        'observation_date', 'observation_time_local', 'period_start', 'period_end', 'observation_class', 'statistic', 'parameter_family',
        'parameter', 'unit_native', 'value_native', 'value_ec_mS_m_in_ec_unified', 'depth_m', 'measured_side', 'source_lat', 'source_lon',
        'coord_link_note', 'sampling_position', 'representative_lat', 'representative_lon', 'representative_coordinate_applied', 'source_chainage_km',
        'support_km', 'support_km_basis', 'branch', 'branch_link_status', 'branch_conflict_note', 'coordinate_tier', 'quality_flag',
        'rights_status', 'provenance']

rows, recon = [], []


def add(link, **kw):
    rep = ents.get(link['entity_id'], {})
    rec = {c: '' for c in COLS}
    rec.update(canonical_entity_id=link['entity_id'], series_link_basis=link['series_link_basis'],
               source_lat=link['source_lat'], source_lon=link['source_lon'], coord_link_note=link['coord_link_note'],
               representative_coordinate_applied=bool(link['rep_applied']),
               representative_lat=rep.get('representative_lat', '') if link['rep_applied'] else '',
               representative_lon=rep.get('representative_lon', '') if link['rep_applied'] else '',
               support_km=link['support_km'], support_km_basis=link['support_src'], branch=link['branch'],
               branch_link_status=link['branch_link_status'], branch_conflict_note=link['branch_note'],
               coordinate_tier=link['tier'])
    rec.update(kw)
    rec['observation_id'] = oid(rec['source_dataset'], rec['source_record_id'], rec['parameter'], rec['statistic'])
    rows.append(rec)


def note(source, raw, loaded, excluded, why):
    recon.append(dict(source=source, raw_records=raw, loaded=loaded, excluded=excluded, reason=why))


# ----------------------------------------------------------------------------- 1. ec_unified (locked, read-only)
ecu = pd.read_csv(ROOT / 'data/derived/ec_unified_20261129/ec_unified.csv')
CLASS = {'at_07h': ('B', 'fixed_time_07h'), 'sample': ('D', 'monthly_sample'), 'period_max': ('E', 'period_max'),
         'max_to_morning': ('C', 'max_to_morning'), 'tidal_peak_am': ('C', 'tidal_peak_am'), 'tidal_peak_pm': ('C', 'tidal_peak_pm')}
RIGHTS = {'mrc_raw': 'MRC portal terms not verified', 'mrc_inventory_20261129': 'MRC portal terms not verified',
          'odm_salinity_20261129': 'Open Development Mekong; licence not verified',
          'nchmf_salinity_20261129': 'public bulletin; redistribution unclear',
          'tiengiang_dry_bulletins_20261129': 'public bulletin; redistribution unclear',
          'tiengiang_dry_notices_20261129': 'public notice; redistribution unclear',
          'new_data_search_20261029': 'public; licence not verified'}
cache = {}
for (st, sid), g in ecu.groupby(['station', 'source_id']):
    key = (st, sid)
    link = cache.setdefault(key, link_station(st, sid))
    measured_ec = sid in ('mrc_raw', 'mrc_inventory_20261129')
    for r in g.itertuples(index=False):
        cls, stat = CLASS[r.aggregation]
        add(link, source_station_id=st, source_dataset=sid, source_record_id=f'{r.source_file}#{r.source_row}',
            observation_date=r.observation_date, observation_time_local=r.observation_time_local if isinstance(r.observation_time_local, str) else '',
            observation_class=cls, statistic=stat,
            parameter_family='EC_MEASURED' if measured_ec else 'SALINITY_REPORTED',
            parameter='EC' if measured_ec else 'salinity', unit_native='mS/m' if measured_ec else 'g/L (derived from ec_unified: EC x 0.0064)',
            value_native=r.ec_mS_m if measured_ec else round(r.ec_mS_m * CONV, 4), value_ec_mS_m_in_ec_unified=r.ec_mS_m,
            quality_flag='UNIFIED_PIPELINE_ACCEPTED', rights_status=RIGHTS.get(sid, 'UNVERIFIED'),
            provenance=f'ec_unified_20261129 <- {sid}')
note('ec_unified_20261129 (locked, read-only)', len(ecu), len(ecu), 0, 'all rows carried; salinity-origin rows keep g/L as value_native, never pooled with measured EC')

# ----------------------------------------------------------------------------- 2. GFZ Son Doc (real 2-hourly record + project daily max)
gfz_link = link_station('SON_DOC', None, force_candidates=[pool['gfz:SON_DOC']])
gfz_link['entity_id'] = next(c['entity_id'] for c in cands if c['candidate_id'] == 'gfz:SON_DOC')
gfz_link.update(series_link_basis='GFZ_DATASET_RECORD', rep_applied=True,
                tier='RESEARCH_CANDIDATE' if ents[gfz_link['entity_id']]['anchor_eligible_research'] == 'True' else 'UNPLACED')
g = geom.get('gfz:SON_DOC', {})
gfz_link.update(branch=ents[gfz_link['entity_id']]['branch'], branch_link_status='GRIT_LINKED_RESEARCH', support_km=g.get('network_km_to_outlet', ''), support_src='GRIT_NETWORK')
GFZ = ROOT / 'data/research/source_discovery/new_data_search_20261029/gfz_apel_2024/2024-004_Apel_salinity_SONDOC_1996-2016.csv'
lines = GFZ.read_text(encoding='utf-8-sig').splitlines()
n_gfz = 0
for i, l in enumerate(lines):
    if i < 9 or ';' not in l:
        continue
    ts, v = l.split(';')
    if not v.strip():
        continue  # gap in the source record: no value, nothing to load
    add(gfz_link, source_station_id='GFZ_SONDOC', source_dataset='gfz_4_4_2024_004', source_record_id=f'{GFZ.name}#L{i + 1}',
        observation_date=ts[:10], observation_time_local=ts[11:], observation_class='A', statistic='instantaneous_2hourly',
        parameter_family='SALINITY_MEASURED', parameter='salinity', unit_native='g/L', value_native=float(v), depth_m='surface',
        quality_flag='SOURCE_PUBLISHED; time zone ASSUMED_UTC+7', rights_status='CC BY 4.0', provenance='GFZ Data Services DOI 10.5880/GFZ.4.4.2024.004')
    n_gfz += 1
daily = read(ROOT / 'data/staging/sondoc_20261203/sondoc_daily_research.csv')
n_gfzd = 0
for i, r in enumerate(daily, 2):
    if r['max_eligible'] != 'True':
        continue
    add(gfz_link, source_station_id='GFZ_SONDOC', source_dataset='gfz_4_4_2024_004_daily_derived', source_record_id=f'sondoc_daily_research.csv#L{i}',
        observation_date=r['date'], observation_class='C', statistic='daily_max_derived_from_2hourly', parameter_family='SALINITY_MEASURED',
        parameter='salinity', unit_native='g/L', value_native=float(r['max_g_L']), quality_flag='DERIVED_ELIGIBLE (12 samples/day)',
        rights_status='CC BY 4.0', provenance='project-derived daily max from the GFZ 2-hourly record')
    n_gfzd += 1
note('GFZ Son Doc 2-hourly record', len(lines) - 9, n_gfz, len(lines) - 9 - n_gfz, 'all 2-hourly rows with a value carried (class A); blank-value rows are gaps in the source')
note('GFZ Son Doc daily max (project-derived)', len(daily), n_gfzd, len(daily) - n_gfzd, 'only max_eligible days; derived from the same raw record: NOT additive to class A')

# ----------------------------------------------------------------------------- 3. XMAN period max
NAME_LINK = {}
for e in (getattr(cfg, 'ENTITIES', []) if 'cfg' in globals() else []):
    for s in e.get('series', []):
        if s.startswith('xman_vl:'):
            NAME_LINK[s.split(':', 1)[1]] = e['entity_id']
pm = read(ROOT / 'outputs/data_acquisition_20261203/period_max_observations.csv')
n_pm = 0
for i, r in enumerate(pm, 2):
    if r['value'] == '':
        continue
    ent_id = NAME_LINK.get(r['station']) if r['source'].startswith('Vĩnh Long') else ''
    link = dict(entity_id=ent_id or '', series_link_basis='STATION_NAME_ONLY' if ent_id else 'NONE', source_candidate_ids='', source_lat='', source_lon='',
                coord_link_note='no coordinate in source (chainage only)', rep_applied=False,
                tier='SOURCE_CHAINAGE' if r['km'] else 'UNPLACED', support_km=r['km'], support_src='SOURCE_CHAINAGE' if r['km'] else '',
                branch=norm_branch(r['river']), branch_link_status='SOURCE_LABEL_ONLY', branch_note='')
    add(link, source_station_id=f"{r['source']}:{r['station']}", source_dataset='xman_bulletins', source_record_id=f'period_max_observations.csv#L{i}',
        observation_date=r['period_end'], period_start=r['period_start'], period_end=r['period_end'], observation_class='E', statistic='period_max',
        parameter_family='SALINITY_REPORTED', parameter='salinity', unit_native='g/L', value_native=float(r['value']), source_chainage_km=r['km'],
        quality_flag='EXTRACTED_FROM_BULLETIN_UNVERIFIED', rights_status='public bulletin; redistribution unclear',
        provenance=f"{r['source']} bulletin (days={r['days']})")
    n_pm += 1
note('XMAN period max (Vinh Long + Ben Tre archive)', len(pm), n_pm, len(pm) - n_pm, 'rows without a value excluded')

# ----------------------------------------------------------------------------- 4. JICA hourly + daily extremes (2000-2001), name-linked only
MONTHS = {m_: i for i, m_ in enumerate(['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'], 1)}
JICA_ENT = {'Dai Ngai': 'DAINGAI_GROUP', 'Binh Dai': 'BINHDAI'}
jh = read(R5 / 'jica_table46_hourly.csv')
qa = {(r['station'], r['year'], r['month'], r['day']): r['qa_flag'] for r in read(R5 / 'jica_table46_qa.csv')}
n_j = 0
for i, r in enumerate(jh, 2):
    if r['month'] not in MONTHS or r['value_g_l'] == '':
        continue
    ent_id = JICA_ENT.get(r['station'], '')
    link = dict(entity_id=ent_id if ent_id in ents else '', series_link_basis='STATION_NAME_ONLY' if ent_id in ents else 'NONE', source_candidate_ids='',
                source_lat='', source_lon='', coord_link_note='no coordinate in source', rep_applied=False, tier='UNPLACED', support_km='', support_src='',
                branch=ents[ent_id]['branch'] if ent_id in ents else 'UNASSIGNED_OR_OTHER', branch_link_status='ENTITY_BRANCH_UNVERIFIED' if ent_id in ents else 'UNLINKED', branch_note='')
    date = f"{r['year']}-{MONTHS[r['month']]:02d}-{int(r['day']):02d}"
    hour = r['kind'] == 'hour'
    add(link, source_station_id='JICA:' + r['station'], source_dataset='jica_wup2004_table4_6', source_record_id=f'jica_table46_hourly.csv#L{i}',
        observation_date=date, observation_time_local=(f"{int(r['column']):02d}:00" if hour else ''), observation_class='A' if hour else 'C',
        statistic='instantaneous_hourly' if hour else ('daily_max_reported' if r['column'] == 'max' else 'daily_min_reported'),
        parameter_family='SALINITY_MEASURED', parameter='salinity', unit_native='g/L', value_native=float(r['value_g_l']),
        quality_flag='DAY_QA:' + qa.get((r['station'], r['year'], r['month'], r['day']), 'NOT_ASSESSED'), rights_status='public government report; redistribution not stated',
        provenance=f"JICA WUP-2004 p{r['pdf_page']}")
    n_j += 1
note('JICA WUP-2004 table 4.6', len(jh), n_j, len(jh) - n_j, 'rows without a parseable date/value excluded')

# ----------------------------------------------------------------------------- 5. field surveys: BDJ static, World Bank (Ba Tri), NMT campaign
BDJ_RAW = ROOT / 'data/staging/research_20261203r5/bdj_e105314/file_919210.bin'
b = pd.read_csv(BDJ_RAW, sep=';')
b = b[b['Sal'].notna()]
n_b = 0
for r in b.itertuples(index=True):
    link = dict(entity_id='', series_link_basis='NONE', source_candidate_ids='', source_lat=r.Latitude, source_lon=r.Longitude, coord_link_note='survey GPS in source',
                rep_applied=False, tier='SURVEY_GPS', support_km=r.Dist2mouth, support_src='SOURCE_CHAINAGE', branch=bdj_branch(r.Waterbody),
                branch_link_status='SOURCE_LABEL_ONLY', branch_note=str(r.Waterbody))
    add(link, source_station_id=f'BDJ:{r.Station}', source_dataset='bdj_e105314_static', source_record_id=f'file_919210.bin#L{r.Index + 2}:{r.Station}@{r.Datetime}@{r.Depth}@{r.Position}',
        observation_date=str(r.Datetime)[:10], observation_time_local=str(r.Datetime)[11:], observation_class='F', statistic='survey_instantaneous',
        parameter_family='SALINITY_MEASURED', parameter='salinity_Sal', unit_native='g/L (Sal field)', value_native=r.Sal, depth_m=r.Depth, sampling_position=r.Position, source_chainage_km=r.Dist2mouth,
        quality_flag='PSS78_CROSSCHECK_APPLIED_IN_ROUND5', rights_status='CC0', provenance='BDJ supplement 1, Zenodo record (sha256 verified)')
    n_b += 1
note('BDJ static (field survey)', len(pd.read_csv(BDJ_RAW, sep=';')), n_b, len(pd.read_csv(BDJ_RAW, sep=';')) - n_b, 'rows with Sal null excluded; trawl segments not loaded (not fixed points)')

wb = read(R5 / 'worldbank_batri_table2_9.csv')
for i, r in enumerate(wb, 2):
    if r['Salinity_permille'] == '':
        continue
    link = dict(entity_id='', series_link_basis='NONE', source_candidate_ids='', source_lat='', source_lon='', coord_link_note='coordinates in separate source table (not joined)',
                rep_applied=False, tier='UNPLACED', support_km='', support_src='', branch='UNASSIGNED_OR_OTHER', branch_link_status='UNLINKED', branch_note='inland canal/gate stations')
    add(link, source_station_id='WB_P153544:' + r['code'], source_dataset='worldbank_p153544_batri', source_record_id=f"worldbank_batri_table2_9.csv#{r['code']}/{r['tide']}",
        observation_date='2015-11', observation_class='F', statistic='survey_' + ('high_tide' if r['tide'] == 'H' else 'low_tide'), parameter_family='SALINITY_MEASURED',
        parameter='salinity', unit_native='permille', value_native=float(r['Salinity_permille']), quality_flag='SOURCE_REPORTED', rights_status='World Bank Disclosed document', provenance='World Bank SFG1698-V1 Table 2.9')
note('World Bank Ba Tri table 2.9', len(wb), len(wb), 0, 'salinity only; EC (dS/m) in the same rows is NOT converted/pooled')
note('World Bank South Mang Thit annex 2', 20, 0, 20, 'EXCLUDED: EC unit contradiction unresolved (BLOCKED_DATA_QUALITY)')

nmt = read(ROOT / 'data/staging/nammangthit_20261203/observations.csv')
n_n = 0
for i, r in enumerate(nmt, 2):
    if r['measured_or_forecast'] != 'MEASURED' or r['salinity_g_L'] == '':
        continue
    code = r['station_code']
    ent_id = {'NMT_MT12': 'NMT_MT12', 'NMT_MT13': 'NMT_MT13'}.get(code, '')
    link = dict(entity_id=ent_id if ent_id in ents else '', series_link_basis='DOC_CODE' if ent_id in ents else 'NONE', source_candidate_ids='nmt:' + code.split('_')[1],
                                            source_lat='', source_lon='', coord_link_note='', rep_applied=False, tier='UNPLACED', support_km='', support_src='',
                                            branch='Sông Măng Thít' if ent_id in ents else 'UNASSIGNED_OR_OTHER', branch_link_status='ENTITY_BRANCH_UNVERIFIED' if ent_id in ents else 'UNLINKED', branch_note='')
    c = pool.get('nmt:' + code.split('_')[1])
    if c:
        link.update(source_lat=c.lat, source_lon=c.lon, rep_applied=bool(ent_id in ents), tier='UNPLACED')
    add(link, source_station_id=code, source_dataset='nammangthit_siwrp_week03_2026', source_record_id=f'observations.csv#L{i}', observation_date=r['observation_date'],
        observation_class='F', statistic='campaign_observation', parameter_family='SALINITY_MEASURED', parameter='salinity', unit_native='g/L',
        value_native=float(r['salinity_g_L']), quality_flag='SOURCE_REPORTED (sampling hour not stated)', rights_status='public bulletin; redistribution unclear',
        provenance=r['bulletin'])
    n_n += 1
note('Nam Mang Thit bulletin week 03/2026', len(nmt), n_n, len(nmt) - n_n, 'only MEASURED salinity rows; forecasts excluded')

# ----------------------------------------------------------------------------- 6. excluded / not loaded (kept for the reconciliation table)
zen = ROOT / 'data/staging/research_20261203r5/zenodo_23497554/salinity_daily_reconstructed.csv'
if zen.exists():
    z = pd.read_csv(zen, usecols=lambda c: c in ('type',))
    note('Zenodo 23497554 reconstructed daily salinity (class G)', len(z), 0, len(z), 'MODEL data: never loaded as observations; observed-flag rows carry no numeric value')
note('JICA table 4.9 (1935-1942 historic)', 6730, 0, 6730, 'not loaded in this pass: no coordinates, historic regime; remains research reference only')
note('Ben Tre station-year panel (annual aggregate)', 490, 0, 490, 'annual aggregate, not an observation class A-F')
note('SIWRR app pilot (3 stations)', 3, 0, 3, 'BLOCKED_DATA_QUALITY (flat 0.1 g/L, date-label mismatch) - not used')
note('chart-only narrative ranges', 74, 0, 74, 'min-max ranges from text, not observations')

df = pd.DataFrame(rows, columns=COLS)
# identity conflicts inside the source itself: same station/time/statistic/depth/position but different values.
# Both rows stay (provenance) but are flagged and excluded from coverage and from any QA-accepted count.
key = ['source_dataset', 'source_station_id', 'observation_date', 'observation_time_local', 'statistic', 'parameter', 'depth_m', 'sampling_position']
kk = df.fillna({c: '' for c in key}).groupby(key).value_native.transform(lambda s: s.nunique() > 1)
df.loc[kk, 'quality_flag'] = 'IDENTITY_CONFLICT_SAME_KEY_DIFFERENT_VALUE; ' + df.loc[kk, 'quality_flag'].astype(str)
print('rows flagged IDENTITY_CONFLICT:', int(kk.sum()))
dup = df.observation_id.duplicated().sum()
if dup:
    print(df[df.observation_id.duplicated(keep=False)][['source_dataset','source_record_id','statistic','value_native']].to_string()); raise SystemExit(f'observation_id collisions: {dup}')
df.to_csv(OUT, index=False, encoding='utf-8')
pd.DataFrame(recon).to_csv(R5 / 'observation_source_reconciliation.csv', index=False, encoding='utf-8')
print(f'wrote {OUT}: {len(df)} observations; classes={df.observation_class.value_counts().to_dict()}')
print('linked to entity:', int((df.canonical_entity_id != "").sum()), ' tiers:', df.coordinate_tier.value_counts().to_dict())
