"""Daily SARIMA control against the serving run (retrospective; never serves, never touches the registry).

Parameters are estimated once on target days before the run's training cut. At each issue date the state is filtered
with readings up to that date only. A gap of more than 30 days starts a new segment with a fresh state.
S0 = ARIMA, S1 = SARIMA with a 15-day season, S2 = ARIMA with astronomical tide of the target day.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import warnings
from pathlib import Path

os.environ.setdefault('OMP_NUM_THREADS', '1')

import numpy as np
import pandas as pd
from joblib import Parallel, delayed
from scipy.optimize import minimize
from statsmodels.tsa.statespace.sarimax import SARIMAX
from statsmodels.tsa.stattools import kpss

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
DELIVERY = ROOT / 'outputs/integration_delivery_20261204'
OUT = ROOT / 'outputs/daily_research/sarima_daily_20261214'
CUT = {'h07': '2025-04-01', 'peak2': '2025-04-01', 'morning': '2024-04-01'}
MIN_TRAIN_DAYS = 120
MAX_GAP = 30
SEASON = 15
SEASONAL_ORDERS = [(1, 0, 0, SEASON), (0, 0, 1, SEASON), (1, 0, 1, SEASON)]
MOUTH = {'CUA_TIEU_SONG_TIEN': 'FES_CUA_TIEU', 'CUA_DAI': 'FES_CUA_DAI', 'HAM_LUONG': 'FES_HAM_LUONG'}


def segments(observed, max_gap=MAX_GAP):
    """Daily NaN-filled pieces of a sparse series; no value is invented and no piece spans a long gap."""
    observed = observed.sort_index()
    if not len(observed):
        return []
    breaks = np.flatnonzero(np.diff(observed.index.values) > np.timedelta64(max_gap, 'D')) + 1
    parts = []
    for chunk in np.split(np.arange(len(observed)), breaks):
        piece = observed.iloc[chunk]
        parts.append(piece.reindex(pd.date_range(piece.index[0], piece.index[-1])))
    return parts


def training_part(observed, cut):
    return observed[observed.index < pd.Timestamp(cut)]


def _exog_for(exog, index):
    return None if exog is None else exog.reindex(index).to_numpy(float)


def _model(part, order, seasonal, exog):
    if len(part) < 3:
        # statsmodels rejects a one-row exog as a constant column; trailing NaN days change no likelihood or state
        part = part.reindex(pd.date_range(part.index[0], periods=3))
    return SARIMAX(part, order=order, seasonal_order=seasonal, exog=_exog_for(exog, part.index),
                   trend='c' if order[1] == 0 else 'n')


def fit_segments(parts, order, seasonal, exog=None):
    """One parameter vector maximising the summed likelihood of independent segments."""
    parts = [p for p in parts if p.notna().sum() > order[0] + order[1] + order[2] + 3]
    if not parts:
        return None
    with warnings.catch_warnings():
        warnings.simplefilter('ignore')
        models = [_model(p, order, seasonal, exog) for p in parts]
        longest = max(models, key=lambda m: int(np.isfinite(m.endog).sum()))
        try:
            start = longest.untransform_params(longest.start_params)
        except (ValueError, np.linalg.LinAlgError):
            start = np.zeros(len(longest.start_params))
            start[-1] = 1.0

        def objective(x):
            try:
                value = -sum(m.loglike(x, transformed=False) for m in models)
            except (ValueError, np.linalg.LinAlgError):
                return 1e12
            return value if np.isfinite(value) else 1e12

        result = minimize(objective, start, method='L-BFGS-B', options=dict(maxiter=60))
        params = models[0].transform_params(result.x)
    llf = -float(result.fun)
    if not np.isfinite(llf) or result.fun >= 1e12:
        return None
    return dict(params=np.asarray(params, float), order=order, seasonal=seasonal, aic=2 * len(params) - 2 * llf)


class Forecaster:
    """Filter each segment once with fixed parameters; a forecast from day t uses the state predicted from data <= t."""

    def __init__(self, parts, fitted, exog=None):
        self.params = np.array(fitted['params'])
        self.exog = exog
        self.pieces = []
        with warnings.catch_warnings():
            warnings.simplefilter('ignore')
            for part in parts:
                model = _model(part, fitted['order'], fitted['seasonal'], exog)
                filtered = model.filter(self.params)
                ssm = model.ssm
                intercept = np.asarray(ssm['state_intercept'])
                self.pieces.append(dict(
                    start=part.index[0], end=part.index[-1], state=np.asarray(filtered.predicted_state),
                    design=np.asarray(ssm['design']).reshape(ssm.design.shape[0], ssm.design.shape[1], -1)[:, :, 0],
                    transition=np.asarray(ssm['transition']).reshape(ssm.transition.shape[0], ssm.transition.shape[1], -1)[:, :, 0],
                    intercept=intercept.reshape(intercept.shape[0], -1)[:, 0]))
        names = model.param_names if parts else []
        self.beta = None if exog is None else np.array([self.params[names.index(n)] for n in names if n.startswith('x')])

    def predict(self, origin, h):
        piece = next((p for p in reversed(self.pieces) if p['start'] <= origin), None)
        if piece is None or (origin - piece['end']).days > MAX_GAP:
            return None
        day = min(origin, piece['end'])
        state = piece['state'][:, (day - piece['start']).days + 1]
        for _ in range((origin - day).days + h - 1):
            state = piece['transition'] @ state + piece['intercept']
        value = float(piece['design'][0] @ state)
        if self.exog is not None:
            target = origin + pd.Timedelta(days=h)
            if target not in self.exog.index:
                return None
            value += float(self.exog.loc[target].to_numpy(float) @ self.beta)
        return max(0.0, value)


def differencing(values):
    if len(values) < 30 or np.ptp(values) == 0:
        return 0
    with warnings.catch_warnings():
        warnings.simplefilter('ignore')
        return int(kpss(values, regression='c', nlags='auto')[1] < .05)


def best(candidates):
    fitted = [f for f in candidates if f is not None]
    return min(fitted, key=lambda f: f['aic']) if fitted else None


def run_station(kind, station, observed, exog, origins, variants, min_train_days=MIN_TRAIN_DAYS):
    """observed: Series of this station's labels; origins: list of (origin, h) to forecast."""
    train = segments(training_part(observed, CUT[kind]))
    days = int(sum(p.notna().sum() for p in train))
    info = dict(kind=kind, station_id=station, train_days=days)
    if days < min_train_days:
        return dict(info, status='TOO_FEW_TRAINING_DAYS'), []
    d = differencing(np.concatenate([p.dropna().to_numpy() for p in train]))
    orders = [(p, d, q) for p in range(3) for q in range(3) if p + q]
    base = best(fit_segments(train, order, (0, 0, 0, 0)) for order in orders)
    if base is None:
        return dict(info, status='FIT_FAILED'), []
    chosen = {}
    if 'S0' in variants:
        chosen['S0'] = (base, None)
    if 'S1' in variants:
        seasonal = best(fit_segments(train, base['order'], s) for s in SEASONAL_ORDERS)
        if seasonal:
            chosen['S1'] = (seasonal, None)
    if 'S2' in variants and exog is not None:
        with_tide = fit_segments(train, base['order'], (0, 0, 0, 0), exog)
        if with_tide:
            chosen['S2'] = (with_tide, exog)
    full = segments(observed)
    rows = []
    for variant, (fitted, x) in chosen.items():
        forecaster = Forecaster(full, fitted, x)
        for origin, h in origins:
            value = forecaster.predict(origin, h)
            if value is not None:
                rows.append((kind, station, origin, origin + pd.Timedelta(days=h), h, variant, value))
        info[variant] = dict(order=list(fitted['order']), seasonal=list(fitted['seasonal']), aic=round(fitted['aic'], 2))
    return dict(info, status='OK'), rows


