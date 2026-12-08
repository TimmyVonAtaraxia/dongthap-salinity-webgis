"""Dac trung ky thuat (pha trang, mua 14/30, tre Kratie, toc do muc nuoc, tre CMEMS); dung docs/research/global_engineered_features_protocol_2026-12-08.md.

Chi doc tep, chi ghi outputs/monthly_research/global_engineered_20261208/.
Usage: .venv-api/Scripts/python.exe scripts/research/global_engineered_experiment.py {selftest|run}
"""
import hashlib
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(HERE))
import global_forecast_experiment as gfe  # noqa: E402
import global_svm_openmeteo_experiment as svm  # noqa: E402

OUT = ROOT / 'outputs/monthly_research/global_engineered_20261208'
PROTOCOL = ROOT / 'docs/research/global_engineered_features_protocol_2026-12-08.md'
SELECTED = ROOT / 'outputs/monthly_research/global_svm_openmeteo_20261207/selected_summary.csv'
CMEMS = ROOT / 'data/external/copernicus_marine_cuatieu_20261129/daily.csv'
BLOCKS = {'E1': ['moon_sin', 'moon_cos'], 'E2': ['rain14', 'rain30'], 'E3': ['q_lag7', 'q_lag10', 'q_trend', 'wl_rate'], 'E4': ['cm_so1', 'cm_so3', 'cm_zos1']}
VARIANTS = {'A': [], 'E1': ['E1'], 'E2': ['E2'], 'E3': ['E3'], 'E4': ['E4'], 'EALL': ['E1', 'E2', 'E3', 'E4']}
NEW_MOON = pd.Timestamp('2000-01-06 18:14')
SYNODIC = 29.530588853


def daily_inputs():
    """Per-issue-date features; every value uses only days <= issue - 1."""
    full = pd.date_range('1995-10-01', '2026-12-31')
    q = gfe.daily_csv(['data/external/mrc_kratie_discharge_20261029/*Calculated daily discharge*.csv']).reindex(full)
    wl = gfe.daily_csv([f'{d}/019803_Water_Level_Manual_*.csv' for d in ('data/raw/hydrology/tien_manual_long_20261029', 'data/raw/hydrology/tien_manual_history_20261029',
                                                                          'data/external/tien_manual_2024_2026_20261029')]).reindex(full)
    om = pd.read_csv(ROOT / 'data/raw/meteorology/openmeteo/openmeteo_all_stations_daily.csv', encoding='utf-8-sig', parse_dates=['date'])
    rain = om[om.station == 'MyTho'].set_index('date').precipitation_sum.reindex(full)
    cm = pd.read_csv(CMEMS, parse_dates=['date_local'])
    cm = cm[cm.point_id == 'CUA_TIEU'].pivot(index='date_local', columns='variable', values='value').reindex(full)
    q1, q7 = q.shift(1), q.shift(1).rolling(7, min_periods=5).mean()
    out = pd.DataFrame({
        'rain14': rain.shift(1).rolling(14, min_periods=14).sum(), 'rain30': rain.shift(1).rolling(30, min_periods=30).sum(),
        'q_lag7': q.shift(7), 'q_lag10': q.shift(10), 'q_trend': q1 - q7, 'wl_rate': (wl.shift(1) - wl.shift(4)) / 3,
        'cm_so1': cm['so'].shift(1), 'cm_so3': cm['so'].shift(1).rolling(3, min_periods=3).mean(), 'cm_zos1': cm['zos'].shift(1)}, index=full)
    return out


def moon(dates):
    phase = (((pd.to_datetime(dates) - NEW_MOON) / pd.Timedelta(days=1)) / SYNODIC) % 1.0
    return np.sin(2 * np.pi * phase), np.cos(2 * np.pi * phase)


def add_features(f, daily):
    f = f.join(daily, on='issue')
    f['moon_sin'], f['moon_cos'] = moon(f.target_date)
    return f


