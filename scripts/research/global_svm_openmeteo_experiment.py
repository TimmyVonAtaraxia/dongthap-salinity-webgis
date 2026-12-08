"""Tổ hợp biến thắng baseline, Open-Meteo thay ERA5, SVM thay MLP; đúng như docs/research/global_svm_openmeteo_protocol_2026-12-07.md.

Chỉ đọc tệp, chỉ ghi outputs/monthly_research/global_svm_openmeteo_20261207/.
Usage: python global_svm_openmeteo_experiment.py {selftest|run}
"""
import hashlib
import itertools
import json
import sys
import warnings
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'outputs/monthly_research/global_svm_openmeteo_20261207'
PROTOCOL = ROOT / 'docs/research/global_svm_openmeteo_protocol_2026-12-07.md'
FEATURES = ROOT / 'outputs/monthly_research/global_multistation_20261204'
OPEN_METEO = ROOT / 'data/external/openmeteo_cuatieu_daily_20261129/daily.csv'
TYPES = ('h07', 'peak2')
HORIZONS = (1, 3, 7)
TRAIN_FROM, TEST_FROM = pd.Timestamp('2020-01-01'), pd.Timestamp('2025-10-01')
FOLDS = [(pd.Timestamp('2025-03-16'), pd.Timestamp('2025-03-31')), (pd.Timestamp('2025-04-01'), pd.Timestamp('2025-04-15')),
         (pd.Timestamp('2025-04-16'), pd.Timestamp('2025-05-31'))]
THRESHOLD, MIN_CV_CELL, MIN_PAIRS, TIE = 4.0, 5, 30, 0.005

H = ['y0', 'y1', 'y1_missing', 'y2', 'y2_missing', 'mean7', 'count7']
D = ['doy_sin', 'doy_cos', 'h']
BLOCKS = {'T': ['tide_range', 'tide_max'], 'QW': ['q1', 'q7', 'q30', 'wl1', 'wl7'], 'M': ['rain1', 'rain7'],
          'C': ['onshore1', 'along1', 'msl1', 'onshore3', 'along3', 'msl3'], 'X': ['chainage', 'sys_hamluong'],
          'N': ['sea_value', 'sea_age', 'sea_km', 'sea_missing', 'land_value', 'land_age', 'land_km', 'land_missing']}
ORDER = ['T', 'QW', 'M', 'C', 'X', 'N']
ERA5_C = BLOCKS['C']


# ------------------------------------------------------------------ Open-Meteo coastal block
def open_meteo_block():
    d = pd.read_csv(OPEN_METEO, parse_dates=['date_local']).set_index('date_local').sort_index()
    speed, direction = d.wind_speed_10m_max.astype(float), np.radians(d.wind_direction_10m_dominant.astype(float))
    u, v = -speed * np.sin(direction), -speed * np.cos(direction)                    # direction is where the wind blows FROM
    a, along = np.radians(117.0), np.radians(27.0)
    day = pd.DataFrame({'onshore': -(u * np.sin(a) + v * np.cos(a)), 'along': u * np.sin(along) + v * np.cos(along), 'msl': d.pressure_msl_mean.astype(float)})
    full = day.reindex(pd.date_range(day.index.min(), '2026-12-31'))
    prev = full.shift(1)
    three = full.shift(1).rolling(3, min_periods=3).mean()
    return pd.DataFrame({'onshore1': prev.onshore, 'along1': prev.along, 'msl1': prev.msl, 'onshore3': three.onshore, 'along3': three.along, 'msl3': three.msl})


def load(kind):
    f = pd.read_csv(FEATURES / f'features_{kind}.csv.gz', parse_dates=['issue', 'target_date'])
    f = f[f.station_id != 'SONDOC'].copy()
    om = open_meteo_block()
    f = f.drop(columns=ERA5_C).join(om, on='issue')
    before = len(f)
    f = f.dropna(subset=ERA5_C).reset_index(drop=True)
    f.attrs['dropped_open_meteo'] = before - len(f)
    f['sea_diff'] = f['sea_diff'].astype(float)
    return f


def split(f):
    return f[(f.target_date >= TRAIN_FROM) & (f.target_date < TEST_FROM)], f[f.target_date >= TEST_FROM]


