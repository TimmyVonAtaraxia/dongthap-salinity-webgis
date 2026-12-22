"""SVR on the exact DIRECT_DAILY_V2 feature set, scored against the served Random Forest and persistence.

Research only. Reads the feature tables and RF evaluation files of the served run, fits an RBF SVR on the same
training rows and the same columns (residual target, same sample weights), and scores the same test rows.
Writes only to outputs/daily_research/svr_daily_v2_20261217/. It never touches the served run, the pointer
latest_trained_daily.json, the registry or the database. Hyper-parameters are fixed before looking at the test
split (C = 1, epsilon = 0.1, gamma = 'scale') and are not tuned. Two designs are fitted (one SVR for all rows, or one per
history state); the validation split, not the test split, picks between them.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import numpy as np
import pandas as pd
from sklearn.preprocessing import StandardScaler
from sklearn.svm import SVR
import train_daily_delivery as t

RUN = ROOT / 'outputs/integration_delivery_20261204/trained_daily/20261211T151151878486Z'
OUT = ROOT / 'outputs/daily_research/svr_daily_v2_20261217'
HORIZONS = range(1, 8)


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def columns_for(frame):
    meta = {'station_id', 'origin', 'target_date', 'y', 'persistence', 'scenario'}
    ids = sorted(c for c in frame.columns if c.startswith('station_') and c != 'station_id')
    cols = t.CORE + t.METEO_FEATURES + sorted(ids, key=lambda c: int(c.split('_')[1]))
    missing = [c for c in cols if c not in frame.columns]
    if missing:
        raise ValueError(f'columns missing from the feature table: {missing[:5]}')
    return cols


def fit_svr(train, columns, c, epsilon):
    a = train[columns].to_numpy(float)
    y = train.y.to_numpy(float) - t._anchor(train)
    sizes = train.groupby(['station_id', 'h', 'scenario']).y.transform('size').to_numpy()
    w = 1 / sizes
    w /= w.mean()
    xs = StandardScaler().fit(a)
    ys = StandardScaler().fit(y.reshape(-1, 1))
    model = SVR(kernel='rbf', C=c, epsilon=epsilon, gamma='scale', cache_size=2000)
    model.fit(xs.transform(a), ys.transform(y.reshape(-1, 1)).ravel(), sample_weight=w)
    return model, xs, ys


def predict_svr(bundle, frame, columns):
    model, xs, ys = bundle
    z = model.predict(xs.transform(frame[columns].to_numpy(float)))
    y = ys.inverse_transform(z.reshape(-1, 1)).ravel() + t._anchor(frame)
    return np.maximum(0., y)


def fit_variant(variant, train, columns, c, epsilon):
    """'single': one SVR for every row. 'by_history': one SVR for rows with usable own history, one for rows without,
    because the residual target means a change from the latest value in the first group and a level in the second."""
    if variant == 'single':
        return {'all': fit_svr(train, columns, c, epsilon)}
    has = train.own_missing.to_numpy() == 0
    return {'hist': fit_svr(train[has], columns, c, epsilon), 'nohist': fit_svr(train[~has], columns, c, epsilon)}


def predict_variant(variant, bundles, frame, columns):
    if variant == 'single':
        return predict_svr(bundles['all'], frame, columns)
    out = np.zeros(len(frame))
    has = frame.own_missing.to_numpy() == 0
    if has.any():
        out[has] = predict_svr(bundles['hist'], frame[has], columns)
    if (~has).any():
        out[~has] = predict_svr(bundles['nohist'], frame[~has], columns)
    return out


def macro(frame, col):
    """Station-macro MAE: mean over stations of each station's mean absolute error."""
    err = (frame[col] - frame.y).abs()
    return float(err.groupby(frame.station_id).mean().mean())


