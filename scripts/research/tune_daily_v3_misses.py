"""Can tuning the V3 temporal Random Forest cut missed >= 4 g/L events, and what does it cost in false alarms?

Reads the serving V3 run's own features (checksum checked), never writes into it and never changes the registry.
Learns before the training cut, picks ONE configuration on the validation window with a rule fixed before any score
is read, then scores that configuration, the V3 baseline and keep-last-reading on the final test window once.
The test window was already looked at when V3 was compared with V2, so it is a holdout, not a blind test.

    python scripts/research/tune_daily_v3_misses.py --kind h07
Covers only stations with a recent own reading (age <= 7 d). The cold-start Laplacian branch is not tuned here.
"""
from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import sys
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestRegressor

ROOT = Path(__file__).resolve().parents[2]
DELIVERY = ROOT / 'outputs/integration_delivery_20261204'
OUT = ROOT / 'outputs/daily_v3_tuning_20261218'
MARK = 4.0                      # g/L: the alert mark
MAX_SALINITY = 30.0
TREES = 300
GRID = dict(max_depth=(6, 10, 14), min_leaf=(2, 5, 20), max_features=(1 / 3, 0.6))
HEAVY = (3.0, 10.0)             # weight multiplier on training rows whose label is >= 2 g/L
QUANTILES = (None, 0.6, 0.75, 0.9)   # share of trees that must lie below the answer; None = mean of trees
THRESHOLDS = (4.0, 3.5, 3.0, 2.5)    # alert when the score reaches this
PRECISION = dict(          # objective 'precision': lower false alarms AND MAE, misses may rise at most 10 %
    quantiles=(None, 0.25, 0.4), shrinks=(1.0, 0.75, 0.5), thresholds=(4.0,), max_missed_ratio=1.10,
    objective='validation: MAE < V3 and false alarms < V3 and missed <= 1.10 x V3; pick lowest MAE/V3 + false/V3',
)
RULES = dict(
    max_mae_ratio=1.05,         # candidate MAE <= 1.05 x baseline MAE on validation
    max_false_ratio=1.25,       # candidate false alarms <= 1.25 x baseline false alarms on validation
    objective='fewest missed >= 4 g/L on validation; ties: lowest MAE',
)


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def load(kind):
    pointer = json.loads((DELIVERY / 'latest_trained_daily.json').read_text(encoding='utf-8'))
    run = DELIVERY / 'trained_daily' / pointer['run_id']
    if sha(run / 'manifest.json') != pointer['sha256']:
        sys.exit('manifest checksum mismatch')
    manifest = json.loads((run / 'manifest.json').read_text(encoding='utf-8'))
    name = f'features_{kind}.csv.gz'
    if sha(run / name) != manifest['files'][name]:
        sys.exit(f'{name}: checksum mismatch')
    frame = pd.read_csv(run / name, parse_dates=['origin', 'target_date'])
    columns = joblib.load(run / f'evaluation_{kind}_RF.joblib')['columns']
    settings = manifest['settings']
    return run, manifest, frame, columns, pd.Timestamp(settings['train_end'][kind]), pd.Timestamp(settings['validation_end'][kind])


def windows(frame, train_end, validation_end):
    """The V3 cut: Son Doc teaches only up to 2009 and is never scored; only rows with a recent own reading."""
    own = frame[frame.own_missing == 0]
    old = own.station_id == 'SONDOC'
    train = own[(own.target_date < train_end) & (~old | (own.target_date <= '2009-12-31'))]
    validation = own[~old & (own.origin >= train_end) & (own.target_date < validation_end)]
    test = own[~old & (own.origin >= validation_end)]
    return train, validation, test


def fit(train, columns, depth, leaf, features, heavy=1.0, trees=TREES):
    sizes = train.groupby(['station_id', 'h']).y.transform('size').to_numpy(float)
    weights = 1.0 / sizes
    weights /= weights.mean()
    weights = weights * np.where(train.y.to_numpy(float) >= 2.0, heavy, 1.0)
    model = RandomForestRegressor(n_estimators=trees, max_depth=depth, min_samples_leaf=leaf, max_features=features,
                                  random_state=42, n_jobs=-1)
    model.fit(train[columns].to_numpy(float), train.y.to_numpy(float) - train.latest.to_numpy(float), sample_weight=weights)
    return model