# ------------------------------------------------------------------ models
def columns(combo, history):
    cols = D + (H if history else [])
    for block in combo:
        cols = cols + BLOCKS[block]
        if block == 'N' and history:
            cols = cols + ['sea_diff', 'land_diff']
    return cols


def weights(train):
    n = train.groupby(['station_id', 'h']).y.transform('size')
    w = 1.0 / n
    return (w / w.mean()).to_numpy()


def fit_predict(model, train, test, cols, history, trees=200, c=1.0):
    from sklearn.ensemble import RandomForestRegressor
    from sklearn.preprocessing import StandardScaler
    from sklearn.svm import SVR
    target = (train.y - train.y0).to_numpy() if history else train.y.to_numpy()
    w = weights(train)
    a, b = train[cols].to_numpy(float), test[cols].to_numpy(float)
    if model == 'RF':
        est = RandomForestRegressor(n_estimators=trees, max_depth=10, min_samples_leaf=5, max_features=1 / 3, random_state=42, n_jobs=-1)
        est.fit(a, target, sample_weight=w)
        out = est.predict(b)
    else:
        scaler = StandardScaler().fit(a)
        est = SVR(kernel='rbf', gamma='scale', epsilon=0.1, C=c)
        with warnings.catch_warnings():
            warnings.simplefilter('ignore')
            est.fit(scaler.transform(a), target, sample_weight=w)
        out = est.predict(scaler.transform(b))
    if history:
        out = out + test.y0.to_numpy()
    return np.clip(out, 0, None)


def climatology(train, test):
    by_station = train.groupby(['station_id', train.target_date.dt.month]).y.mean()
    pooled = train.groupby(train.target_date.dt.month).y.mean()
    return np.array([by_station[(r.station_id, r.target_date.month)] if (r.station_id, r.target_date.month) in by_station.index
                     else pooled.get(r.target_date.month, train.y.mean()) for r in test.itertuples()])


# ------------------------------------------------------------------ metrics
def station_mean_mae(frame, pred, min_n=MIN_CV_CELL):
    """Mean over h of the equal-weight mean over stations of MAE (cells with fewer than min_n pairs are skipped)."""
    part = frame[['station_id', 'h', 'y']].copy()
    part['e'] = np.abs(np.asarray(pred) - part.y.to_numpy())
    cell = part.groupby(['station_id', 'h']).e.agg(['mean', 'size']).reset_index()
    cell = cell[cell['size'] >= min_n]
    if cell.empty:
        return np.nan
    return float(cell.groupby('h')['mean'].mean().mean())


def cv_score(f_train, combo, history, model, c=1.0):
    preds, bases, rows = [], [], []
    cols = columns(combo, history)
    for start, end in FOLDS:
        tr = f_train[f_train.target_date < start]
        va = f_train[(f_train.target_date >= start) & (f_train.target_date <= end)]
        if len(tr) < 100 or va.empty:
            continue
        preds.append(fit_predict(model, tr, va, cols, history, c=c))
        bases.append(va.y0.to_numpy() if history else climatology(tr, va))
        rows.append(va)
    va = pd.concat(rows)
    return station_mean_mae(va, np.concatenate(preds)), station_mean_mae(va, np.concatenate(bases))


