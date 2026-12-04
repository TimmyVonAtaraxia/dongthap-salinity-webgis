"""Four controlled configurations to separate the effect of (1) widening the location policy and (2) merging identities.

  A  current policy (STRICT+RESEARCH)                     + source station id as anchor unit
  B  current policy                                        + canonical entity id as anchor unit
  C  expanded policy (+RESEARCH_CANDIDATE)                 + source station id
  D  expanded policy                                       + canonical entity id
Same records, same exclusions (identity conflicts out), same time keys. Classes A-F never pooled; B (07h fixed time) and
C (daily max / tidal peak) are different statistics: a day present in both is reported once in the union column, never summed.
Compatible anchors: same branch, parameter family, class, statistic, time key (A timestamp; B/C/F date; D month; E period end).
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import station_entity_model as m  # noqa: E402

R5 = m.R5
KS = (2, 3, 5, 8)
df = pd.read_csv(R5 / 'observations_candidate.csv', low_memory=False)
df = df[~df.quality_flag.astype(str).str.startswith('IDENTITY_CONFLICT')].reset_index(drop=True)
df['date'] = pd.to_datetime(df.observation_date.astype(str).str[:10], errors='coerce')
df['month'] = df.date.dt.to_period('M').astype(str)
df['unit_source'] = df.source_station_id
df['unit_entity'] = np.where(df.canonical_entity_id.fillna('') != '', df.canonical_entity_id, df.source_station_id)
df['time_key'] = np.select([df.observation_class == 'A', df.observation_class == 'D'],
                           [df.observation_date.astype(str) + ' ' + df.observation_time_local.fillna('').astype(str), df.month], default=df.date.dt.strftime('%Y-%m-%d'))
df.loc[df.observation_class == 'E', 'time_key'] = df.period_end.fillna(df.observation_date).astype(str)
df['group'] = df.parameter_family + '|' + df.observation_class + '|' + df.statistic

CUR, EXP = ('STRICT', 'RESEARCH'), ('STRICT', 'RESEARCH', 'RESEARCH_CANDIDATE')
CFG = {'A': (CUR, 'unit_source'), 'B': (CUR, 'unit_entity'), 'C': (EXP, 'unit_source'), 'D': (EXP, 'unit_entity')}


def metrics(d, unit):
    if d.empty:
        return None
    per = d.groupby(['group', 'time_key'])[unit].nunique().rename('k').reset_index()
    per = per.merge(d[['group', 'time_key', 'date', 'month']].drop_duplicates(['group', 'time_key']), on=['group', 'time_key'])
    out = dict(n_records=len(d), n_anchor_units=d[unit].nunique(), n_days=d.date.nunique(), n_months=d.month.nunique(), max_simultaneous=int(per.k.max()))
    for k in KS:
        out[f'days_ge{k}'] = per[per.k >= k].date.nunique()
        out[f'months_ge{k}'] = per[per.k >= k].month.nunique()
    return out


rows, union_rows = [], []
for cfg, (tiers, unit) in CFG.items():
    sub = df[df.coordinate_tier.isin(tiers)]
    for (branch, cls), d in sub.groupby(['branch', 'observation_class']):
        r = metrics(d, unit)
        rows.append(dict(config=cfg, policy='current' if tiers == CUR else 'expanded', unit='source_station_id' if unit == 'unit_source' else 'canonical_entity_id',
                         branch=branch, observation_class=cls, **r))
    # B u C per branch: distinct days with either statistic (no double counting of overlapping days)
    for branch, d in sub[sub.observation_class.isin(['B', 'C'])].groupby('branch'):
        per_b = d[d.observation_class == 'B'].groupby(['group', 'time_key'])[unit].nunique().reset_index()
        per_c = d[d.observation_class == 'C'].groupby(['group', 'time_key'])[unit].nunique().reset_index()
        day_b = set(per_b[per_b[unit] >= 5].time_key) if not per_b.empty else set()
        day_c = set(per_c[per_c[unit] >= 5].time_key) if not per_c.empty else set()
        days_b, days_c = set(d[d.observation_class == 'B'].time_key), set(d[d.observation_class == 'C'].time_key)
        union_rows.append(dict(config=cfg, branch=branch, days_B=len(days_b), days_C=len(days_c), days_B_and_C_overlap=len(days_b & days_c),
                               days_B_or_C_no_double_count=len(days_b | days_c), days_ge5_B=len(day_b), days_ge5_C=len(day_c),
                               days_ge5_overlap=len(day_b & day_c), days_ge5_B_or_C=len(day_b | day_c)))
res = pd.DataFrame(rows)
res.to_csv(R5 / 'coverage_four_configs.csv', index=False, encoding='utf-8')
pd.DataFrame(union_rows).to_csv(R5 / 'coverage_four_configs_B_union_C.csv', index=False, encoding='utf-8')

# decomposition for the headline metrics
piv = res.pivot_table(index=['branch', 'observation_class'], columns='config', values=['n_anchor_units', 'n_days', 'days_ge2', 'days_ge3', 'days_ge5'], fill_value=0)
dec = []
for (branch, cls), r in piv.iterrows():
    for metric in ('n_anchor_units', 'n_days', 'days_ge2', 'days_ge3', 'days_ge5'):
        a, b, c, d = (int(r[(metric, k)]) for k in 'ABCD')
        dec.append(dict(branch=branch, observation_class=cls, metric=metric, A=a, B=b, C=c, D=d,
                        identity_merge_effect_current_policy_B_minus_A=b - a, identity_merge_effect_expanded_policy_D_minus_C=d - c,
                        policy_widening_effect_source_units_C_minus_A=c - a, policy_widening_effect_entity_units_D_minus_B=d - b,
                        total_D_minus_A=d - a))
dec = pd.DataFrame(dec)
dec.to_csv(R5 / 'coverage_four_configs_decomposition.csv', index=False, encoding='utf-8')
pd.set_option('display.width', 250)
print(dec[dec.metric.isin(['n_anchor_units', 'days_ge5', 'n_days']) & (dec.total_D_minus_A != 0)].to_string(index=False))
print('identity-merge effect (any metric, any branch/class) nonzero rows:',
      int(((dec.identity_merge_effect_current_policy_B_minus_A != 0) | (dec.identity_merge_effect_expanded_policy_D_minus_C != 0)).sum()))
print(pd.DataFrame(union_rows).query("branch in ['Sông Tiền','Cửa Tiểu','Hàm Luông']").to_string(index=False))
