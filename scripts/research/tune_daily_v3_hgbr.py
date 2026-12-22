"""Try HistGradientBoosting (pinball loss, surge weights, native NaN) and an alert classifier against the V3 Random Forest.

Same serving V3 features (checksum checked). Never writes into the serving run or registry.
Forward-chaining folds, each trained only on rows whose target date precedes the fold start:
  h07/peak2 : fold A 2025-07-01..2026-01-01, fold B 2026-01-01..2026-07-01 (dry season), final 2026-07-01..end
  morning   : fold A 2023-11-01..2024-07-01, fold B 2024-11-01..2025-07-01 (two dry seasons), final 2025-10-01..end
Selection rule fixed before any score is read: in EVERY fold missed >= 4 g/L must not exceed keep-last-reading,
then lowest mean of (MAE / V3 MAE) and (false alarms / V3 false alarms). The final window is scored once.
No station-ID feature: V3 leaves it out so unmeasured stations can still be forecast.
Only rows with a recent own reading are covered; the cold-start Laplacian branch is not part of this.

    python scripts/research/tune_daily_v3_hgbr.py --kind peak2
"""
from __future__ import annotations

import argparse
import itertools
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier, HistGradientBoostingRegressor

sys.path.insert(0, str(Path(__file__).resolve().parent))
import tune_daily_v3_misses as base  # noqa: E402

OUT = base.OUT
MARK = base.MARK
FAR = pd.Timestamp('2100-01-01')
FOLDS = dict(
    h07=[('2025-07-01', '2026-01-01'), ('2026-01-01', '2026-07-01')], peak2=[('2025-07-01', '2026-01-01'), ('2026-01-01', '2026-07-01')],
    morning=[('2023-11-01', '2024-07-01'), ('2024-11-01', '2025-07-01')])
FINAL_CUT = dict(h07='2026-07-01', peak2='2026-07-01', morning='2025-10-01')
QUANTILES = (0.5, 0.55, 0.6, 0.65)
SURGE = (1.0, 2.5)
JUMP = (1.0, 1.5)
LEAF = (10, 20)
NAN = (False, True)
TAUS = (0.25, 0.3, 0.35, 0.4, 0.5)
V3_THRESHOLDS = (4.0, 3.5, 3.0, 2.5)
NAN_RULES = {  # filled value -> flag that says it was filled
    'd1': 'missing1', 'd3': 'missing3', 'd7': 'missing7', 'sea_km': 'graph_missing', 'd_soai_rap': 'graph_missing',
    'd_cua_tieu': 'graph_missing', 'd_cua_dai': 'graph_missing', 'lap_mm': 'lap_missing', 'lap_diff': 'lap_missing',
    'g_sea1': 'g_sea1_missing', 'g_land1': 'g_land1_missing', 'tide_max': 'tide_missing', 'tide_range': 'tide_missing',
    'tide_delta': 'tide_missing', 'meteo_wind_max': 'meteo_missing', 'meteo_onshore_mean': 'meteo_missing',
    'meteo_onshore_3d': 'meteo_missing', 'meteo_msl': 'meteo_missing', 'meteo_rain_7d': 'meteo_missing',
    'meteo_temp_mean': 'meteo_missing', 'meteo_et0_7d': 'meteo_missing'}


def split(frame, cut, end):
    own = frame[frame.own_missing == 0]
    old = own.station_id == 'SONDOC'
    cut, end = pd.Timestamp(cut), pd.Timestamp(end)
    train = own[(own.target_date < cut) & (~old | (own.target_date <= '2009-12-31'))]
    score = own[~old & (own.origin >= cut) & (own.target_date < end)]
    return train, score


def matrix(frame, columns, nan):
    x = frame[columns].astype(float).copy()
    if nan:
        for column, flag in NAN_RULES.items():
            if column in x.columns and flag in frame.columns:
                x.loc[frame[flag].to_numpy() == 1, column] = np.nan
    return x.to_numpy(float)


def weights(train, surge, jump):
    size = train.groupby(['station_id', 'h']).y.transform('size').to_numpy(float)
    w = 1.0 / size
    w /= w.mean()
    return w * np.where(train.y.to_numpy(float) >= MARK, surge, 1.0) * np.where((train.y - train.latest).to_numpy(float) >= 1.5, jump, 1.0)


