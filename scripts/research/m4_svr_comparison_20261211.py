"""SVR on the registered M4 configuration (copy of m3_svr_comparison_20261211.py with M3 -> M4) of the multi-station study (04/12/2026), for the report of 11/12/2026.

Fixed before running, no tuning on test:
- rows, features, split, sample weights, target (y - y0 when history exists) and clipping are those of
  global_coverage_experiment.py, variant 'all', configuration M4;
- SVR: RBF kernel, gamma='scale', epsilon=0.1, C=1.0 (default setting of the 07/12 SVM study), StandardScaler fitted on train;
- scoring: common set (M4-eligible test rows), MAE/RMSE per station then equal mean over stations, misses >= 4 g/L summed,
  exactly as coverage_common_pooled.csv. RF M4, RF M3 and persistence are read from the existing checkpoints, not refitted.
Reads only; writes only outputs/monthly_research/m3_svr_comparison_20261211/.
Usage: python m3_svr_comparison_20261211.py
"""
import hashlib
import os
import json
import sys
import warnings
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
os.environ['WEBGIS_STAGING_SUPPLEMENT_DIR'] = ''   # data as of 04/12: no 10/12 supplement
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import global_coverage_experiment as cov  # noqa: E402
import global_forecast_analysis as ana  # noqa: E402
import global_forecast_audit as audit  # noqa: E402
import global_forecast_experiment as base  # noqa: E402

OUT = ROOT / 'outputs/monthly_research/m4_svr_comparison_20261211'
SRC = base.OUT / 'coverage_checkpoints'


def svr_predict(train, test, columns):
    from sklearn.preprocessing import StandardScaler
    from sklearn.svm import SVR
    target = (train.y - train.y0).to_numpy()
    w = base.weights(train)
    scaler = StandardScaler().fit(train[columns].to_numpy(float))
    est = SVR(kernel='rbf', gamma='scale', epsilon=0.1, C=1.0)
    with warnings.catch_warnings():
        warnings.simplefilter('ignore')
        est.fit(scaler.transform(train[columns].to_numpy(float)), target, sample_weight=w)
    out = est.predict(scaler.transform(test[columns].to_numpy(float))) + test.y0.to_numpy()
    return np.clip(out, 0, None)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    table = audit.targets()
    audit.targets = lambda: table
    parts = []
    for kind in base.TYPES:
        f = cov.build(kind)
        variants, test = cov.splits(f, kind)
        tr = variants['all'][variants['all'].ok_M4]
        served = test[test.ok_M4].copy()
        served['pred'] = svr_predict(tr, served, cov.CONFIGS['M4'])
        part = served[cov.KEEP + ['pred']].assign(target_type=kind, config='M4', model='SVR', variant='all')
        rf = ana.read(SRC / kind / 'all__M4__RF.csv.gz')
        key = ['station_id', 'issue', 'h']
        check = rf[key + ['y', 'y0']].merge(part[key + ['y', 'y0']].assign(issue=pd.to_datetime(part.issue)), on=key, how='outer', indicator=True)
        assert (check._merge == 'both').all(), (kind, check._merge.value_counts().to_dict())
        assert np.allclose(check.y_x, check.y_y) and np.allclose(check.y0_x, check.y0_y), 'labels differ from the 04/12 run'
        part.to_csv(OUT / f'svr_m4_{kind}.csv.gz', index=False, compression='gzip')
        parts.append(part)
        for name in ('all__M4__RF', 'all__M3__RF', 'all__G0__persistence', 'all__M4__MLP'):
            parts.append(ana.read(SRC / kind / f'{name}.csv.gz'))
        print(kind, 'train', len(tr), 'test', len(served), 'rows identical to RF checkpoint', flush=True)
    p = pd.concat(parts, ignore_index=True)
    p['issue'] = pd.to_datetime(p.issue)
    p['target_date'] = pd.to_datetime(p.target_date)
    p['model'] = np.where(p.model.isin(['RF', 'MLP', 'SVR']), p.model + '_' + p.config, p.model)   # RF M3 and RF M4 kept apart
    common = p[p.m4.astype(bool)]
    by = ['target_type', 'model']
    station = ana.per_station(common, by)
    pooled = ana.pooled(station, by)
    station.to_csv(OUT / 'common_station.csv', index=False)
    pooled.to_csv(OUT / 'common_pooled.csv', index=False)
    crit = ana.verdicts(common[common.model.isin(['RF_M4', 'SVR_M4', 'RF_M3'])], by)
    crit.to_csv(OUT / 'criterion_vs_persistence.csv', index=False)
    (OUT / 'manifest.json').write_text(json.dumps(dict(
        script_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        svr=dict(kernel='rbf', gamma='scale', epsilon=0.1, C=1.0, scaler='StandardScaler(train)', target='y - y0', sample_weight='1/n per station x h'),
        source_checkpoints=str(SRC.relative_to(ROOT)), finished=str(pd.Timestamp.now())), indent=2), encoding='utf-8')
    print(pooled.to_string())


if __name__ == '__main__':
    main()
