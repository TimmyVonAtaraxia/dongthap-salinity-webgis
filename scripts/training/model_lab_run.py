"""One trial Random Forest on the serving run's own features (plan 16/12, việc 10).

    python scripts/training/model_lab_run.py <serving run folder> <output folder with params.json>

Learns on days before the training cut and is scored on the validation window only; the final test days are not read
into any number. Writes result.json in the output folder and nothing else.
"""
import argparse
import hashlib
import json
import os
import threading
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestRegressor

SHOWN_HORIZONS = (1, 3, 7)


def anchor(frame):
    # the serving model learns the change from the latest own reading when one is recent enough
    return np.where(frame.own_missing.to_numpy() == 0, frame.latest.to_numpy(float), 0.)


def windows(frame, train_end, validation_end):
    """Same cut as the serving run: Sơn Đốc teaches only up to 2009 and is never scored."""
    train_end, validation_end = pd.Timestamp(train_end), pd.Timestamp(validation_end)
    old = frame.station_id == 'SONDOC'
    train = (frame.target_date < train_end) & (~old | (frame.target_date <= '2009-12-31'))
    score = ~old & (frame.origin >= train_end) & (frame.target_date < validation_end)
    return frame[train], frame[score]


def fit(train, columns, params, seed=42, max_features=1 / 3, jobs=-1):
    if 'own_missing' in train.columns:
        train = train[train['own_missing'] == 0]
    if 'scenario' in train.columns and (train['scenario'] == 'NATURAL').all():
        sizes = train.groupby(['station_id', 'h']).y.transform('size').to_numpy()
    else:
        sizes = train.groupby(['station_id', 'h', 'scenario']).y.transform('size').to_numpy()
    weights = 1 / sizes
    weights /= weights.mean()
    model = RandomForestRegressor(n_estimators=params['trees'], max_depth=params['max_depth'],
                                  min_samples_leaf=params['min_leaf'], max_features=max_features,
                                  random_state=seed, n_jobs=jobs)
    model.fit(train[columns].to_numpy(float), train.y.to_numpy(float) - anchor(train), sample_weight=weights)
    return model


def predict(model, frame, columns):
    return np.clip(model.predict(frame[columns].to_numpy(float)) + anchor(frame), 0., 35.)


def errors(frame, predictions):
    """Mean absolute error in g/L on the same rows for every method."""
    out = {}
    for name, values in predictions.items():
        miss = np.abs(values - frame.y.to_numpy(float))
        out[name] = dict(all=round(float(miss.mean()), 3),
                         by_h={str(h): round(float(miss[frame.h.to_numpy() == h].mean()), 3)
                               for h in SHOWN_HORIZONS if (frame.h.to_numpy() == h).any()})
    return out


def trial_series(frame, trial_pred, serving_pred) -> dict:
    """Compact validation time series per station & horizon so the UI can overlay the trial curve."""
    out: dict[str, dict[str, list[dict]]] = {}
    work = frame[['station_id', 'h', 'target_date', 'y']].copy()
    work['trial'] = np.asarray(trial_pred, float)
    work['serving'] = np.asarray(serving_pred, float)
    work = work[work['h'].isin(SHOWN_HORIZONS)].sort_values(['station_id', 'h', 'target_date'])
    for (sid, h_val), grp in work.groupby(['station_id', 'h'], sort=False):
        out.setdefault(str(sid), {})[str(int(h_val))] = [
            {
                'date': pd.Timestamp(r.target_date).strftime('%Y-%m-%d'),
                'observed': round(float(r.y), 3),
                'trial': round(float(r.trial), 3),
                'serving': round(float(r.serving), 3),
            }
            for r in grp.itertuples(index=False)
        ]
    return out


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('serving', type=Path)
    parser.add_argument('out', type=Path)
    parser.add_argument('--limit', type=int, default=600)
    args = parser.parse_args()
    watchdog = threading.Timer(args.limit, os._exit, args=(3,))
    watchdog.daemon = True
    watchdog.start()
    params = json.loads((args.out / 'params.json').read_text(encoding='utf-8'))
    manifest = json.loads((args.serving / 'manifest.json').read_text(encoding='utf-8'))
    settings = manifest['settings']
    for name in ('features_h07.csv.gz', 'evaluation_h07_RF.joblib'):
        if hashlib.sha256((args.serving / name).read_bytes()).hexdigest() != manifest['files'][name]:
            raise SystemExit(f'{name}: checksum mismatch')
    frame = pd.read_csv(args.serving / 'features_h07.csv.gz', parse_dates=['origin', 'target_date'])
    current = joblib.load(args.serving / 'evaluation_h07_RF.joblib')   # serving settings, learned before the cut
    columns = current['columns']
    train, score = windows(frame, settings['train_end']['h07'], settings['validation_end']['h07'])
    score = score[(score.scenario == 'NATURAL') & score.persistence.notna()]
    model = fit(train, columns, params)
    trial_vals = predict(model, score, columns)
    now = np.clip(current['models'][0].predict(score[columns].to_numpy(float)) + anchor(score), 0., 35.)
    result = dict(serving_run_id=manifest.get('run_id'), serving_version=manifest.get('version'),
                  train_rows=len(train), scored_rows=len(score), stations=int(score.station_id.nunique()),
                  train_end=settings['train_end']['h07'], validation_end=settings['validation_end']['h07'],
                  errors=errors(score, dict(trial=trial_vals, serving=now,
                                            persistence=score.persistence.to_numpy(float))),
                  series=trial_series(score, trial_vals, now))
    pending = args.out / 'result.tmp'
    pending.write_text(json.dumps(result), encoding='utf-8')
    pending.replace(args.out / 'result.json')


if __name__ == '__main__':
    main()