def fit_reg(train, columns, q, surge, jump, leaf, nan):
    model = HistGradientBoostingRegressor(loss='quantile', quantile=q, max_iter=300, learning_rate=0.05, max_leaf_nodes=31,
                                          min_samples_leaf=leaf, l2_regularization=1.0, early_stopping=False, random_state=42)
    model.fit(matrix(train, columns, nan), (train.y - train.latest).to_numpy(float), sample_weight=weights(train, surge, jump))
    return model


def fit_clf(train, columns, surge, nan):
    model = HistGradientBoostingClassifier(max_iter=300, learning_rate=0.05, max_leaf_nodes=31, min_samples_leaf=15,
                                           l2_regularization=1.0, early_stopping=False, random_state=42)
    model.fit(matrix(train, columns, nan), (train.y >= MARK).to_numpy(int), sample_weight=weights(train, surge, 1.0))
    return model


def predict_reg(model, frame, columns, nan):
    return np.clip(model.predict(matrix(frame, columns, nan)) + frame.latest.to_numpy(float), 0.0, base.MAX_SALINITY)


def v3_scores(train, frame, columns):
    model = base.fit(train, columns, 10, 5, 1 / 3, 1.0, trees=500)
    return base.scores(base.trees_matrix(model, frame, columns), frame, None, False)