def run():
    registered = (OUT / 'protocol.sha256').read_text().split()[0]
    assert hashlib.sha256(PROTOCOL.read_bytes()).hexdigest() == registered, 'protocol changed after registration'
    chosen = pd.read_csv(SELECTED)
    daily = daily_inputs()
    rows, cells_out = [], []
    for kind in svm.TYPES:
        f = add_features(svm.load(kind), daily)
        train, test = svm.split(f)
        allx = [c for b in BLOCKS.values() for c in b]
        med = train[allx].median()
        train, test = train.copy(), test.copy()
        train[allx], test[allx] = train[allx].fillna(med), test[allx].fillna(med)
        print(kind, 'train', len(train), 'test', len(test), 'nan_frac_test', test[allx].isna().mean().max(), flush=True)
        for r in chosen[chosen.target_type == kind].itertuples():
            combo = tuple(x for x in r.combo.split('+') if x != '(chỉ D)')
            history, model = bool(r.history), r.model
            c = float(r.svm_C) if model == 'SVM' and not pd.isna(r.svm_C) else 1.0
            base_cols = svm.columns(combo, history)
            for name, blocks in VARIANTS.items():
                cols = base_cols + [x for b in blocks for x in BLOCKS[b]]
                pred = svm.fit_predict(model, train, test, cols, history, trees=500, c=c)
                base = test.y0.to_numpy() if history else svm.climatology(train, test)
                cells = svm.cell_metrics(test, pred, base)
                for i, v in enumerate((kind, history, model, r.combo, name)):
                    cells.insert(i, ('target_type', 'history', 'model', 'combo', 'variant')[i], v)
                cells_out.append(cells)
                rows.append(dict(target_type=kind, history=history, model=model, combo=r.combo, variant=name, n_features=len(cols),
                                 **svm.pooled(cells), cells_pass=int((cells.verdict == 'PASS').sum()), cells_tested=int((cells.n >= svm.MIN_PAIRS).sum())))
            print(kind, history, model, r.combo, 'done', flush=True)
    summary = pd.DataFrame(rows)
    summary.to_csv(OUT / 'summary_variants.csv', index=False)
    pd.concat(cells_out).to_csv(OUT / 'cells_by_station.csv', index=False)
    verdict(summary).to_csv(OUT / 'verdict.csv', index=False)
    (OUT / 'run_manifest.json').write_text(json.dumps(dict(protocol_sha256=registered, script_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                                                           finished=str(pd.Timestamp.now())), indent=2), encoding='utf-8')
    print('saved')


def verdict(summary):
    """Protocol section 4, per (model, history) config and variant: both labels must satisfy the rule."""
    out = []
    for (model, history), g in summary.groupby(['model', 'history']):
        for name in VARIANTS:
            if name == 'A':
                continue
            ok, detail = [], {}
            for kind, k in g.groupby('target_type'):
                a, b = k[k.variant == 'A'].iloc[0], k[k.variant == name].iloc[0]
                better_h = sum(b[f'mae_h{h}'] < a[f'mae_h{h}'] for h in svm.HORIZONS)
                miss_a, miss_b = sum(a[f'misses_h{h}'] for h in svm.HORIZONS), sum(b[f'misses_h{h}'] for h in svm.HORIZONS)
                ok.append(better_h >= 2 and b.cells_pass >= a.cells_pass and miss_b <= miss_a * 1.05)
                detail[f'{kind}_h_better'] = int(better_h)
                detail[f'{kind}_pass_A_to_V'] = f'{a.cells_pass}->{b.cells_pass}'
                detail[f'{kind}_misses_A_to_V'] = f'{int(miss_a)}->{int(miss_b)}'
            out.append(dict(model=model, history=history, variant=name, improved=all(ok), **detail))
    return pd.DataFrame(out)


def selftest():
    daily = daily_inputs()
    d = pd.Timestamp('2026-01-10')
    probe = daily.copy()
    full = pd.date_range('1995-10-01', '2026-12-31')
    # shifting the raw series from day d on must not change any feature of issue day d: re-derive rain14 with a poisoned day d
    om = pd.read_csv(ROOT / 'data/raw/meteorology/openmeteo/openmeteo_all_stations_daily.csv', encoding='utf-8-sig', parse_dates=['date'])
    rain = om[om.station == 'MyTho'].set_index('date').precipitation_sum.reindex(full)
    poisoned = rain.copy()
    poisoned[poisoned.index >= d] += 99
    alt = poisoned.shift(1).rolling(14, min_periods=14).sum()
    assert np.isclose(alt[d], probe.rain14[d], equal_nan=True), 'rain14 of issue d uses day >= d'
    s0, c0 = moon(pd.Series([pd.Timestamp('2000-01-06 18:14')]))
    assert abs(float(s0.iloc[0])) < 1e-9 and abs(float(c0.iloc[0]) - 1) < 1e-9
    f = add_features(svm.load('peak2'), daily)
    print('selftest ok; nan fractions:', f[[c for b in BLOCKS.values() for c in b]].isna().mean().round(3).to_dict())


if __name__ == '__main__':
    OUT.mkdir(parents=True, exist_ok=True)
    {'selftest': selftest, 'run': run}[sys.argv[1]]()
