"""Audit the map hindcast: provenance of every row, no input after the issue date, and leave-one-station-out
leakage through neighbour features. Nothing is fitted and no locked result is rewritten.

Outputs under outputs/map_anchors_20261205/: hindcast_provenance.csv.gz, hindcast_audit.json
"""
import gzip
import hashlib
import json
import math
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import joblib
import numpy as np
import pandas as pd
import global_forecast_experiment as base
import global_coverage_experiment as cover
import map_hindcast as hindcast
import hybrid_anchor_evaluation as hybrid
from backend.services import station_research as research

OUT = ROOT / 'outputs/map_anchors_20261205'


def artifact_for(name):
    info = json.loads((hindcast.DELIVERY / 'artifacts' / f'{name}.json').read_text(encoding='utf-8'))
    path = ROOT / info['artifact_file']
    assert info['replay_verified'] and hashlib.sha256(path.read_bytes()).hexdigest() == info['sha256']
    return joblib.load(path), info


def provenance(upstream, tides, coast):
    values = pd.read_csv(hindcast.DEST / 'values.csv.gz', parse_dates=['target_date'])
    values['issue_date'] = values.target_date - pd.to_timedelta(values.h, unit='D')
    values['variant'] = np.where(values.target_type == 'morning', 'S1', 'all')
    values['model_version'] = values.target_type + '__' + values.variant + '__' + values.config + '__' + values.model
    manifest = json.loads((hindcast.DEST / 'manifest.json').read_text(encoding='utf-8'))
    values['model_sha256'] = values.model_version.map(manifest['artifacts'])
    report, worst = [], 0.0
    for kind in ('h07', 'peak2', 'morning'):
        series, meta = hindcast.context(kind)
        part = values[values.target_type == kind]
        targets = {u: sorted(set(g.target_date)) for u, g in part.groupby('station_id')}
        frame = hindcast.rows_for(kind, targets, upstream, tides, coast, series, meta)
        key = ['station_id', 'target_date', 'h']
        hashes = {}
        for name, group in part.groupby('model_version'):
            artifact, _ = artifact_for(name)
            joined = group.merge(frame, on=key, how='left', suffixes=('', '_f'))
            x = joined[artifact['schema']].to_numpy(float)
            assert np.isfinite(x).all(), name
            predicted = hindcast.predict(artifact, joined, name.split('__')[2] == 'M5')
            worst = max(worst, float(np.max(np.abs(predicted - joined.pred.to_numpy()))))
            for index, row in zip(group.index, x):
                hashes[index] = hashlib.sha256(np.round(row, 6).tobytes()).hexdigest()[:16]
        values.loc[part.index, 'input_sha256_16'] = pd.Series(hashes)
        already = {(u, d) for u, s in series.items() for d in s}
        report.append(dict(target_type=kind, rows=len(part), stations=part.station_id.nunique(),
                           first_target=str(part.target_date.min().date()), last_target=str(part.target_date.max().date()),
                           rows_with_an_observation_at_target=int(sum((u, d) in already for u, d in
                                                                     zip(part.station_id, part.target_date)))))
    values.sort_values(['target_type', 'station_id', 'target_date', 'config', 'model', 'h']).to_csv(
        OUT / 'hindcast_provenance.csv.gz', index=False, compression='gzip')
    return report, worst


def no_future_inputs(upstream, tides, coast):
    """Perturb every observation and upstream reading after a cut; features issued on or before it must not move."""
    cut = pd.Timestamp('2026-03-01')
    checked = {}
    real_csv = base.daily_csv

    def perturbed(patterns, value='value'):
        s = real_csv(patterns, value)
        return s.where(s.index <= cut, s + 1000.0)

    base.daily_csv = perturbed
    try:
        changed_upstream = hindcast.prepare()[0]
    finally:
        base.daily_csv = real_csv
    for kind in ('h07', 'peak2'):
        series, meta = hindcast.context(kind)
        later = {u: {d: (v if d <= cut else v + 100.0) for d, v in s.items()} for u, s in series.items()}
        days = {u: list(pd.date_range('2026-02-01', '2026-03-08')) for u in series}
        a = hindcast.rows_for(kind, days, upstream, tides, coast, series, meta)
        b = hindcast.rows_for(kind, days, changed_upstream, tides, coast, later, meta)
        mask = a.issue <= cut
        columns = [c for c in cover.CONFIGS['M4'] + cover.CONFIGS['M5'] if c != 'h' and c in a.columns]
        x, y = a.loc[mask, columns].to_numpy(float), b.loc[mask, columns].to_numpy(float)
        checked[kind] = dict(rows=int(mask.sum()), columns=len(set(columns)),
                             identical=bool(np.allclose(x, y, equal_nan=True)))
    return checked