def cell_metrics(frame, pred, base, rng_seed=20261204, boot=2000):
    """Per (station, h): MAE/RMSE/bias, misses and false alarms at 4 g/L, and the protocol's bootstrap verdict against the baseline."""
    out = []
    frame = frame.assign(pred=np.asarray(pred), base=np.asarray(base))
    for (station, h), g in frame.groupby(['station_id', 'h']):
        g = g.sort_values('target_date')
        e, b = np.abs(g.pred - g.y).to_numpy(), np.abs(g.base - g.y).to_numpy()
        n = len(g)
        row = dict(station_id=station, h=h, n=n, mae=e.mean(), rmse=float(np.sqrt(np.mean((g.pred - g.y) ** 2))), bias=float((g.pred - g.y).mean()),
                   base_mae=b.mean(), misses=int(((g.y >= THRESHOLD) & (g.pred < THRESHOLD)).sum()), false_alarms=int(((g.y < THRESHOLD) & (g.pred >= THRESHOLD)).sum()),
                   base_misses=int(((g.y >= THRESHOLD) & (g.base < THRESHOLD)).sum()), base_false_alarms=int(((g.y < THRESHOLD) & (g.base >= THRESHOLD)).sum()))
        row['improvement_pct'] = (row['base_mae'] - row['mae']) / row['base_mae'] * 100 if row['base_mae'] > 0 else np.nan
        low = high = np.nan
        if n >= MIN_PAIRS:
            block = ((g.target_date - g.target_date.min()).dt.days // 7).to_numpy()
            ids = np.unique(block)
            diff = e - b
            sums = np.array([diff[block == k].sum() for k in ids])
            sizes = np.array([(block == k).sum() for k in ids])
            rng = np.random.default_rng(rng_seed)
            pick = rng.integers(0, len(ids), size=(boot, len(ids)))
            samples = sums[pick].sum(axis=1) / sizes[pick].sum(axis=1)
            low, high = np.percentile(samples, [2.5, 97.5])
        row.update(ci_low=low, ci_high=high)
        row['verdict'] = ('TOO_FEW' if n < MIN_PAIRS else 'PASS' if (row['improvement_pct'] >= 5 and high < 0 and row['misses'] <= row['base_misses'])
                          else 'WORSE' if row['improvement_pct'] < 0 else 'EXPERIMENTAL')
        out.append(row)
    return pd.DataFrame(out)


def pooled(cells):
    if cells.empty:
        return {}
    ok = cells[cells.n >= MIN_PAIRS]
    by_h = ok.groupby('h').agg(mae=('mae', 'mean'), base_mae=('base_mae', 'mean'), misses=('misses', 'sum'), base_misses=('base_misses', 'sum'))
    return {f'{k}_h{int(h)}': float(v) for h, r in by_h.iterrows() for k, v in r.items()}


# ------------------------------------------------------------------ run
def run():
    registered = (OUT / 'protocol.sha256').read_text().split()[0]
    assert hashlib.sha256(PROTOCOL.read_bytes()).hexdigest() == registered, 'protocol changed after registration'
    summary, selected_rows, all_test, preds_out = [], [], [], []
    for kind in TYPES:
        f = load(kind)
        train, test = split(f)
        print(kind, 'samples', len(f), 'train', len(train), 'test', len(test), 'dropped_open_meteo', f.attrs['dropped_open_meteo'], flush=True)
        combos = [c for r in range(len(ORDER) + 1) for c in itertools.combinations(ORDER, r)]
        cv_rows = []
        for history in (True, False):
            for model in ('RF', 'SVM'):
                for combo in combos:
                    score, base = cv_score(train, combo, history, model)
                    cv_rows.append(dict(target_type=kind, history=history, model=model, combo='+'.join(combo) or '(chỉ D)', n_blocks=len(combo), cv_mae=score, cv_baseline_mae=base))
            print(kind, 'cv done history', history, flush=True)
        cv = pd.DataFrame(cv_rows)
        cv['cv_gain_pct'] = (cv.cv_baseline_mae - cv.cv_mae) / cv.cv_baseline_mae * 100
        cv.to_csv(OUT / f'cv_scores_{kind}.csv', index=False)
        # selection rule: lowest CV score, ties within 0.005 g/L go to the fewer-block combination
        for (history, model), g in cv.groupby(['history', 'model']):
            best = g.cv_mae.min()
            pick = g[g.cv_mae <= best + TIE].sort_values(['n_blocks', 'cv_mae']).iloc[0]
            combo = tuple(x for x in pick.combo.split('+') if x != '(chỉ D)')
            c_best, c_score = 1.0, pick.cv_mae
            if model == 'SVM':
                for c in (0.3, 3.0):
                    score, _ = cv_score(train, combo, history, 'SVM', c=c)
                    if score < c_score - 1e-12:
                        c_best, c_score = c, score
            cols = columns(combo, history)
            pred = fit_predict(model, train, test, cols, history, trees=500, c=c_best)
            base = test.y0.to_numpy() if history else climatology(train, test)
            cells = cell_metrics(test, pred, base)
            cells.insert(0, 'target_type', kind)
            cells.insert(1, 'history', history)
            cells.insert(2, 'model', model)
            cells.insert(3, 'combo', pick.combo)
            cells['baseline'] = 'persistence' if history else 'climatology'
            selected_rows.append(cells)
            part = test[['station_id', 'issue', 'target_date', 'h', 'y', 'y0']].copy()
            part['pred'], part['baseline_pred'] = pred, base
            part['target_type'], part['history'], part['model'], part['combo'] = kind, history, model, pick.combo
            preds_out.append(part)
            summary.append(dict(target_type=kind, history=history, model=model, combo=pick.combo, svm_C=c_best if model == 'SVM' else None, cv_mae=c_score,
                                cv_baseline_mae=pick.cv_baseline_mae, cv_gain_pct=(pick.cv_baseline_mae - c_score) / pick.cv_baseline_mae * 100,
                                cv_beats_baseline_5pct=bool((pick.cv_baseline_mae - c_score) / pick.cv_baseline_mae * 100 >= 5),
                                **{f'test_{k}': v for k, v in pooled(cells).items()},
                                cells_pass=int((cells.verdict == 'PASS').sum()), cells_tested=int((cells.n >= MIN_PAIRS).sum())))
            print(kind, history, model, pick.combo, 'cv', round(c_score, 3), 'vs', round(pick.cv_baseline_mae, 3), flush=True)
        # every combination on test: comparison only, never used to choose
        for history in (True, False):
            for model in ('RF', 'SVM'):
                for combo in combos:
                    pred = fit_predict(model, train, test, columns(combo, history), history, trees=200)
                    base = test.y0.to_numpy() if history else climatology(train, test)
                    all_test.append(dict(target_type=kind, history=history, model=model, combo='+'.join(combo) or '(chỉ D)',
                                         test_mae=station_mean_mae(test, pred, MIN_PAIRS), test_baseline_mae=station_mean_mae(test, base, MIN_PAIRS)))
        print(kind, 'all combinations on test done', flush=True)
    pd.concat(selected_rows).to_csv(OUT / 'selected_test_by_station.csv', index=False)
    pd.DataFrame(summary).to_csv(OUT / 'selected_summary.csv', index=False)
    pd.DataFrame(all_test).assign(gain_pct=lambda t: (t.test_baseline_mae - t.test_mae) / t.test_baseline_mae * 100).to_csv(OUT / 'all_combinations_test.csv', index=False)
    pd.concat(preds_out).to_csv(OUT / 'predictions_selected.csv.gz', index=False)
    (OUT / 'run_manifest.json').write_text(json.dumps(dict(protocol_sha256=registered, script_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                                                           finished=str(pd.Timestamp.now())), indent=2), encoding='utf-8')
    print('saved')


def selftest():
    """Open-Meteo inputs of an issue day use nothing after day d-1; shifting later values must not change them."""
    om = open_meteo_block()
    raw = pd.read_csv(OPEN_METEO, parse_dates=['date_local']).set_index('date_local')
    changed = raw.copy()
    changed.loc[changed.index >= '2026-01-10', ['wind_speed_10m_max', 'pressure_msl_mean']] += 50
    # recompute from the altered frame through the same formulas
    speed, direction = changed.wind_speed_10m_max, np.radians(changed.wind_direction_10m_dominant)
    u, v = -speed * np.sin(direction), -speed * np.cos(direction)
    onshore = -(u * np.sin(np.radians(117)) + v * np.cos(np.radians(117)))
    alt = onshore.reindex(pd.date_range(raw.index.min(), '2026-12-31')).shift(1)
    same = om.onshore1[om.index <= '2026-01-10'].dropna()
    assert np.allclose(same.to_numpy(), alt[alt.index <= '2026-01-10'].reindex(same.index).to_numpy()), 'input at issue d depends on day >= d'
    f = load('h07')
    assert f[ERA5_C].notna().all().all()
    print('selftest ok: lag-1 inputs only;', len(f), 'rows,', f.attrs['dropped_open_meteo'], 'dropped for missing Open-Meteo')


if __name__ == '__main__':
    OUT.mkdir(parents=True, exist_ok=True)
    {'selftest': selftest, 'run': run}[sys.argv[1]]()
