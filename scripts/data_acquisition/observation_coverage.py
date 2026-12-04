"""Coverage BEFORE/AFTER entity linking, computed from observations_candidate.csv (real records only).

Views (policy definitions are read from locked v5 flags, never redefined here):
  BEFORE   tiers STRICT+RESEARCH, anchor unit = source station id (each source code is its own anchor)
  AFTER    tiers STRICT+RESEARCH+RESEARCH_CANDIDATE, anchor unit = canonical entity when linked else source station id
  CHAINAGE tier SOURCE_CHAINAGE (bulletin distances), reported on its own, never mixed with GPS/GRIT-based views
Classes A-F are never pooled. Compatible anchors = same branch, same parameter family, same class, same statistic and
the same time key (class A: same timestamp; B/C/F: same date; D: same month; E: same period end). Observations at
different hours or with different daily statistics are never counted as simultaneous.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import station_entity_model as m  # noqa: E402

R5 = m.R5
KS = (2, 3, 5, 8)
CLS_NAME = {'A': 'hourly/sub-daily', 'B': 'daily fixed-time', 'C': 'daily max / tidal peak', 'D': 'monthly sample',
            'E': 'period max', 'F': 'field survey'}

df = pd.read_csv(R5 / 'observations_candidate.csv', low_memory=False)
n_conflict = int(df.quality_flag.astype(str).str.startswith('IDENTITY_CONFLICT').sum())
df = df[~df.quality_flag.astype(str).str.startswith('IDENTITY_CONFLICT')].reset_index(drop=True)  # unresolved identity conflicts never count
print('rows excluded from coverage (identity conflict):', n_conflict)
df['date'] = pd.to_datetime(df.observation_date.astype(str).str[:10], errors='coerce')
df['month'] = df.date.dt.to_period('M').astype(str)
df['year'] = df.date.dt.year
df['dry_season'] = np.where(df.date.dt.month == 12, df.date.dt.year + 1,
                            np.where(df.date.dt.month <= 5, df.date.dt.year, 0))
df['unit_before'] = df.source_station_id
df['unit_after'] = np.where(df.canonical_entity_id.fillna('') != '', df.canonical_entity_id, df.source_station_id)
df['time_key'] = np.select([df.observation_class == 'A', df.observation_class == 'D'],
                           [df.observation_date.astype(str) + ' ' + df.observation_time_local.fillna('').astype(str), df.month],
                           default=df.date.dt.strftime('%Y-%m-%d'))
df.loc[df.observation_class == 'E', 'time_key'] = df.period_end.fillna(df.observation_date).astype(str)
df['group'] = df.parameter_family + '|' + df.observation_class + '|' + df.statistic

VIEWS = {'BEFORE': (('STRICT', 'RESEARCH'), 'unit_before'),
         'AFTER': (('STRICT', 'RESEARCH', 'RESEARCH_CANDIDATE'), 'unit_after'),
         'AFTER_TIERS_SOURCE_UNITS': (('STRICT', 'RESEARCH', 'RESEARCH_CANDIDATE'), 'unit_before'),
         'CHAINAGE': (('SOURCE_CHAINAGE',), 'unit_after'),
         'SURVEY_GPS': (('SURVEY_GPS',), 'unit_before')}


def summarize(d, unit):
    if d.empty:
        return None
    out = dict(n_records=len(d), n_days=d.date.nunique(), n_months=d.month.nunique(), n_anchor_units=d[unit].nunique())
    per = d.groupby(['group', 'time_key'])[unit].nunique().rename('k').reset_index()
    per = per.merge(d[['group', 'time_key', 'date', 'month']].drop_duplicates(['group', 'time_key']), on=['group', 'time_key'])
    for k in KS:
        out[f'days_ge{k}'] = per[per.k >= k].date.nunique()
        out[f'months_ge{k}'] = per[per.k >= k].month.nunique()
    out['max_simultaneous_units'] = int(per.k.max())
    return out


rows = []
for view, (tiers, unit) in VIEWS.items():
    for (branch, cls), d in df[df.coordinate_tier.isin(tiers)].groupby(['branch', 'observation_class']):
        s = summarize(d, unit)
        if s:
            rows.append(dict(view=view, branch=branch, observation_class=cls, class_name=CLS_NAME[cls], **s))
# temporal coverage of ALL real records regardless of placement (what exists as data vs what is placed)
for (branch, cls), d in df.groupby(['branch', 'observation_class']):
    s = summarize(d, 'unit_after')
    rows.append(dict(view='ALL_REAL_RECORDS(any tier, incl. UNPLACED)', branch=branch, observation_class=cls, class_name=CLS_NAME[cls], **s))
summ = pd.DataFrame(rows)
summ.to_csv(R5 / 'coverage_summary.csv', index=False, encoding='utf-8')

# before/after delta (spatial + temporal), same branch x class
b = summ[summ.view == 'BEFORE'].set_index(['branch', 'observation_class'])
a = summ[summ.view == 'AFTER'].set_index(['branch', 'observation_class'])
mid = summ[summ.view == 'AFTER_TIERS_SOURCE_UNITS'].set_index(['branch', 'observation_class'])
idx = b.index.union(a.index).union(mid.index)
delta = pd.DataFrame(index=idx)
for c in ('n_anchor_units', 'n_days', 'n_months', 'days_ge2', 'days_ge3', 'days_ge5', 'days_ge8', 'months_ge2', 'months_ge3', 'months_ge5', 'months_ge8'):
    delta[c + '_before'] = b[c].reindex(idx).fillna(0).astype(int)
    delta[c + '_admit_candidates_source_units'] = mid[c].reindex(idx).fillna(0).astype(int)
    delta[c + '_after'] = a[c].reindex(idx).fillna(0).astype(int)
    delta[c + '_gain_total'] = delta[c + '_after'] - delta[c + '_before']
    delta[c + '_gain_from_admitting_candidates'] = delta[c + '_admit_candidates_source_units'] - delta[c + '_before']
    delta[c + '_gain_from_entity_dedup'] = delta[c + '_after'] - delta[c + '_admit_candidates_source_units']
delta.reset_index().to_csv(R5 / 'coverage_before_after.csv', index=False, encoding='utf-8')

# per year and dry season (AFTER view; every class separate)
ya = df[df.coordinate_tier.isin(VIEWS['AFTER'][0])]
yrows = []
for (branch, cls, year), d in ya.groupby(['branch', 'observation_class', 'year']):
    s = summarize(d, 'unit_after')
    yrows.append(dict(period_type='calendar_year', period=int(year), branch=branch, observation_class=cls, **s))
for (branch, cls, ds), d in ya[ya.dry_season > 0].groupby(['branch', 'observation_class', 'dry_season']):
    s = summarize(d, 'unit_after')
    yrows.append(dict(period_type='dry_season(Dec-May)', period=int(ds), branch=branch, observation_class=cls, **s))
pd.DataFrame(yrows).to_csv(R5 / 'coverage_by_year_season.csv', index=False, encoding='utf-8')

# interpolation support: anchors per branch/group on one support basis (GRIT network km vs source chainage never mixed)
seg = []
for view in ('AFTER', 'CHAINAGE'):
    tiers, unit = VIEWS[view]
    d = df[df.coordinate_tier.isin(tiers) & df.support_km.notna() & (df.support_km.astype(str) != '')].copy()
    d['support_km'] = pd.to_numeric(d.support_km, errors='coerce')
    d = d.dropna(subset=['support_km'])
    for (branch, grp, basis), g in d.groupby(['branch', 'group', 'support_km_basis']):
        pos = g.groupby(unit).support_km.median().sort_values()
        gaps = np.diff(pos.values) if len(pos) > 1 else np.array([])
        per = g.groupby('time_key')[unit].nunique()
        seg.append(dict(view=view, branch=branch, group=grp, support_basis=basis, n_anchor_units=len(pos), anchor_units=';'.join(pos.index),
                        km_min=round(pos.min(), 2), km_max=round(pos.max(), 2), support_length_km=round(pos.max() - pos.min(), 2),
                        max_gap_km=round(gaps.max(), 2) if len(gaps) else '', median_gap_km=round(float(np.median(gaps)), 2) if len(gaps) else '',
                        n_time_keys_ge2=int((per >= 2).sum()), n_time_keys_ge3=int((per >= 3).sum()), n_time_keys_ge5=int((per >= 5).sum()),
                        n_time_keys_ge8=int((per >= 8).sum()), interpolable=bool(len(pos) >= 2 and (per >= 2).any())))
pd.DataFrame(seg).to_csv(R5 / 'interpolation_support_segments.csv', index=False, encoding='utf-8')

# entity series verification: metadata / real series / QA'd / spatial-eligible / forecast-eligible (distinct evidence levels)
ents = pd.read_csv(R5 / 'station_entities.csv')
QA_OK = df.quality_flag.astype(str).str.startswith(('UNIFIED_PIPELINE_ACCEPTED', 'DERIVED_ELIGIBLE', 'DAY_QA:MATCH', 'SOURCE_PUBLISHED'))
vrows = []
for e in ents.itertuples(index=False):
    d = df[df.canonical_entity_id == e.entity_id]
    real = d[~d.coordinate_tier.isin(['__none__'])]
    spatial = d[d.coordinate_tier.isin(['STRICT', 'RESEARCH', 'RESEARCH_CANDIDATE', 'SOURCE_CHAINAGE']) & (d.support_km.astype(str) != '') & d.support_km.notna()]
    day_sets = d.groupby(['observation_class', 'statistic']).date.nunique()
    long_ok = day_sets[day_sets >= 365]
    vrows.append(dict(entity_id=e.entity_id, vn_name=e.vn_name, has_source_metadata=True, n_linked_series=d.groupby(['source_dataset', 'source_station_id']).ngroups,
                      n_real_records=len(d), n_days_with_data=d.date.nunique(), n_qa_accepted_records=int(QA_OK.loc[d.index].sum()),
                      n_spatially_usable_records=len(spatial), classes=','.join(sorted(d.observation_class.unique())),
                      series_link_basis=';'.join(sorted(d.series_link_basis.unique())), representative_applied_records=int(d.representative_coordinate_applied.sum()),
                      forecast_eligible_streams_ge365_days=';'.join(f'{c}/{s}:{n}d' for (c, s), n in long_ok.items()),
                      has_real_series=len(d) > 0, has_qa_records=bool(QA_OK.loc[d.index].any()) if len(d) else False,
                      has_spatial_usable=len(spatial) > 0, has_forecast_eligible=len(long_ok) > 0))
v = pd.DataFrame(vrows)
v.to_csv(R5 / 'entity_series_verification.csv', index=False, encoding='utf-8')
print('entities:', len(v), '| with real series:', int(v.has_real_series.sum()), '| QA:', int(v.has_qa_records.sum()),
      '| spatial:', int(v.has_spatial_usable.sum()), '| forecast-eligible:', int(v.has_forecast_eligible.sum()))
print(summ[summ.view.isin(['BEFORE', 'AFTER_TIERS_SOURCE_UNITS', 'AFTER', 'CHAINAGE', 'SURVEY_GPS'])].groupby(['view', 'observation_class'])[['n_records', 'n_days', 'n_anchor_units']].sum().to_string())