def loso_without_target(upstream, tides, coast):
    """M5 reads neighbour readings. Recompute neighbours with the held-out station removed from every input."""
    data = research.snapshot()
    stations = data['stations']
    pairs_by_system = {s: {(p['a'], p['b']) for p in info['pairs']} for s, info in data['systems'].items()}
    cases = pd.read_csv(OUT / 'loso.csv')
    cases = cases[(cases.config == 'M5') & cases.interp_model.notna()]
    kinds = {'at_07h': 'h07', 'daily_max_2peaks': 'peak2', 'max_to_morning': 'morning'}
    results = []
    for observation_type, kind in kinds.items():
        series, meta = hindcast.context(kind)
        variant = 'S1' if kind == 'morning' else 'all'
        observed = {d: {u: v[0] for u, v in vals.items()}
                    for d, vals in research._daily_values(data, observation_type).items()}
        for family in ('RF', 'MLP'):
            artifact, _ = artifact_for(f'{kind}__{variant}__M5__{family}')
            part = cases[(cases.type == observation_type) & (cases.model == family)]
            for unit, group in part.groupby('station'):
                without = {u: s for u, s in series.items() if u != unit}
                days = sorted(pd.to_datetime(group.date.unique()))
                system = stations[unit]['river_system']
                others = [u for u in without if stations[u]['river_system'] == system
                          and research._is_anchor(stations[u], 'all')]
                if not others:
                    continue
                frame = hindcast.rows_for(kind, {u: days for u in others}, upstream, tides, coast, without,
                                          {u: meta[u] for u in without})
                frame = frame[frame[artifact['schema']].notna().all(axis=1)]
                frame = frame.assign(pred=hindcast.predict(artifact, frame, True))
                lookup = {(r.station_id, str(r.target_date.date()), r.h): float(r.pred) for r in frame.itertuples()}
                for row in group.itertuples():
                    clean = {u: lookup[(u, row.date, row.h)] for u in others if (u, row.date, row.h) in lookup}
                    obs = {u: v * research.TO_G_L for u, v in observed.get(row.date, {}).items()
                           if u != unit and u in others}
                    pairs = pairs_by_system.get(system, set())
                    results.append(dict(type=observation_type, model=family, h=row.h, observed=row.observed_g_l,
                                        before=row.interp_model, after=hybrid.estimate_at(unit, clean, stations, pairs),
                                        mixed_before=row.interp_mixed,
                                        mixed_after=hybrid.estimate_at(unit, {**clean, **obs}, stations, pairs)))
    frame = pd.DataFrame(results)
    summary = []
    for (observation_type, family, h), g in frame.groupby(['type', 'model', 'h']):
        both = g.dropna(subset=['before', 'after'])
        summary.append(dict(type=observation_type, model=family, h=int(h), n=len(both),
                            mae_before=round(float((both.before - both.observed).abs().mean()), 4),
                            mae_after=round(float((both.after - both.observed).abs().mean()), 4),
                            max_change_g_l=round(float((both.after - both.before).abs().max()), 4),
                            cases_changed=int(((both.after - both.before).abs() > 1e-6).sum())))
    return summary


def rights():
    """Which hindcast rows rest only on openly licensed inputs?"""
    data = research.snapshot()
    values = pd.read_csv(hindcast.DEST / 'values.csv.gz')
    station_public = {u: all(r['rights_class'] == 'PUBLIC' for r in rows) for u, rows in data['by_unit'].items()}
    training_public = None
    series, _ = hindcast.context('h07')
    training_public = [u for u in series if station_public.get(u)]
    return dict(rows=len(values), rows_for_stations_with_only_public_observations=int(
        values.station_id.map(lambda u: station_public.get(u, False)).sum()),
        pooled_training_stations_h07=len(series), pooled_training_stations_h07_public=len(training_public),
        conclusion='Mọi artifact được học gộp trên nhãn bản tin chưa có quyền phát lại, nên không dòng nào có căn cứ '
                   'công bố rõ ràng; cần chủ dữ liệu hoặc owner quyết định.')


def main():
    upstream, tides, coast = hindcast.prepare()
    report, worst = provenance(upstream, tides, coast)
    result = dict(provenance=report, replay_max_abs_difference=worst,
                  no_future_inputs=no_future_inputs(upstream, tides, coast), rights=rights(),
                  loso_without_target_M5=loso_without_target(upstream, tides, coast),
                  limits=['Biến ngoại sinh lấy từ tệp hiện có, không phải bản đã công bố tại ngày phát hành giả lập.',
                          'Triều thiên văn dùng ngày đích (tính trước được); atlas FES phát hành sau.',
                          'Mô hình gộp đã học trên chuỗi lịch sử (giai đoạn train) của cả trạm bị giữ lại.',
                          'M1, M2, M3 không đọc trạm lân cận nên không rò rỉ qua đường này.'])
    (OUT / 'hindcast_audit.json').write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding='utf-8')
    print(json.dumps({k: v for k, v in result.items() if k != 'loso_without_target_M5'}, ensure_ascii=False, indent=1))
    print(pd.DataFrame(result['loso_without_target_M5']).to_string(index=False))


if __name__ == '__main__':
    main()
