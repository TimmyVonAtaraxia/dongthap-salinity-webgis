"""Leave-one-station-out interpolation benchmark on Song Tien, exactly as pre-registered in
docs/research/anchor_density_benchmark_protocol_2026-12-03.md (Protocol v2 + Addendum 1). No parameter is chosen on results.
Does not touch B0/B0'/B1. Read-only inputs; writes round5/sontien_loso_*.csv
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import station_entity_model as m  # noqa: E402

R5 = m.R5
IDW_P, LOG_C, SHIFT_KM, THRESHOLDS, REPS, SEED = 2.0, 0.1, 1.5, (1.0, 4.0), 2000, 20261203
METHODS = ['nearest', 'linear', 'log_linear', 'river_idw', 'euclid_idw']
BRAID = 'CAU_TRUONG_CHINH_TRI'

obs = pd.read_csv(R5 / 'observations_candidate.csv', low_memory=False)
obs = obs[~obs.quality_flag.astype(str).str.startswith('IDENTITY_CONFLICT') & (obs.branch == 'Sông Tiền')].copy()
obs['unit'] = np.where(obs.canonical_entity_id.fillna('') != '', obs.canonical_entity_id, obs.source_station_id)
obs['chain'] = pd.to_numeric(obs.support_km, errors='coerce')
units = pd.read_csv(R5 / 'sontien_anchor_units.csv').set_index('unit')

CONFIGS = {
    'Conservative': dict(tiers=['STRICT', 'RESEARCH'], classes=['B', 'C'], drop=[]),
    'Expanded': dict(tiers=['STRICT', 'RESEARCH', 'RESEARCH_CANDIDATE'], classes=['B', 'C'], drop=[]),
    'Expanded_without_braid': dict(tiers=['STRICT', 'RESEARCH', 'RESEARCH_CANDIDATE'], classes=['B', 'C'], drop=[BRAID]),
    'Source_chainage': dict(tiers=['SOURCE_CHAINAGE'], classes=['E'], drop=[]),
}
STREAMS = {'fixed_time_07h': 'B 07h', 'tidal_peak_am': 'C đỉnh sáng', 'tidal_peak_pm': 'C đỉnh chiều', 'period_max': 'E cực đại kỳ'}


def idw(dist, vals):
    dist = np.asarray(dist, float)
    if (dist < 1e-9).any():
        return float(np.mean(np.asarray(vals)[dist < 1e-9]))
    w = dist ** -IDW_P
    return float(np.sum(w * vals) / np.sum(w))


def estimate(x0, xs, vs, xy0, xys):
    order = np.argsort(xs)
    xs, vs = xs[order], vs[order]
    xys = [xys[i] for i in order] if xys is not None else None
    out = {k: np.nan for k in METHODS}
    interior = bool((xs < x0).any() and (xs > x0).any())
    out['nearest'] = float(vs[np.argmin(np.abs(xs - x0))])
    out['river_idw'] = idw(np.abs(xs - x0), vs)
    if xys is not None:
        out['euclid_idw'] = idw([m.haversine_km(xy0[0], xy0[1], a, b) for a, b in xys], vs)
    gap = np.nan
    if interior:
        lo, hi = np.where(xs < x0)[0][-1], np.where(xs > x0)[0][0]
        f = (x0 - xs[lo]) / (xs[hi] - xs[lo])
        out['linear'] = float(vs[lo] + f * (vs[hi] - vs[lo]))
        a, b = np.log10(vs[lo] + LOG_C), np.log10(vs[hi] + LOG_C)
        out['log_linear'] = float(10 ** (a + f * (b - a)) - LOG_C)
        gap = float(xs[hi] - xs[lo])
    return out, interior, gap


def run(shift_sign):
    cases = []
    for cfg, c in CONFIGS.items():
        d = obs[obs.coordinate_tier.isin(c['tiers']) & obs.observation_class.isin(c['classes']) & obs.chain.notna() & obs.statistic.isin(STREAMS) & ~obs.unit.isin(c['drop'])]
        for stat, g in d.groupby('statistic'):
            for day, x in g.groupby('time_key' if 'time_key' in g else 'observation_date'):
                a = x.groupby('unit').agg(chain=('chain', 'median'), value=('value_native', 'mean')).sort_values('chain').reset_index()
                if len(a) < 3:
                    continue
                ch = a.chain.to_numpy(float)
                if shift_sign:  # pre-registered coordinate-uncertainty scenarios: alternate +/- 1.5 km in chainage order
                    ch = ch + shift_sign * SHIFT_KM * np.where(np.arange(len(ch)) % 2 == 0, 1.0, -1.0)
                vals = a.value.to_numpy(float)
                have_xy = all(u in units.index for u in a.unit)
                xy = [(units.loc[u, 'lat'], units.loc[u, 'lon']) for u in a.unit] if have_xy else None
                for i, u in enumerate(a.unit):
                    keep = np.arange(len(a)) != i
                    est, interior, gap = estimate(ch[i], ch[keep], vals[keep], xy[i] if xy else None, [xy[j] for j in range(len(a)) if j != i] if xy else None)
                    cases.append(dict(config=cfg, stream=STREAMS[stat], date=day, month=str(day)[:7], held_out=u, observed=vals[i], interior=interior, bracket_gap_km=gap,
                                      n_remaining=int(keep.sum()), **est))
    return pd.DataFrame(cases)


def metrics(g, method):
    e = g[method] - g.observed
    out = dict(n=int(e.notna().sum()), MAE=e.abs().mean(), RMSE=float(np.sqrt((e ** 2).mean())), bias=e.mean(),
               log_MAE=(np.log10(g[method].clip(lower=0) + LOG_C) - np.log10(g.observed + LOG_C)).abs().mean())
    for t in THRESHOLDS:
        obs_hi, est_hi = g.observed >= t, g[method] >= t
        out[f'events_ge{t:g}'] = int(obs_hi.sum())
        out[f'POD{t:g}'] = float((obs_hi & est_hi).sum() / obs_hi.sum()) if obs_hi.sum() else np.nan
        out[f'FAR{t:g}'] = float((~obs_hi & est_hi).sum() / est_hi.sum()) if est_hi.sum() else np.nan
    return out


def boot(g, methods):
    """Month-block bootstrap: 95% CI of MAE and of the paired MAE difference vs linear."""
    rng = np.random.default_rng(SEED)
    err = {k: (g[k] - g.observed).abs() for k in methods}
    by = pd.DataFrame(err).assign(month=g.month.values).groupby('month')
    sums, n = by[methods].sum(), by.size()
    idx = rng.integers(0, len(n), size=(REPS, len(n)))
    totals = n.to_numpy()[idx].sum(axis=1)
    mae = {k: sums[k].to_numpy()[idx].sum(axis=1) / totals for k in methods}
    out = {}
    for k in methods:
        lo, hi = np.percentile(mae[k], [2.5, 97.5])
        out[k] = dict(MAE_ci_low=lo, MAE_ci_high=hi)
        if k != 'linear' and 'linear' in methods:
            dlo, dhi = np.percentile(mae[k] - mae['linear'], [2.5, 97.5])
            out[k].update(diff_vs_linear_low=dlo, diff_vs_linear_high=dhi, differs_from_linear=bool(dlo > 0 or dhi < 0))
    return out, len(n)


base = run(0)
base.to_csv(R5 / 'sontien_loso_cases.csv', index=False, encoding='utf-8')
rows = []
for (cfg, stream), g in base.groupby(['config', 'stream']):
    interior = g[g.interior]
    strata = {'interior_common_set': interior, 'interior_gap_le10km': interior[interior.bracket_gap_km <= 10],
              'interior_gap_10_20km': interior[(interior.bracket_gap_km > 10) & (interior.bracket_gap_km <= 20)],
              'interior_gap_gt20km': interior[interior.bracket_gap_km > 20], 'extrapolation_only': g[~g.interior]}
    for name, s in strata.items():
        if s.empty:
            continue
        methods = [k for k in METHODS if s[k].notna().all()]  # common set: only methods that can estimate every case
        ci, blocks = boot(s, methods)
        for k in methods:
            rows.append(dict(config=cfg, stream=stream, stratum=name, method=k, stations=s.held_out.nunique(), days=s.date.nunique(), month_blocks=blocks, **metrics(s, k), **ci[k]))
    for st, s in interior.groupby('held_out'):
        for k in [k for k in METHODS if s[k].notna().all()]:
            rows.append(dict(config=cfg, stream=stream, stratum='by_station:' + st, method=k, stations=1, days=s.date.nunique(), **metrics(s, k)))
res = pd.DataFrame(rows)
res.to_csv(R5 / 'sontien_loso_metrics.csv', index=False, encoding='utf-8')

sens = []
for sign, label in ((1, 'S+'), (-1, 'S-')):
    alt = run(sign)
    for (cfg, stream), g in alt[alt.interior].groupby(['config', 'stream']):
        b = base[base.interior & (base.config == cfg) & (base.stream == stream)]
        for k in METHODS:
            if g[k].notna().all() and b[k].notna().all() and len(g) and len(b):
                sens.append(dict(scenario=label, config=cfg, stream=stream, method=k, n=len(g), MAE=(g[k] - g.observed).abs().mean(), MAE_base=(b[k] - b.observed).abs().mean(),
                                 delta=(g[k] - g.observed).abs().mean() - (b[k] - b.observed).abs().mean()))
pd.DataFrame(sens).to_csv(R5 / 'sontien_loso_sensitivity.csv', index=False, encoding='utf-8')

pd.set_option('display.width', 250)
show = res[res.stratum == 'interior_common_set'][['config', 'stream', 'method', 'n', 'stations', 'month_blocks', 'MAE', 'MAE_ci_low', 'MAE_ci_high', 'RMSE', 'bias', 'POD4', 'FAR4', 'differs_from_linear', 'diff_vs_linear_low', 'diff_vs_linear_high']]
print(show.round(3).to_string(index=False))
print('\nby gap stratum (Expanded):')
print(res[(res.config == 'Expanded') & res.stratum.str.startswith('interior_gap')][['stream', 'stratum', 'method', 'n', 'MAE', 'bias']].round(3).to_string(index=False))
print('\nsensitivity |delta| max by config/method:')
s = pd.DataFrame(sens)
print(s.assign(a=s.delta.abs()).groupby(['config', 'method']).a.max().round(3).to_string())