def trees_matrix(model, frame, columns):
    x = frame[columns].to_numpy(float)
    return np.stack([tree.predict(x) for tree in model.estimators_])    # (trees, rows) residuals


def scores(residuals, frame, quantile, keep_last, shrink=1.0):
    residual = (residuals.mean(axis=0) if quantile is None else np.quantile(residuals, quantile, axis=0)) * shrink
    out = np.clip(residual + frame.latest.to_numpy(float), 0.0, MAX_SALINITY)
    return np.maximum(out, frame.latest.to_numpy(float)) if keep_last else out


def count(frame, score, threshold):
    y = frame.y.to_numpy(float)
    event = y >= MARK
    alert = score >= threshold
    return dict(rows=len(y), events=int(event.sum()), missed=int((event & ~alert).sum()), false_alarms=int((~event & alert).sum()),
                caught=int((event & alert).sum()), mae=round(float(np.abs(score - y).mean()), 4))


def table(split, frame, candidates):
    rows = []
    for name, spec, score in candidates:
        for threshold in THRESHOLDS:
            rows.append(dict(split=split, candidate=name, **spec, threshold=threshold, **count(frame, score, threshold)))
    return pd.DataFrame(rows)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--kind', default='h07', choices=('h07', 'peak2', 'morning'))
    parser.add_argument('--objective', default='misses', choices=('misses', 'precision'))
    args = parser.parse_args()
    global THRESHOLDS
    precision = args.objective == 'precision'
    quantiles, shrinks = (PRECISION['quantiles'], PRECISION['shrinks']) if precision else (QUANTILES, (1.0,))
    if precision:
        THRESHOLDS = PRECISION['thresholds']
    tag = args.kind + ('_precision' if precision else '')
    run, manifest, frame, columns, train_end, validation_end = load(args.kind)
    train, validation, test = windows(frame, train_end, validation_end)
    print(json.dumps(dict(kind=args.kind, run=run.name, train=len(train), validation=len(validation), test=len(test))), flush=True)

    fitted = []     # (name, spec, validation residuals, model)
    specs = [dict(max_depth=d, min_leaf=l, max_features=f, heavy=1.0) for d, l, f in itertools.product(*GRID.values())]
    specs += [dict(max_depth=10, min_leaf=5, max_features=1 / 3, heavy=h) for h in HEAVY]
    for number, spec in enumerate(specs):
        model = fit(train, columns, spec['max_depth'], spec['min_leaf'], spec['max_features'], spec['heavy'])
        fitted.append((f'rf{number:02d}', spec, trees_matrix(model, validation, columns), model))
        print(json.dumps(dict(fit=number + 1, of=len(specs), **spec)), flush=True)

    # keep-last-reading and the serving-equivalent baseline (500 trees, depth 10, leaf 5, 1/3 of the inputs)
    baseline_model = fit(train, columns, 10, 5, 1 / 3, 1.0, trees=500)
    baseline_val = trees_matrix(baseline_model, validation, columns)
    persistence_val = validation.latest.to_numpy(float)

    candidates = [('v3_baseline', dict(max_depth=10, min_leaf=5, max_features=round(1 / 3, 4), heavy=1.0, quantile=None, keep_last=False), scores(baseline_val, validation, None, False)),
                  ('keep_last_reading', dict(max_depth=0, min_leaf=0, max_features=0, heavy=0, quantile=None, keep_last=False), persistence_val)]
    for name, spec, residuals, _ in fitted:
        for quantile, keep_last, shrink in itertools.product(quantiles, (False, True), shrinks):
            candidates.append((name, dict(spec, max_features=round(spec['max_features'], 4), quantile=quantile, keep_last=keep_last, shrink=shrink),
                               scores(residuals, validation, quantile, keep_last, shrink)))
    val = table('validation', validation, candidates)
    val['shrink'] = val['shrink'].fillna(1.0)
    val['candidate'] = val.candidate + '|q' + val['quantile'].astype(str) + '|last' + val.keep_last.astype(str) + '|s' + val['shrink'].astype(str)

    base = val[(val.candidate.str.startswith('v3_baseline')) & (val.threshold == MARK)].iloc[0]
    if precision:
        ok = val[(val.mae < base.mae) & (val.false_alarms < base.false_alarms) & (val.missed <= PRECISION['max_missed_ratio'] * base.missed)
                 & ~val.candidate.str.startswith('keep_last')]
        best = ok.assign(rank=ok.mae / base.mae + ok.false_alarms / base.false_alarms).sort_values('rank').iloc[0] if len(ok) else base
    else:
        ok = val[(val.mae <= RULES['max_mae_ratio'] * base.mae) & (val.false_alarms <= RULES['max_false_ratio'] * base.false_alarms)
                 & ~val.candidate.str.startswith('keep_last')]
        best = ok.sort_values(['missed', 'mae']).iloc[0] if len(ok) else base
    print(json.dumps(dict(baseline_validation=base[['missed', 'false_alarms', 'mae']].to_dict(),
                          qualifying=int(len(ok)), selected=best[['candidate', 'threshold', 'missed', 'false_alarms', 'mae']].to_dict()),
                     default=float), flush=True)

    # one look at the final test window: the selected candidate, the V3 baseline and keep-last-reading
    name, quantile, keep_last = best.candidate.split('|')[0], best['quantile'], bool(best.keep_last)
    spec = next((s for n, s, _, _ in fitted if n == name), None)
    chosen = (fit(train, columns, spec['max_depth'], spec['min_leaf'], spec['max_features'], spec['heavy'])
              if spec else baseline_model)
    chosen_test = trees_matrix(chosen, test, columns)
    quantile_value = None if pd.isna(quantile) else float(quantile)
    final = [('selected', dict(max_depth=int(best.max_depth), min_leaf=int(best.min_leaf), max_features=best.max_features, heavy=best.heavy,
                               quantile=quantile_value, keep_last=keep_last, shrink=float(best['shrink'])), scores(chosen_test, test, quantile_value, keep_last, float(best['shrink']))),
             ('v3_baseline', dict(max_depth=10, min_leaf=5, max_features=round(1 / 3, 4), heavy=1.0, quantile=None, keep_last=False),
              scores(trees_matrix(baseline_model, test, columns), test, None, False)),
             ('keep_last_reading', dict(max_depth=0, min_leaf=0, max_features=0, heavy=0, quantile=None, keep_last=False), test.latest.to_numpy(float))]
    result = table('test', test, final)
    by_h = []
    for label, spec_, score in final:
        for h, part in test.groupby('h'):
            by_h.append(dict(candidate=label, h=int(h), **count(part, score[(test.h == h).to_numpy()], float(best.threshold) if label == 'selected' else MARK)))

    OUT.mkdir(parents=True, exist_ok=True)
    val.drop(columns=[]).to_csv(OUT / f'validation_{tag}.csv', index=False)
    result.to_csv(OUT / f'test_{tag}.csv', index=False)
    pd.DataFrame(by_h).to_csv(OUT / f'test_by_horizon_{tag}.csv', index=False)
    (OUT / f'protocol_{tag}.json').write_text(json.dumps(dict(
        kind=args.kind, serving_run=run.name, manifest_sha256=sha(run / 'manifest.json'), features_sha256=manifest['files'][f'features_{args.kind}.csv.gz'],
        train_end=str(train_end.date()), validation_end=str(validation_end.date()), trees_in_grid=TREES, grid={k: list(v) for k, v in GRID.items()},
        heavy_multipliers=list(HEAVY), quantiles=[q for q in QUANTILES], thresholds=list(THRESHOLDS), rules=PRECISION if precision else RULES,
        selected=best[['candidate', 'threshold']].to_dict(),
        note='Test window was seen when V3 was compared with V2; it is a holdout, not a blind test. Only rows with a recent own reading.'),
        indent=1, default=str) + '\n', encoding='utf-8')
    print(result.to_string(), flush=True)


if __name__ == '__main__':
    main()