def summarise(kind, rf, svr):
    key = ['station_id', 'origin', 'target_date', 'h', 'scenario']
    both = rf.merge(svr[key + ['pred']], on=key, suffixes=('_rf', '_svr'))
    if len(both) != len(rf) or len(both) != len(svr):
        raise ValueError(f'{kind}: RF and SVR test rows do not match ({len(rf)}, {len(svr)}, {len(both)})')
    rows = []
    for (scenario, h), g in both.groupby(['scenario', 'h']):
        if scenario == 'NATURAL':
            g = g[g.persistence.notna()]
        if g.empty:
            continue
        row = dict(kind=kind, scenario=scenario, h=int(h), n=len(g), stations=int(g.station_id.nunique()),
                   MAE_rf=macro(g, 'pred_rf'), MAE_svr=macro(g, 'pred_svr'))
        for tag, col in (('rf', 'pred_rf'), ('svr', 'pred_svr')):
            e = g[col] - g.y
            row[f'RMSE_{tag}'] = float(np.sqrt(np.mean(e ** 2)))
            row[f'bias_{tag}'] = float(e.mean())
            row[f'missed4_{tag}'] = int(((g.y >= 4) & (g[col] < 4)).sum())
            row[f'false4_{tag}'] = int(((g.y < 4) & (g[col] >= 4)).sum())
        if scenario == 'NATURAL':
            e = g.persistence - g.y
            row['MAE_persistence'] = macro(g.assign(pers=g.persistence), 'pers')
            row['RMSE_persistence'] = float(np.sqrt(np.mean(e ** 2)))
            row['bias_persistence'] = float(e.mean())
            row['missed4_persistence'] = int(((g.y >= 4) & (g.persistence < 4)).sum())
            row['false4_persistence'] = int(((g.y < 4) & (g.persistence >= 4)).sum())
        rows.append(row)
    return rows


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--kinds', nargs='+', default=['h07', 'peak2', 'morning'], choices=['h07', 'peak2', 'morning'])
    parser.add_argument('--C', type=float, default=1.0)
    parser.add_argument('--epsilon', type=float, default=0.1)
    args = parser.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    summary, station_rows, validation_rows, timing = [], [], [], {}
    for kind in args.kinds:
        frame = pd.read_csv(RUN / f'features_{kind}.csv.gz', parse_dates=['origin', 'target_date'])
        columns = columns_for(frame)
        tr, va, te = t.split_masks(frame, kind)
        train, validation, test = frame[tr], frame[va], frame[te]
        print(json.dumps(dict(stage='FIT', kind=kind, train=len(train), validation=len(validation), test=len(test), columns=len(columns))), flush=True)
        rf = pd.read_csv(RUN / f'evaluation_{kind}_RF.csv.gz', parse_dates=['origin', 'target_date'])
        val_scores = {}
        fitted = {}
        for variant in ('single', 'by_history'):
            start = time.time()
            fitted[variant] = fit_variant(variant, train, columns, args.C, args.epsilon)
            timing[f'{kind}_{variant}'] = round(time.time() - start, 1)
            vp = predict_variant(variant, fitted[variant], validation, columns)
            vv = validation.assign(pred=vp)
            vv = vv[(vv.scenario == 'NATURAL') & vv.persistence.notna()]
            val_scores[variant] = macro(vv, 'pred')
            validation_rows.append(dict(kind=kind, variant=variant, validation_macro_MAE_natural=val_scores[variant], n=len(vv)))
        chosen = min(val_scores, key=val_scores.get)
        print(json.dumps(dict(stage='SELECT', kind=kind, validation=val_scores, chosen=chosen)), flush=True)
        for variant in ('single', 'by_history'):
            pred = predict_variant(variant, fitted[variant], test, columns)
            out = test[['station_id', 'origin', 'target_date', 'h', 'scenario', 'y', 'persistence']].copy()
            out['pred'] = pred
            out.to_csv(OUT / f'evaluation_{kind}_SVR_{variant}.csv.gz', index=False, compression='gzip')
            station_rows.extend(dict(kind=kind, family='SVR', variant=variant, split='test', **m) for m in t.metrics(test, pred))
            summary.extend(dict(variant=variant, chosen=int(variant == chosen), **r) for r in summarise(kind, rf, out))
        pd.DataFrame(summary).to_csv(OUT / 'comparison_summary.csv', index=False)
        pd.DataFrame(station_rows).to_csv(OUT / 'metrics_svr.csv', index=False)
        pd.DataFrame(validation_rows).to_csv(OUT / 'validation_selection.csv', index=False)
    manifest = dict(
        created_at=datetime.now(timezone.utc).isoformat(),
        source_run='20261211T151151878486Z', source_manifest_sha256=sha(RUN / 'manifest.json'),
        model=dict(family='SVR', kernel='rbf', C=args.C, epsilon=args.epsilon, gamma='scale', target='residual', variants='single | by_history, chosen on validation',
                   scaling='StandardScaler on features and on the residual target', sample_weights='1 / size of station x h x scenario'),
        features='same columns as the served run (CORE + 8 Open-Meteo + station one-hot)',
        protocol='same chronological split and the same test rows as the served Random Forest; hyper-parameters fixed before scoring',
        fit_seconds=timing, operational_use=False,
        files={p.name: sha(p) for p in sorted(OUT.iterdir()) if p.is_file() and p.name != 'manifest.json'})
    (OUT / 'manifest.json').write_text(json.dumps(manifest, indent=2), encoding='utf-8')
    print(json.dumps(dict(stage='COMPLETE', folder=str(OUT))), flush=True)


if __name__ == '__main__':
    main()
