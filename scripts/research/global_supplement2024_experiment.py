"""Them mua kho 2024 (nhan max_to_morning) vao huan luyen; dung dung docs/research/global_supplement2024_protocol_2026-12-07.md.

Chi doc tep, chi ghi outputs/monthly_research/global_supplement2024_20261207/.
Usage: .venv-api/Scripts/python.exe scripts/research/global_supplement2024_experiment.py {selftest|run}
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

OUT = ROOT / 'outputs/monthly_research/global_supplement2024_20261207'
PROTOCOL = ROOT / 'docs/research/global_supplement2024_protocol_2026-12-07.md'
SELECTED = ROOT / 'outputs/monthly_research/global_svm_openmeteo_20261207/selected_summary.csv'
gfe.OUT = OUT                                   # drivers() ghi bo nho dem ERA5 vao day, khong ghi vao thu muc nghien cuu cu
SUPP_END = pd.Timestamp('2025-01-01')


def supplement():
    """Cac dong 2024 tu nhan max_to_morning, khoi C thay bang Open-Meteo, cung cot voi features_*.csv.gz."""
    f = gfe.build('morning')
    f = f[(f.target_date < SUPP_END) & (f.station_id != 'SONDOC')].copy()
    om = svm.open_meteo_block()
    f = f.drop(columns=svm.ERA5_C).join(om, on='issue')
    f = f.dropna(subset=svm.ERA5_C).reset_index(drop=True)
    f['sea_diff'] = f['sea_diff'].astype(float)
    return f


def run():
    registered = (OUT / 'protocol.sha256').read_text().split()[0]
    assert hashlib.sha256(PROTOCOL.read_bytes()).hexdigest() == registered, 'protocol changed after registration'
    chosen = pd.read_csv(SELECTED)
    extra = supplement()
    extra.to_csv(OUT / 'supplement_rows_2024.csv.gz', index=False)
    print('supplement rows', len(extra), 'stations', extra.station_id.nunique(), flush=True)
    rows, cells_out, preds_out = [], [], []
    for kind in svm.TYPES:
        f = svm.load(kind)
        trainA, test = svm.split(f)
        cols_keep = list(trainA.columns)
        trainB = pd.concat([extra[cols_keep], trainA], ignore_index=True)
        print(kind, 'trainA', len(trainA), 'trainB', len(trainB), 'test', len(test), flush=True)
        for r in chosen[chosen.target_type == kind].itertuples():
            combo = tuple(x for x in r.combo.split('+') if x != '(chỉ D)')
            history, model = bool(r.history), r.model
            cols = svm.columns(combo, history)
            c = float(r.svm_C) if model == 'SVM' and not pd.isna(r.svm_C) else 1.0
            for name, train in (('A', trainA), ('B', trainB)):
                pred = svm.fit_predict(model, train, test, cols, history, trees=500, c=c)
                base = test.y0.to_numpy() if history else svm.climatology(train, test)
                cells = svm.cell_metrics(test, pred, base)
                cells.insert(0, 'target_type', kind)
                cells.insert(1, 'history', history)
                cells.insert(2, 'model', model)
                cells.insert(3, 'combo', r.combo)
                cells.insert(4, 'variant', name)
                cells_out.append(cells)
                part = test[['station_id', 'issue', 'target_date', 'h', 'y', 'y0']].copy()
                part['pred'], part['baseline_pred'] = pred, base
                part['target_type'], part['history'], part['model'], part['combo'], part['variant'] = kind, history, model, r.combo, name
                preds_out.append(part)
                rows.append(dict(target_type=kind, history=history, model=model, combo=r.combo, variant=name, train_rows=len(train),
                                 **{k: v for k, v in svm.pooled(cells).items()}, cells_pass=int((cells.verdict == 'PASS').sum()),
                                 cells_tested=int((cells.n >= svm.MIN_PAIRS).sum())))
            print(kind, history, model, r.combo, 'done', flush=True)
    summary = pd.DataFrame(rows)
    summary.to_csv(OUT / 'summary_A_vs_B.csv', index=False)
    pd.concat(cells_out).to_csv(OUT / 'cells_by_station.csv', index=False)
    pd.concat(preds_out).to_csv(OUT / 'predictions.csv.gz', index=False)
    (OUT / 'run_manifest.json').write_text(json.dumps(dict(protocol_sha256=registered, script_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                                                           supplement_rows=len(extra), finished=str(pd.Timestamp.now())), indent=2), encoding='utf-8')
    print('saved')


def selftest():
    extra = supplement()
    assert extra.target_date.max() < SUPP_END and extra.target_date.min() >= pd.Timestamp('2024-01-01')
    f = svm.load('peak2')
    assert set(extra.columns) >= set(f.columns), set(f.columns) - set(extra.columns)
    assert extra[svm.ERA5_C].notna().all().all()
    _, test = svm.split(f)
    assert test.target_date.min() >= svm.TEST_FROM
    print('selftest ok:', len(extra), 'rows,', extra.station_id.nunique(), 'stations,', extra.target_date.min().date(), '->', extra.target_date.max().date())


if __name__ == '__main__':
    OUT.mkdir(parents=True, exist_ok=True)
    {'selftest': selftest, 'run': run}[sys.argv[1]]()