def tide_exog(tides, river_system, kind):
    mouth = MOUTH.get(river_system)
    if not mouth:
        return None
    rows = {pd.Timestamp(day): (hi / 100, spread / 100) for (key, day), (hi, spread) in tides.items() if key == mouth}
    frame = pd.DataFrame.from_dict(rows, orient='index', columns=['tide_max', 'tide_range']).sort_index()
    if kind == 'morning':
        frame.index = frame.index + pd.Timedelta(days=1)
    return frame


def scores(group):
    error = group.value - group.y
    r = float(np.corrcoef(group.value, group.y)[0, 1]) if len(group) > 2 and group.y.std() > 0 and group.value.std() > 0 else None
    return dict(n=len(group), MAE=float(error.abs().mean()), RMSE=float(np.sqrt((error ** 2).mean())), r=r,
                missed_4=int(((group.y >= 4) & (group.value < 4)).sum()), false_4=int(((group.y < 4) & (group.value >= 4)).sum()))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--kinds', nargs='+', default=['h07', 'peak2', 'morning'], choices=sorted(CUT))
    parser.add_argument('--variants', nargs='+', default=['S0', 'S1', 'S2'], choices=['S0', 'S1', 'S2'])
    parser.add_argument('--n-jobs', type=int, default=8)
    parser.add_argument('--min-train-days', type=int, default=MIN_TRAIN_DAYS)
    parser.add_argument('--out', default=None, help='output folder; a lower training threshold must not overwrite the main run')
    args = parser.parse_args()
    out = Path(args.out) if args.out else OUT
    if args.min_train_days != MIN_TRAIN_DAYS and out == OUT:
        parser.error('--min-train-days below the protocol needs a separate --out')
    import statsmodels
    sys.path.insert(0, str(ROOT / 'scripts/research'))
    import train_daily_delivery as delivery
    from backend.services import station_research

    pointer = json.loads((DELIVERY / 'latest_trained_daily.json').read_text(encoding='utf-8'))
    run = DELIVERY / 'trained_daily' / pointer['run_id']
    out.mkdir(parents=True, exist_ok=True)
    table = pd.read_csv(run / 'input_targets.csv.gz', parse_dates=['date'])
    stations = station_research.snapshot()['stations']
    tides = delivery.load_tides()
    inputs = {'input_targets.csv.gz': delivery.sha(run / 'input_targets.csv.gz')}
    tasks, evaluations = [], {}
    for kind in args.kinds:
        name = f'evaluation_{kind}_RF.csv.gz'
        inputs[name] = delivery.sha(run / name)
        frame = pd.read_csv(run / name, parse_dates=['origin', 'target_date'])
        evaluations[kind] = frame[frame.scenario == 'NATURAL']
        for station, part in evaluations[kind].groupby('station_id'):
            own = table[(table.target_type == kind) & (table.station_id == station)]
            observed = own.drop_duplicates('date', keep='last').set_index('date').value.astype(float)
            exog = tide_exog(tides, (stations.get(station) or {}).get('river_system'), kind)
            tasks.append((kind, station, observed, exog, list(zip(part.origin, part.h.astype(int))), args.variants, args.min_train_days))
    print(f'{len(tasks)} station series', flush=True)
    results = Parallel(n_jobs=args.n_jobs, verbose=5)(delayed(run_station)(*task) for task in tasks)

    infos = [info for info, _ in results]
    predictions = pd.DataFrame([row for _, rows in results for row in rows],
                               columns=['kind', 'station_id', 'origin', 'target_date', 'h', 'variant', 'pred'])
    predictions.to_csv(out / 'predictions.csv', index=False)

    keys = ['station_id', 'origin', 'h']
    metric_rows, paired_rows = [], []
    for kind, evaluation in evaluations.items():
        wide = predictions[predictions.kind == kind].pivot_table(index=keys, columns='variant', values='pred')
        joined = evaluation.dropna(subset=['persistence', 'y', 'pred']).merge(wide.reset_index(), on=keys)
        variants = [v for v in args.variants if v in joined]
        joined['season'] = np.where(joined.target_date.dt.month.isin([12, 1, 2, 3, 4, 5]), 'DRY', 'WET')
        methods = dict(RF='pred', PERSISTENCE='persistence', **{v: v for v in variants})
        common = joined.dropna(subset=variants)
        for method, column in methods.items():
            for (station, h, season), group in common.groupby(['station_id', 'h', 'season']):
                metric_rows.append(dict(kind=kind, method=method, station_id=station, h=h, season=season,
                                        **scores(group.assign(value=group[column]))))
            for (h, season), group in common.groupby(['h', 'season']):
                paired_rows.append(dict(kind=kind, method=method, h=h, season=season, stations=group.station_id.nunique(),
                                        **scores(group.assign(value=group[column]))))
    pd.DataFrame(metric_rows).to_csv(out / 'metrics.csv', index=False)
    pd.DataFrame(paired_rows).to_csv(out / 'paired_vs_rf.csv', index=False)
    manifest = dict(run_id=pointer['run_id'], statsmodels=statsmodels.__version__, inputs_sha256=inputs,
                    variants=args.variants, train_cut={k: CUT[k] for k in args.kinds}, season_days=SEASON,
                    max_gap_days=MAX_GAP, min_train_days=args.min_train_days,
                    order_rule='d by KPSS on training values; p,q in 0..2 by AIC; S1 and S2 reuse (p,d,q) of S0',
                    nature='RETROSPECTIVE_CONTROL', stations=infos,
                    outputs_sha256={n: hashlib.sha256((out / n).read_bytes()).hexdigest()
                                    for n in ('predictions.csv', 'metrics.csv', 'paired_vs_rf.csv')})
    (out / 'manifest.json').write_text(json.dumps(manifest, indent=2), encoding='utf-8')
    print(pd.DataFrame(paired_rows).query('h == 1').to_string(index=False))


if __name__ == '__main__':
    main()
