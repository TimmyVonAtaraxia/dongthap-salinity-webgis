"""Reconstruct registered features and audit saved predictions without changing locked outputs.

Run with the project's existing Python. Outputs go to outputs/integration_delivery_20261204.
--export-models refits ONLY the original training splits and verifies against saved test predictions
before marking an artifact replay-verified. It never selects a model on those test results.
"""
import argparse
import hashlib
import json
import sys
import warnings
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import numpy as np
import pandas as pd
import global_forecast_experiment as base
import global_coverage_experiment as cover
import global_supplement_experiment as supplement
from backend.services import station_research

DEST = ROOT / 'outputs/integration_delivery_20261204'
LOCKED = ROOT / 'outputs/monthly_research/global_multistation_20261204'


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def clean(value):
    if isinstance(value, dict):
        return {str(k): clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [clean(v) for v in value]
    if isinstance(value, (np.integer, np.bool_)):
        return value.item()
    if isinstance(value, (float, np.floating)):
        return float(value) if np.isfinite(value) else None
    return value


def fit_artifact(kind, variant, config, family, train, test):
    import joblib
    import sklearn
    from sklearn.ensemble import RandomForestRegressor
    from sklearn.neural_network import MLPRegressor
    from sklearn.preprocessing import StandardScaler
    folder = DEST / 'artifacts'
    folder.mkdir(exist_ok=True)
    name = f'{kind}__{variant}__{config}__{family}'
    model_path, meta_path = folder / f'{name}.joblib', folder / f'{name}.json'
    if meta_path.exists() and model_path.exists():
        meta = json.loads(meta_path.read_text(encoding='utf-8'))
        if (meta['sha256'] == digest(model_path)
                and meta['training_data_sha256'] == hashlib.sha256(train.to_csv(index=False).encode()).hexdigest()
                and meta['feature_schema'] == cover.CONFIGS[config]):
            return meta
        raise ValueError(f'Artifact checksum mismatch: {name}')
    columns = cover.CONFIGS[config]
    target = train.y.to_numpy() if config == 'M5' else (train.y - train.y0).to_numpy()
    weight = base.weights(train)
    a, b = train[columns].to_numpy(float), test[columns].to_numpy(float)
    nets, scaler = [], None
    if family == 'RF':
        net = RandomForestRegressor(n_estimators=500, max_depth=10, min_samples_leaf=5,
                                    max_features=1 / 3, random_state=42, n_jobs=1)
        net.fit(a, target, sample_weight=weight)
        nets.append(net)
    else:
        scaler = StandardScaler().fit(a)
        a, b = scaler.transform(a), scaler.transform(b)
        for seed in base.SEEDS:
            ix = np.random.default_rng(seed).choice(len(a), size=len(a), p=weight / weight.sum())
            net = MLPRegressor(hidden_layer_sizes=(16, 8), alpha=0.01, max_iter=250, random_state=seed)
            with warnings.catch_warnings():
                warnings.simplefilter('ignore')
                net.fit(a[ix], target[ix])
            nets.append(net)
    replay = np.mean([net.predict(b) for net in nets], axis=0)
    if config != 'M5':
        replay += test.y0.to_numpy()
    replay = np.clip(replay, 0, None)
    checkpoint = LOCKED / 'coverage_checkpoints' / kind / f'{variant}__{config}__{family}.csv.gz'
    saved = pd.read_csv(checkpoint, parse_dates=['issue', 'target_date'])
    key = ['station_id', 'issue', 'target_date', 'h']
    if not saved[key].reset_index(drop=True).equals(test[key].reset_index(drop=True)):
        raise ValueError(f'Replay sample keys differ: {name}')
    difference = float(np.max(np.abs(saved.pred.to_numpy() - replay))) if len(test) else None
    verified = difference is not None and difference <= 1e-7
    artifact = dict(schema=columns, direct=config == 'M5', models=nets, scaler=scaler)
    joblib.dump(artifact, model_path)
    meta = dict(version=name, target_type=kind, variant=variant, feature_config=config, model_name=family,
                sha256=digest(model_path), feature_schema=columns, train_rows=len(train), test_rows=len(test),
                validation_rows=0, validation_note='Fixed hyperparameters; no separate validation split in registered protocol.',
                replay_max_abs_error=difference, replay_verified=verified, sklearn_version=sklearn.__version__,
                training_data_sha256=hashlib.sha256(train.to_csv(index=False).encode()).hexdigest(),
                checkpoint_sha256=digest(checkpoint), protocol_sha256=digest(cover.PROTOCOL if kind != 'morning' else supplement.PROTOCOL),
                artifact_file=model_path.relative_to(ROOT).as_posix(),
                status='REPLAY_VERIFIED_RESEARCH' if verified else 'REPLAY_MISMATCH_DO_NOT_ISSUE')
    meta_path.write_text(json.dumps(clean(meta), ensure_ascii=False, indent=2), encoding='utf-8')
    print(name, 'replay', difference, 'verified', verified, flush=True)
    return meta


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--export-models', action='store_true')
    parser.add_argument('--configs', nargs='+', default=list(cover.CONFIGS))
    args = parser.parse_args()
    DEST.mkdir(exist_ok=True)
    # drivers() extracts NetCDF: redirect its cache, never rewrite the frozen study directory.
    base.OUT = DEST / 'driver_cache'
    base.OUT.mkdir(exist_ok=True)
    snapshot = station_research.snapshot()
    old = json.loads((ROOT / 'data/derived/research_forecast_v1/summary.json').read_text(encoding='utf-8'))
    source_hashes = {str(p.relative_to(ROOT)): digest(p) for p in LOCKED.rglob('*') if p.is_file() and p.suffix in ('.csv', '.gz', '.json', '.sha256')}
    rows, artifact_metadata, series_parts = [], [], []
    for kind in ('h07', 'peak2', 'morning'):
        frame = supplement.build_morning() if kind == 'morning' else cover.build(kind)
        variants = supplement.morning_splits(frame) if kind == 'morning' else {'all': (frame[base.is_train(frame)], frame[base.is_test(frame)])}
        criterion = pd.read_csv(LOCKED / ('criterion_morning.csv' if kind == 'morning' else 'criterion_coverage.csv'))
        for variant, (train, test) in variants.items():
            for config in cover.CONFIGS:
                tr, te = train[train[f'ok_{config}']], test[test[f'ok_{config}']]
                train_counts = tr.groupby(['station_id', 'h']).size()
                for family in ('RF', 'MLP'):
                    path = LOCKED / 'coverage_checkpoints' / kind / f'{variant}__{config}__{family}.csv.gz'
                    if not path.exists():
                        continue
                    pred = pd.read_csv(path)
                    series_parts.append(pred.assign(target_type=kind, variant=variant, config=config, model=family)[
                        ['station_id','target_type','variant','config','model','h','issue','target_date','y','y0','pred']])
                    criteria = criterion[(criterion.variant == variant) & (criterion.config == config) & (criterion.model == family)]
                    for station in sorted(set(frame.station_id)):
                        s = snapshot['stations'][station]
                        for h in base.HORIZONS:
                            p = pred[(pred.station_id == station) & (pred.h == h)]
                            own = frame[frame.station_id == station]
                            c = criteria[(criteria.station_id == station) & (criteria.h == h)]
                            c = c.iloc[0].to_dict() if len(c) else {}
                            e = p.pred - p.y
                            paired = p.dropna(subset=['y0'])
                            pair_mae = float((paired.pred - paired.y).abs().mean()) if len(paired) else None
                            baseline = float((paired.y0 - paired.y).abs().mean()) if len(paired) else None
                            location = s['location'] or {}
                            rows.append(dict(station_id=station, name=s['name'], branch=s['branch'],
                                river_system=s['river_system'], longitude=location.get('lon'), latitude=location.get('lat'),
                                coordinate_quality=location.get('coordinate_quality'), target_type=kind, variant=variant,
                                horizon=h, feature_config=config, model_name=family,
                                station_train_n=int(train_counts.get((station, h), 0)), global_train_n=len(tr),
                                validation_n=0, validation_note='NOT_APPLICABLE_FIXED_PROTOCOL', test_n=len(p),
                                mae=float(e.abs().mean()) if len(p) else None, rmse=float(np.sqrt((e ** 2).mean())) if len(p) else None,
                                bias=float(e.mean()) if len(p) else None, persistence_paired_n=len(paired),
                                persistence_mae=baseline, model_mae_on_baseline_pairs=pair_mae,
                                improvement_pct=100 * (baseline - pair_mae) / baseline if baseline and pair_mae is not None else None,
                                misses=int(((p.y >= 4) & (p.pred < 4)).sum()),
                                false_alarms=int(((p.y < 4) & (p.pred >= 4)).sum()),
                                ci_mae_difference_low=c.get('ci_low'), ci_mae_difference_high=c.get('ci_high'),
                                verdict=c.get('verdict', 'NO_TEST'), sea_condition=own.mouth.iloc[0] or 'NONE',
                                regional_proxy=bool(own.proxy.iloc[0]), without_history=config == 'M5',
                                public_metrics=True, public_series=False,
                                future_issuance='REQUIRES_AS_OF_INPUT_AND_ARTIFACT_CHECK', map_position=bool(location)))
                    if args.export_models and config in args.configs and (kind != 'morning' or variant == 'S1'):
                        artifact_metadata.append(fit_artifact(kind, variant, config, family, tr, te))
        print('audited', kind, flush=True)
    detailed = pd.DataFrame(rows)
    detailed.to_csv(DEST / 'station_quality.csv', index=False, encoding='utf-8-sig')
    pd.concat(series_parts, ignore_index=True).to_csv(DEST / 'series_delivery.csv.gz', index=False)
    main_rows = detailed[((detailed.target_type != 'morning') & (detailed.variant == 'all')) | ((detailed.target_type == 'morning') & (detailed.variant == 'S1'))]
    trained_main = set(main_rows.loc[main_rows.station_train_n > 0, 'station_id'])
    tested_main = set(main_rows.loc[main_rows.test_n > 0, 'station_id'])
    trained = set(detailed.loc[detailed.station_train_n > 0, 'station_id'])
    tested_m = set(detailed.loc[detailed.test_n > 0, 'station_id'])
    v1_metrics = pd.read_csv(LOCKED / 'metrics_station.csv')
    tested = tested_m | set(v1_metrics.loc[v1_metrics.n > 0, 'station_id'])
    improved = set(main_rows.loc[main_rows.verdict == 'PASS', 'station_id'])
    v1_criteria = pd.read_csv(LOCKED / 'criterion_v1.csv')
    improved_any = set(detailed.loc[detailed.verdict == 'PASS', 'station_id']) | set(v1_criteria.loc[v1_criteria.verdict == 'PASS', 'station_id'])
    daily = set(frame.station_id) | {s['station_id'] for s in old['stations'] if s['labels']}
    forecast = {s['station_id'] for s in old['stations'] if s['group'] in ('A', 'B')}
    station_rows = []
    for s in old['stations']:
        unit = s['station_id']
        station_rows.append(dict(station_id=unit, name=s['name'], branch=s['branch'], coordinate=s['coordinate'],
            has_daily_label=unit in daily, historical_coverage=unit in forecast,
            trained_on_own_rows=unit in trained, has_test_rows=unit in tested, has_passing_cell=unit in improved,
            map_eligible=unit in forecast and bool(s['coordinate']),
            reason_no_forecast='No eligible current-history pairs and no assigned sea drivers for M5.' if unit in daily - forecast else None))
    result = dict(version='forecast_delivery_20261204', nature='RETROSPECTIVE',
        counts=dict(catalogue=len(station_rows), daily_label=len(daily), historical_coverage=len(forecast),
                    trained_on_own_rows=len(trained), tested=len(tested), at_least_one_passing_cell=len(improved),
                    trained_main_splits=len(trained_main), tested_main_splits=len(tested_main),
                    tested_m1_m5_all_splits=len(tested_m), passing_any_saved_configuration=len(improved_any),
                    forecast_with_coordinates=sum(s['map_eligible'] for s in station_rows),
                    forecast_without_coordinates=sum(s['historical_coverage'] and not s['coordinate'] for s in station_rows)),
        stations=station_rows, quality=clean(rows), additional_metrics=clean(v1_metrics.to_dict('records')), artifacts=artifact_metadata,
        not_forecast=[s for s in station_rows if s['has_daily_label'] and not s['historical_coverage']],
        uncertainty_note='Intervals refer to the difference in retrospective MAE, not prediction intervals. No calibrated prediction interval exists.',
        selection_note='PASS in any opened retrospective cell does not validate a test-selected serving rule.',
        sources=source_hashes)
    (DEST / 'quality_summary.json').write_text(json.dumps(clean(result), ensure_ascii=False), encoding='utf-8')
    (DEST / 'quality_manifest.json').write_text(json.dumps({'files': {n: digest(DEST / n) for n in ['quality_summary.json', 'station_quality.csv', 'series_delivery.csv.gz']}}, indent=2), encoding='utf-8')
    print(json.dumps(result['counts']), flush=True)
    print('not forecast', json.dumps(result['not_forecast'], ensure_ascii=True), flush=True)


if __name__ == '__main__':
    main()
