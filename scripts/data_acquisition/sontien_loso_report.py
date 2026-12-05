"""Completes the pre-registered LOSO tables (no new tuning, no refit): confusion matrices at 4 g/L, per station / gap strata,
Conservative vs Expanded on the SAME held-out cases, why linear misses peaks; and an audit of the source-chainage subset."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import station_entity_model as m  # noqa: E402

R5 = m.R5
METHODS = ['nearest', 'linear', 'log_linear', 'river_idw', 'euclid_idw']
c = pd.read_csv(R5 / 'sontien_loso_cases.csv')
c = c[c.config != 'Source_chainage']
THR = 4.0


def table(g, k):
    s = g[g[k].notna()]
    if s.empty:
        return None
    e = s[k] - s.observed
    o, p = s.observed >= THR, s[k] >= THR
    tp, fp, tn, fn = int((o & p).sum()), int((~o & p).sum()), int((~o & ~p).sum()), int((o & ~p).sum())
    return dict(n_cases=len(s), n_days=s.date.nunique(), stations=';'.join(sorted(s.held_out.unique())), MAE=e.abs().mean(), RMSE=float(np.sqrt((e ** 2).mean())), bias=e.mean(),
                TP=tp, FP=fp, TN=tn, FN=fn, recall=tp / (tp + fn) if tp + fn else np.nan, specificity=tn / (tn + fp) if tn + fp else np.nan, precision=tp / (tp + fp) if tp + fp else np.nan,
                bias_when_observed_ge4=e[o].mean() if o.any() else np.nan)


rows = []
inter = c[c.interior]
for (cfg, stream), g in inter.groupby(['config', 'stream']):
    strata = [('max_set:all', g)] + [('station:' + s, x) for s, x in g.groupby('held_out')] + [
        ('gap<=10', g[g.bracket_gap_km <= 10]), ('gap10-20', g[(g.bracket_gap_km > 10) & (g.bracket_gap_km <= 20)]), ('gap>20', g[g.bracket_gap_km > 20])]
    for name, s in strata:
        for k in METHODS:
            t = table(s, k)
            if t:
                rows.append(dict(config=cfg, stream=stream, stratum=name, method=k, **t))
# same held-out cases (station, stream, date) evaluable in BOTH Conservative and Expanded
key = ['stream', 'date', 'held_out']
both = inter[inter.config == 'Conservative'][key].merge(inter[inter.config == 'Expanded'][key], on=key)
for cfg in ('Conservative', 'Expanded'):
    g = inter[inter.config == cfg].merge(both, on=key)
    for stream, s in g.groupby('stream'):
        for k in METHODS:
            t = table(s, k)
            if t:
                rows.append(dict(config=cfg, stream=stream, stratum='common_cases_both_configs', method=k, **t))
res = pd.DataFrame(rows)
res.to_csv(R5 / 'sontien_loso_full_tables.csv', index=False, encoding='utf-8')

# ---- why linear misses peaks: its estimate is bounded by the two bracketing observations
obs = pd.read_csv(R5 / 'observations_candidate.csv', low_memory=False)
obs = obs[~obs.quality_flag.astype(str).str.startswith('IDENTITY_CONFLICT') & (obs.branch == 'Sông Tiền') & obs.observation_class.isin(['B', 'C'])
          & obs.coordinate_tier.isin(['STRICT', 'RESEARCH', 'RESEARCH_CANDIDATE'])].copy()
obs['unit'] = np.where(obs.canonical_entity_id.fillna('') != '', obs.canonical_entity_id, obs.source_station_id)
obs['chain'] = pd.to_numeric(obs.support_km, errors='coerce')
STAT = {'fixed_time_07h': 'B 07h', 'tidal_peak_am': 'C đỉnh sáng', 'tidal_peak_pm': 'C đỉnh chiều'}
nb = []
for (stat, day), x in obs[obs.statistic.isin(STAT)].groupby(['statistic', 'observation_date']):
    a = x.groupby('unit').agg(chain=('chain', 'median'), value=('value_native', 'mean')).sort_values('chain').reset_index()
    for i in range(1, len(a) - 1):
        nb.append(dict(stream=STAT[stat], date=day, held_out=a.unit[i], observed=a.value[i], lower_side=a.value[i - 1], upper_side=a.value[i + 1]))
nb = pd.DataFrame(nb)
ev = nb[nb.observed >= THR].copy()
ev['both_neighbours_below4'] = (ev.lower_side < THR) & (ev.upper_side < THR)
ev['observed_above_both_neighbours'] = ev.observed > ev[['lower_side', 'upper_side']].max(axis=1)
ev['one_neighbour_ge4'] = (ev.lower_side >= THR) ^ (ev.upper_side >= THR)
peak = ev.groupby('held_out').agg(events_ge4=('observed', 'size'), observed_mean=('observed', 'mean'), downstream_neighbour_mean=('lower_side', 'mean'),
                                  upstream_neighbour_mean=('upper_side', 'mean'), both_neighbours_below4=('both_neighbours_below4', 'sum'),
                                  one_neighbour_ge4=('one_neighbour_ge4', 'sum'), observed_above_both=('observed_above_both_neighbours', 'sum')).reset_index()
peak.to_csv(R5 / 'sontien_loso_peak_diagnosis.csv', index=False, encoding='utf-8')

# ---- source-chainage audit
pm = pd.read_csv(m.ROOT / 'outputs/data_acquisition_20261203/period_max_observations.csv')
layer = pd.read_csv(R5 / 'observations_candidate.csv', low_memory=False)
lx = layer[(layer.source_dataset == 'xman_bulletins')]
aud = []
for branch, g in lx.groupby('branch'):
    kmg = g[g.coordinate_tier == 'SOURCE_CHAINAGE']
    per = kmg.groupby('period_end').source_station_id.nunique()
    interior_cases = int(sum(max(0, n - 2) for n in per))
    var_periods = int((kmg.groupby('period_end').value_native.nunique() > 1).sum())
    aud.append(dict(branch=branch, rows=len(g), rows_with_chainage=len(kmg), stations=kmg.source_station_id.nunique(), periods=len(per), distinct_values=g.value_native.nunique(),
                    min=g.value_native.min(), median=g.value_native.median(), max=g.value_native.max(), share_at_0_1=float((g.value_native == 0.1).mean()),
                    periods_with_variation=var_periods, max_stations_one_period=int(per.max()) if len(per) else 0, loso_interior_cases_possible=interior_cases))
aud = pd.DataFrame(aud)
aud.to_csv(R5 / 'source_chainage_audit.csv', index=False, encoding='utf-8')
raw = pm[pm.river == 'Sông Tiền']
pd.set_option('display.width', 250)
print('--- common cases (both configs), linear & log-linear')
print(res[(res.stratum == 'common_cases_both_configs') & res.method.isin(['linear', 'log_linear', 'nearest'])][['config', 'stream', 'method', 'n_cases', 'stations', 'MAE', 'bias']].round(3).to_string(index=False))
print('--- Expanded max set, confusion at 4 g/L')
print(res[(res.config == 'Expanded') & (res.stratum == 'max_set:all')][['stream', 'method', 'n_cases', 'n_days', 'TP', 'FP', 'TN', 'FN', 'recall', 'specificity', 'precision', 'bias_when_observed_ge4']].round(3).to_string(index=False))
print('--- peak diagnosis'); print(peak.round(2).to_string(index=False))
print('--- source chainage audit'); print(aud.round(3).to_string(index=False))
print('--- raw bulletin rows Song Tien'); print(raw.groupby(['station', 'km']).value.agg(['count', 'min', 'max']).to_string())
