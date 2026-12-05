"""QA pass on jica_table46_hourly.csv (WP8): classify every day where the printed daily Max/Min does
not match the max/min of that day's printed hourly values. Two cases are NOT the same finding:

- OUTSIDE_SAMPLED_RANGE: the reported extreme is more extreme than every sampled hour that day. This
  is consistent with an incomplete measurement schedule (only some hours transcribed into this table)
  and is NOT asserted to be a document error.
- WITHIN_SAMPLED_RANGE_CONTRADICTION: the reported extreme falls strictly inside the range already
  covered by the sampled hours (e.g. a reported max lower than an hourly value that day, or a reported
  min higher than an hourly value that day). No incomplete-schedule explanation can produce this: more
  data can only widen the true max/min, never narrow it below an already-recorded value. These are kept
  as a genuine source inconsistency, not corrected.

Also flags duplicate (station, year, month, day) keys, which would otherwise silently average together
two different printed rows.
"""
from pathlib import Path

import pandas as pd

OUT = Path(__file__).resolve().parents[2] / 'outputs/data_acquisition_20261203/round5'
d = pd.read_csv(OUT / 'jica_table46_hourly.csv')
h = d[d.kind == 'hour']
mx = d[(d.kind == 'daily_extreme') & (d.column == 'max')][['station', 'year', 'month', 'day', 'value_g_l']].rename(columns={'value_g_l': 'reported_max'})
mn = d[(d.kind == 'daily_extreme') & (d.column == 'min')][['station', 'year', 'month', 'day', 'value_g_l']].rename(columns={'value_g_l': 'reported_min'})

dup_key = ['station', 'year', 'month', 'day']
dup_counts = mx.groupby(dup_key).size()
duplicated_days = dup_counts[dup_counts > 1].reset_index()[dup_key]

g = h.groupby(dup_key).agg(hourly_max=('value_g_l', 'max'), hourly_min=('value_g_l', 'min'), n_hours=('value_g_l', 'size')).reset_index()
chk = g.merge(mx, on=dup_key).merge(mn, on=dup_key)
chk['max_mismatch'] = (chk.hourly_max - chk.reported_max).abs() > 0.01
chk['min_mismatch'] = (chk.hourly_min - chk.reported_min).abs() > 0.01
chk['is_duplicate_day_key'] = chk.set_index(dup_key).index.isin(duplicated_days.set_index(dup_key).index)


def classify(r):
    if r.is_duplicate_day_key:
        return 'DUPLICATE_DAY_KEY_IN_SOURCE_TABLE'
    if not (r.max_mismatch or r.min_mismatch):
        return 'MATCH'
    outside = True
    if r.max_mismatch and r.reported_max < r.hourly_max - 0.01:
        outside = False
    if r.min_mismatch and r.reported_min > r.hourly_min + 0.01:
        outside = False
    return 'OUTSIDE_SAMPLED_RANGE_consistent_with_partial_hours' if outside else 'WITHIN_SAMPLED_RANGE_CONTRADICTION'


chk['qa_flag'] = chk.apply(classify, axis=1)
chk.to_csv(OUT / 'jica_table46_qa.csv', index=False)
print(chk.qa_flag.value_counts().to_string())
print()
print(chk[chk.qa_flag == 'WITHIN_SAMPLED_RANGE_CONTRADICTION'][['station', 'year', 'month', 'day', 'n_hours', 'hourly_max', 'reported_max', 'hourly_min', 'reported_min']].to_string(index=False))
