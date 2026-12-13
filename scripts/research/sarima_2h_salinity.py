"""2-hourly SARIMA control (retrospective). H1 = SARIMA with a 12-step (24 h) season, H2 = ARIMA with lagged FES tide.

Parameters are fitted on the training dry seasons only; each issue time filters readings up to that time.
The series is never interpolated to hourly. Son Doc (GFZ) stops at 2009: the 2013-2016 rows stay closed.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

os.environ.setdefault('OMP_NUM_THREADS', '1')

import numpy as np
import pandas as pd
from joblib import Parallel, delayed

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'scripts/research'))
import sarima_daily_salinity as base

SOURCE = ROOT / 'outputs/daily_research/intraday_twostage_20261212/cleaned_2h.csv'
CANONICAL = ROOT / 'data/derived/station_research_canonical/observations.csv.gz'
TIDE = ROOT / 'data/external/fes2022b_mouths_20261129/hourly_tide.csv'
OUT = ROOT / 'outputs/daily_research/sarima_2h_20261214'
STEP = pd.Timedelta(hours=2)
# 2-hour steps are counted as days; a mid-period origin keeps both the offset and the fake date inside pandas limits
ORIGIN_DAY = pd.Timestamp('2010-01-01')
INDEX_DAY = pd.Timestamp('2000-01-01')
MAX_GAP_STEPS = 60        # 5 days: a longer hole starts a new segment
HORIZONS = (1, 6, 12)
SEASON = 12
SPLIT = {'DEFAULT': ('2023-01-01', None), 'SONDOC': ('2008-01-01', '2010-01-01')}
MAX_LAG_H = 6


def to_step(times):
    """One 2-hour step becomes one "day", so the daily segment filter and forecaster apply unchanged."""
    return INDEX_DAY + pd.to_timedelta(((times - ORIGIN_DAY) // STEP).astype(int), unit='D')


def best_lag(observed, tide, lags=range(MAX_LAG_H + 1)):
    scores = {}
    for lag in lags:
        shifted = tide.reindex(observed.index - pd.Timedelta(hours=lag))
        ok = np.isfinite(shifted.to_numpy()) & np.isfinite(observed.to_numpy())
        if ok.sum() > 100:
            scores[lag] = float(np.corrcoef(observed.to_numpy()[ok], shifted.to_numpy()[ok])[0, 1])
    return max(scores, key=scores.get) if scores else 0


def run_station(station, observed, tide, variants):
    """observed: Series indexed by the real 2-hour timestamps (OK readings only)."""
    base.MAX_GAP = MAX_GAP_STEPS
    cut, end = SPLIT.get(station, SPLIT['DEFAULT'])
    observed = observed.sort_index()
    if end:
        observed = observed[observed.index < pd.Timestamp(end)]
    train_real = observed[observed.index < pd.Timestamp(cut)]
    stepped = observed.copy()
    stepped.index = to_step(observed.index)
    train_cut = to_step(pd.DatetimeIndex([pd.Timestamp(cut)]))[0]
    train = base.segments(stepped[stepped.index < train_cut], MAX_GAP_STEPS)
    info = dict(station_id=station, train_points=int(len(train_real)), split=cut, end=end)
    d = base.differencing(np.concatenate([p.dropna().to_numpy() for p in train])[-5000:])
    chosen = {}
    lag = best_lag(train_real, tide)
    lagged = tide.copy()
    lagged.index = lagged.index + pd.Timedelta(hours=lag)
    first, last = stepped.index[0], stepped.index[-1] + pd.Timedelta(days=max(HORIZONS))
    steps = pd.date_range(first, last)
    real = ORIGIN_DAY + (steps - INDEX_DAY).days.to_numpy() * STEP
    exog = pd.DataFrame(dict(tide=lagged.reindex(real).to_numpy() / 100), index=steps)
    if 'H1' in variants:
        fitted = base.best(base.fit_segments(train, (p, d, q), (P, 0, Q, SEASON))
                           for p in (1, 2, 3) for q in (0, 1) for P, Q in ((1, 0), (1, 1)))
        if fitted:
            chosen['H1'] = (fitted, None)
    if 'H2' in variants and not exog.isna().any().any():
        fitted = base.best(base.fit_segments(train, (p, d, q), (0, 0, 0, 0), exog) for p in (1, 2, 3) for q in (0, 1, 2))
        if fitted:
            chosen['H2'] = (fitted, exog)
    full = base.segments(stepped, MAX_GAP_STEPS)
    test_times = observed.index[observed.index >= pd.Timestamp(cut)]
    rows = []
    for variant, (fitted, x) in chosen.items():
        forecaster = base.Forecaster(full, fitted, x)
        origins = to_step(test_times)
        for when, origin in zip(test_times, origins):
            for k in HORIZONS:
                target = when + k * STEP
                if target not in observed.index:
                    continue
                value = forecaster.predict(origin, k)
                if value is None:
                    continue
                before = target - pd.Timedelta(hours=24)
                rows.append((station, when, target, k, variant, value, float(observed[target]), float(observed[when]),
                             float(observed[before]) if before <= when and before in observed.index else None))
        info[variant] = dict(order=list(fitted['order']), seasonal=list(fitted['seasonal']), aic=round(fitted['aic'], 1))
    info['tide_lag_hours'] = lag
    return info, rows


def point_scores(g, column):
    error = g[column] - g.y
    fresh, said = g.y < 1, g[column] < 1
    return dict(n=len(g), MAE=float(error.abs().mean()), RMSE=float(np.sqrt((error ** 2).mean())),
                fresh_precision=float((fresh & said).sum() / said.sum()) if said.sum() else None,
                fresh_recall=float((fresh & said).sum() / fresh.sum()) if fresh.sum() else None)


def peak_scores(g, column, min_points=8):
    size, hour = [], []
    for _, day in g.groupby(g.target.dt.date):
        if len(day) >= min_points:
            true, guess = day.loc[day.y.idxmax()], day.loc[day[column].idxmax()]
            size.append(abs(day[column].max() - true.y))
            hour.append(abs((guess.target - true.target).total_seconds()) / 3600)
    return dict(days=len(size), peak_MAE=float(np.mean(size)) if size else None,
                peak_hour_MAE=float(np.mean(hour)) if hour else None)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--variants', nargs='+', default=['H1', 'H2'], choices=['H1', 'H2'])
    parser.add_argument('--stations', nargs='+', default=['VAM_KENH', 'HOA_BINH', 'AN_DINH', 'SONDOC'])
    parser.add_argument('--n-jobs', type=int, default=4)
    args = parser.parse_args()
    import statsmodels
    OUT.mkdir(parents=True, exist_ok=True)

    clean = pd.read_csv(SOURCE, parse_dates=['dt'])
    clean = clean[clean.qa_flag == 'OK']
    series = {s: g.drop_duplicates('dt').set_index('dt').man.astype(float) for s, g in clean.groupby('station_id')}
    if 'SONDOC' in args.stations:
        canonical = pd.read_csv(CANONICAL, low_memory=False,
                                usecols=['unit', 'day', 'observation_time_local', 'statistic', 'value_native', 'source_dataset'])
        rows = canonical[(canonical.unit == 'SONDOC') & (canonical.statistic == 'instantaneous_2hourly')
                         & (canonical.source_dataset == 'gfz_4_4_2024_004') & (canonical.day < SPLIT['SONDOC'][1])]
        times = pd.to_datetime(rows.day + ' ' + rows.observation_time_local)
        series['SONDOC'] = pd.Series(rows.value_native.astype(float).to_numpy(), index=times).loc[lambda s: ~s.index.duplicated()]
    tide_rows = pd.read_csv(TIDE, usecols=['station_id', 'observation_time', 'value'])
    tides = {}
    for mouth in ('FES_CUA_TIEU', 'FES_HAM_LUONG'):
        g = tide_rows[tide_rows.station_id == mouth]
        tides[mouth] = pd.Series(g.value.astype(float).to_numpy(), index=pd.to_datetime(g.observation_time).dt.tz_localize(None))

    results = Parallel(n_jobs=args.n_jobs, verbose=5)(
        delayed(run_station)(s, series[s], tides['FES_HAM_LUONG' if s == 'SONDOC' else 'FES_CUA_TIEU'], args.variants)
        for s in args.stations)
    predictions = pd.DataFrame([r for _, rows in results for r in rows],
                               columns=['station_id', 'origin', 'target', 'k', 'variant', 'pred', 'y', 'previous', 'same_hour_yesterday'])
    predictions.to_csv(OUT / 'predictions.csv', index=False)

    wide = predictions.pivot_table(index=['station_id', 'origin', 'target', 'k', 'y', 'previous'], columns='variant', values='pred').reset_index()
    held = predictions.drop_duplicates(['station_id', 'target', 'k'])[['station_id', 'target', 'k', 'same_hour_yesterday']]
    wide = wide.merge(held, on=['station_id', 'target', 'k'])
    table = []
    for (station, k), g in wide.groupby(['station_id', 'k']):
        variants = [v for v in args.variants if v in g and g[v].notna().any()]    # Son Doc has no tide, hence no H2
        methods = {**{v: v for v in variants}, 'HOLD_PREVIOUS': 'previous', 'HOLD_SAME_HOUR': 'same_hour_yesterday'}
        common = g.dropna(subset=variants + ['previous', 'same_hour_yesterday'])
        table += [dict(station_id=station, k=k, hours_ahead=2 * k, method=m, **point_scores(common, column),
                       **peak_scores(common, column)) for m, column in methods.items() if len(common)]
    pd.DataFrame(table).to_csv(OUT / 'metrics.csv', index=False)
    manifest = dict(statsmodels=statsmodels.__version__, nature='RETROSPECTIVE_CONTROL', variants=args.variants,
                    horizons_steps=list(HORIZONS), season_steps=SEASON, max_gap_steps=MAX_GAP_STEPS, splits=SPLIT,
                    inputs_sha256={p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in (SOURCE, CANONICAL, TIDE)},
                    stations=[info for info, _ in results],
                    outputs_sha256={n: hashlib.sha256((OUT / n).read_bytes()).hexdigest() for n in ('predictions.csv', 'metrics.csv')})
    (OUT / 'manifest.json').write_text(json.dumps(manifest, indent=2), encoding='utf-8')
    print(pd.DataFrame(table).round(3).to_string(index=False))


if __name__ == '__main__':
    main()