def clf_counts(frame, prob, tau):
    event = frame.y.to_numpy(float) >= MARK
    alert = prob >= tau
    return dict(rows=len(event), events=int(event.sum()), missed=int((event & ~alert).sum()), false_alarms=int((~event & alert).sum()))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--kind', default='peak2', choices=('h07', 'peak2', 'morning'))
    parser.add_argument('--reuse-folds', action='store_true', help='score the final window from an existing hgbr_folds_<kind>.csv')
    args = parser.parse_args()
    kind = args.kind
    run, manifest, frame, columns, _, _ = base.load(kind)
    folds = [(a, b) for a, b in FOLDS[kind]]
    parts = []
    for number, (a, b) in enumerate(folds):
        train, score = split(frame, a, b)
        parts.append((f'fold{"AB"[number]}', train, score))
        print(json.dumps(dict(fold=parts[-1][0], start=a, end=b, train=len(train), rows=len(score), events=int((score.y >= MARK).sum()), stations=int(score.station_id.nunique()))), flush=True)

    rows = []
    reference = {}
    for name, train, score in parts:
        v3 = v3_scores(train, score, columns)
        reference[name] = dict(v3=base.count(score, v3, MARK), keep_last=base.count(score, score.latest.to_numpy(float), MARK),
                               v3_curve={t: base.count(score, v3, t) for t in V3_THRESHOLDS})
        print(json.dumps(dict(fold=name, v3=reference[name]['v3'], keep_last=reference[name]['keep_last'])), flush=True)

    specs = [] if args.reuse_folds else list(itertools.product(QUANTILES, SURGE, JUMP, LEAF, NAN))
    for index, (q, surge, jump, leaf, nan) in enumerate(specs):
        for name, train, score in parts:
            model = fit_reg(train, columns, q, surge, jump, leaf, nan)
            rows.append(dict(kind='regression', fold=name, quantile=q, surge=surge, jump=jump, leaf=leaf, nan=nan,
                             **base.count(score, predict_reg(model, score, columns, nan), MARK)))
        if index % 8 == 0:
            print(json.dumps(dict(regression=index + 1, of=len(specs))), flush=True)
    for surge, nan in ([] if args.reuse_folds else itertools.product(SURGE, NAN)):
        for name, train, score in parts:
            prob = fit_clf(train, columns, surge, nan).predict_proba(matrix(score, columns, nan))[:, 1]
            for tau in TAUS:
                rows.append(dict(kind='classifier', fold=name, tau=tau, surge=surge, nan=nan, **clf_counts(score, prob, tau)))
    OUT.mkdir(parents=True, exist_ok=True)
    if args.reuse_folds:
        table = pd.read_csv(OUT / f'hgbr_folds_{kind}.csv')
    else:
        table = pd.DataFrame(rows)
        table.to_csv(OUT / f'hgbr_folds_{kind}.csv', index=False)
    table['nan'] = table['nan'].astype(str).str.lower() == 'true'

    def pick(kind_name, keys, rank):
        sub = table[table.kind == kind_name]
        good = []
        for key, group in sub.groupby(keys, dropna=False):
            by = group.set_index('fold')
            if all(by.loc[f, 'missed'] <= reference[f]['keep_last']['missed'] for f in by.index):
                good.append((key, by))
        scored = sorted(((rank(by), key) for key, by in good), key=lambda item: item[0])
        return len(good), (scored[0] if scored else None)

    def reg_rank(by):
        return float(np.mean([by.loc[f, 'mae'] / reference[f]['v3']['mae'] + by.loc[f, 'false_alarms'] / max(reference[f]['v3']['false_alarms'], 1) for f in by.index]))

    def clf_rank(by):
        return float(np.mean([by.loc[f, 'false_alarms'] / max(reference[f]['v3']['false_alarms'], 1) for f in by.index]))

    keys_reg = ['quantile', 'surge', 'jump', 'leaf', 'nan']
    n_reg, best_reg = pick('regression', keys_reg, reg_rank)
    n_clf, best_clf = pick('classifier', ['tau', 'surge', 'nan'], clf_rank)
    print(json.dumps(dict(qualifying_regression=n_reg, selected_regression=best_reg, qualifying_classifier=n_clf, selected_classifier=best_clf), default=str), flush=True)

    cut = FINAL_CUT[kind]
    train, test = split(frame, cut, FAR)
    final_v3 = v3_scores(train, test, columns)
    result = [dict(candidate='v3_baseline_rf500', threshold=MARK, **base.count(test, final_v3, MARK)),
              dict(candidate='keep_last_reading', threshold=MARK, **base.count(test, test.latest.to_numpy(float), MARK))]
    result += [dict(candidate='v3_baseline_rf500', threshold=t, **base.count(test, final_v3, t)) for t in V3_THRESHOLDS if t != MARK]
    for label, best in (('hgbr_selected', best_reg), ('hgbr_fewest_missed_fallback', None)):
        if label == 'hgbr_selected' and best:
            q, surge, jump, leaf, nan = best[1]
            leaf = int(leaf)
            model = fit_reg(train, columns, q, surge, jump, leaf, bool(nan))
            result.append(dict(candidate=label, threshold=MARK, params=json.dumps(dict(quantile=float(q), surge=float(surge), jump=float(jump), leaf=leaf, nan=bool(nan))),
                               **base.count(test, predict_reg(model, test, columns, bool(nan)), MARK)))
    if best_clf:
        tau, surge, nan = best_clf[1]
        tau = float(tau)
        prob = fit_clf(train, columns, surge, bool(nan)).predict_proba(matrix(test, columns, bool(nan)))[:, 1]
        for t in TAUS:
            result.append(dict(candidate='classifier_selected' if abs(t - tau) < 1e-9 else 'classifier_other_tau', threshold=t, params=json.dumps(dict(surge=float(surge), nan=bool(nan))),
                               **clf_counts(test, prob, t)))
    final = pd.DataFrame(result)
    final.to_csv(OUT / f'hgbr_final_{kind}.csv', index=False)
    (OUT / f'hgbr_protocol_{kind}.json').write_text(json.dumps(dict(
        kind=kind, serving_run=run.name, manifest_sha256=base.sha(run / 'manifest.json'), folds=folds, final_cut=cut,
        grid=dict(quantile=QUANTILES, surge=SURGE, jump=JUMP, leaf=LEAF, nan=NAN, taus=TAUS), reference=reference,
        qualifying=dict(regression=n_reg, classifier=n_clf), selected=dict(regression=best_reg, classifier=best_clf),
        rule='every fold: missed <= keep-last-reading; then lowest mean(MAE/V3 MAE, false/V3 false)  [classifier: lowest false/V3 false]',
        note='Rows with a recent own reading only. Final window was inspected when V3 was compared with V2.'), indent=1, default=str) + '\n', encoding='utf-8')
    print(final.to_string(), flush=True)


if __name__ == '__main__':
    main()
