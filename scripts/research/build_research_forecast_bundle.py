"""Station matrix, coverage and aggregate results of the multi-station study, as one checksummed read-only bundle.

Public part: names, positions, counts, aggregate errors, classes; plus the per-day series of Son Doc only (CC BY 4.0
labels). Per-day predictions at bulletin stations go to a separate file that the API serves to staff only.
Usage: python build_research_forecast_bundle.py
Writes data/derived/research_forecast_v1/ (git-ignored) and station_forecast_matrix.csv in the study folder.
"""
import hashlib
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import global_forecast_analysis as analysis  # noqa: E402
import global_forecast_audit as audit_module  # noqa: E402
from backend.services import station_research as research  # noqa: E402

OUT = analysis.OUT
DEST = ROOT / 'data/derived/research_forecast_v1'
KINDS = ('h07', 'peak2', 'morning')
CONFIGS = ('M1', 'M2', 'M3', 'M4', 'M5')
HORIZONS = (1, 3, 7)
MIN_TRAIN = 60
MAIN_VARIANT = {'h07': 'all', 'peak2': 'all', 'morning': 'S1'}
# can the inputs of a configuration be had on the morning of issue? Facts about the sources, not about model skill.
INFERENCE = {
    'M1': 'Được, nếu có số đo ngày phát (bản tin công bố trong ngày).',
    'M2': 'Được về mặt nguồn: triều tính trước; lưu lượng Kratie và mực nước Tân Châu cần nạp hằng ngày (độ trễ công bố chưa xác minh).',
    'M3': 'Chưa: ERA5 công bố trễ khoảng 5 ngày; cần nguồn gió, áp suất dự báo và đánh giá lại với nguồn đó.',
    'M4': 'Chưa: cùng lý do ERA5 như M3.',
    'M5': 'Chưa: cùng lý do ERA5 như M3.',
}


def clean(value):
    if isinstance(value, (float, np.floating)):
        return None if not np.isfinite(value) else round(float(value), 4)
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.bool_,)):
        return bool(value)
    return value


def records(frame):
    return [{k: clean(v) for k, v in row.items()} for row in frame.to_dict('records')]


def main():
    data = research.snapshot()
    audit = pd.read_csv(OUT / 'station_exclusion_audit.csv').set_index('station_id')
    rows = {k: pd.read_csv(OUT / f'coverage_station_rows_{k}.csv') for k in ('h07', 'peak2')}
    rows['morning'] = pd.read_csv(OUT / 'coverage_station_rows_morning.csv')
    cover = {k: pd.concat([analysis.read(f) for f in sorted((OUT / 'coverage_checkpoints' / k).glob('*.csv.gz'))], ignore_index=True) for k in KINDS}
    for k, f in cover.items():
        f['m4'] = f.m4.astype(bool)
    morning_cut = pd.Timestamp('2024-04-01')
    targets = audit_module.targets()
    morning_days = {u: set(g.date) for u, g in targets[targets.target_type == 'morning'].groupby('station_id')}

    interp = pd.read_csv(OUT / 'interpolation_station.csv')
    stations = []
    for unit, s in sorted(data['stations'].items()):
        loc = s['location'] or {}
        item = dict(station_id=unit, name=s['name'], branch=s['branch'] or '', river_system=s['river_system'] or '', chainage_km=clean(s['chainage_km']),
                    coordinate=[loc['lon'], loc['lat']] if loc else None, coordinate_quality=loc.get('coordinate_quality'), labels={},
                    status=audit.loc[unit, 'primary_status'] if unit in audit.index else '')
        for kind in KINDS:
            table = rows[kind]
            own = table[table.station_id == unit]
            if not len(own):
                continue
            served = {c: {str(h): int(own[own.h == h][f'ok_{c}'].sum()) for h in HORIZONS} for c in CONFIGS}
            predictions = cover[kind][(cover[kind].station_id == unit) & (cover[kind].variant == MAIN_VARIANT[kind])]
            if kind == 'morning':                                    # D+1 pairs whose target falls in the S1 training window
                days = set(morning_days.get(unit, ()))
                train_pairs = sum(d < morning_cut and d - pd.Timedelta(days=1) in days for d in days)
            else:
                train_pairs = int(own[(own.split == 'train') & (own.h == 1)].ok_M1.sum())
            history = next((c for c in ('M4', 'M3', 'M2', 'M1') if len(predictions[predictions.config == c])), None)
            results = {}
            for h in HORIZONS:
                cell = {}
                for slot, config in (('history', history), ('direct', 'M5')):
                    for model in ('RF', 'MLP'):
                        g = predictions[(predictions.config == config) & (predictions.model == model) & (predictions.h == h)] if config else predictions.iloc[0:0]
                        if not len(g):
                            continue
                        score = analysis.scores(g)
                        verdict = analysis.against_persistence(g)['verdict']
                        cell.setdefault(slot, {})[model] = {k: clean(v) for k, v in dict(n=score.n, mae=score.mae, rmse=score.rmse, bias=score.bias, events=score.events,
                                                                                         misses=score.misses, false_alarms=score.false_alarms, verdict=verdict).items()}
                base_rows = predictions[(predictions.config == history) & (predictions.model == 'RF') & (predictions.h == h)] if history else predictions.iloc[0:0]
                if len(base_rows):
                    score = analysis.scores(base_rows.assign(pred=base_rows.y0))
                    cell['persistence'] = {k: clean(v) for k, v in dict(n=score.n, mae=score.mae, misses=score.misses).items()}
                hit = interp[(interp.target_type == kind) & (interp.station_id == unit) & (interp.h == h) & (interp.n > 0)]
                if len(hit):
                    cell['interpolation'] = {r.method: {'n': int(r.n), 'mae': clean(r.mae), 'misses': int(r.misses)} for r in hit.itertuples()}
                if cell:
                    results[str(h)] = cell
            proxy = bool(own.proxy.astype(bool).any())
            has_history = bool(history) or any(sum(served[c].values()) for c in ('M1', 'M2', 'M3', 'M4'))
            if has_history and train_pairs >= MIN_TRAIN:
                group = 'A'
            elif has_history or sum(served['M5'].values()):
                group = 'B'
            else:
                group = 'D'
            item['labels'][kind] = dict(group=group, train_pairs_h1=train_pairs, rows_by_config=served, history_config=history, proxy_tide=proxy, results=results,
                                        forecast_without_latest_observation=bool(sum(served['M5'].values())))
        stations.append(item)

    # C: a catalogue position between two forecast anchors of one river system, for a label both anchors share
    for item in stations:
        order = [v['group'] for v in item['labels'].values()]
        item['group'] = min(order) if order else 'D'
        item['interpolatable_labels'] = []
        if item['river_system'] and item['chainage_km'] is not None:
            for kind in KINDS:
                anchors = [o['chainage_km'] for o in stations if o is not item and o['river_system'] == item['river_system'] and o['chainage_km'] is not None
                           and o['labels'].get(kind, {}).get('group') in ('A', 'B')]
                if anchors and min(anchors) < item['chainage_km'] < max(anchors):
                    item['interpolatable_labels'].append(kind)
        if item['group'] == 'D' and item['interpolatable_labels']:
            item['group'] = 'C'

    reaches = []
    for kind in KINDS:
        for system in sorted({s['river_system'] for s in stations if s['river_system']}):
            km = sorted(s['chainage_km'] for s in stations if s['river_system'] == system and s['chainage_km'] is not None and s['labels'].get(kind, {}).get('group') in ('A', 'B'))
            # geometry only (GRIT, CC BY-NC): consecutive forecast anchors that lie on one path
            ids = [s['station_id'] for s in sorted(stations, key=lambda s: s['chainage_km'] or 0) if s['river_system'] == system and s['chainage_km'] is not None
                   and s['labels'].get(kind, {}).get('group') in ('A', 'B')]
            pairs = {(p['a'], p['b']): p['geometry'] for p in data['systems'].get(system, {}).get('pairs', [])}
            lines, left = [], 0
            while left < len(ids) - 1:
                for right in range(left + 1, len(ids)):
                    found = pairs.get((ids[left], ids[right])) or pairs.get((ids[right], ids[left]))
                    if found:
                        lines.append(found)
                        left = right
                        break
                else:
                    left += 1
            reaches.append(dict(target_type=kind, river_system=system, anchors=len(km), from_km=km[0] if km else None, to_km=km[-1] if km else None,
                                length_km=round(km[-1] - km[0], 3) if len(km) > 1 else 0.0, geometry=lines if kind == 'h07' else []))

    coverage = []
    for kind in KINDS:
        for config in CONFIGS:
            for h in HORIZONS:
                with_rows = [s for s in stations if s['labels'].get(kind, {}).get('rows_by_config', {}).get(config, {}).get(str(h), 0) > 0]
                tested = cover[kind][(cover[kind].config == config) & (cover[kind].variant == MAIN_VARIANT[kind]) & (cover[kind].h == h)].station_id.nunique()
                branches = pd.Series([s['branch'] or '(chưa rõ)' for s in with_rows], dtype=object).value_counts().to_dict()
                coverage.append(dict(target_type=kind, config=config, h=h, stations_servable=len(with_rows), stations_tested=int(tested),
                                     by_branch={str(k): int(v) for k, v in branches.items()}))

    def table(name):
        path = OUT / name
        return records(pd.read_csv(path)) if path.exists() else []

    v1 = analysis.read(OUT / 'predictions_h07.csv.gz')
    son = v1[(v1.experiment == 'lobo_train_tien_test_hamluong') & (v1.station_id == 'SONDOC') & v1.config.isin(['G5', 'G8'])]
    public_series = []
    for (config, model, h), g in son.groupby(['config', 'model', 'h']):
        g = g.sort_values('target_date')
        public_series.append(dict(station_id='SONDOC', config=config, model=model, h=int(h), unit='g/L',
                                  points=[[str(r.target_date.date()), clean(float(r.y)), clean(float(r.pred)), clean(float(r.y0))] for r in g.itertuples()]))

    groups = pd.Series([s['group'] for s in stations]).value_counts().to_dict()
    summary = dict(
        version='research_forecast_v1', generated=str(pd.Timestamp.now().floor('s')),
        nature='Đánh giá hồi cứu; không có dự báo nào được phát hành trước khi biết kết quả.',
        protocols={p.stem: p.read_text().split()[0] for p in sorted(OUT.glob('*protocol.sha256'))},
        counts=dict(catalogue=len(stations), with_coordinate=sum(bool(s['coordinate']) for s in stations), with_daily_label=sum(bool(s['labels']) for s in stations),
                    groups={k: int(groups.get(k, 0)) for k in 'ABCD'},
                    direct_forecast=sum(s['group'] in ('A', 'B') for s in stations),
                    without_latest_observation=sum(any(v['forecast_without_latest_observation'] for v in s['labels'].values()) for s in stations),
                    interpolatable=sum(bool(s['interpolatable_labels']) for s in stations),
                    future_forecasts_issued=0),
        inference=INFERENCE, stations=stations, coverage=coverage, reaches=reaches,
        pooled_common=table('coverage_common_pooled.csv'), pooled_v1=table('metrics_pooled.csv'), interpolation=table('interpolation_pooled.csv'),
        sondoc_contribution=table('sondoc_contribution.csv'), tide_proxy=table('tide_proxy_summary.csv'), public_series_index=[
            {k: s[k] for k in ('station_id', 'config', 'model', 'h')} for s in public_series],
    )
    DEST.mkdir(parents=True, exist_ok=True)
    private = pd.concat([cover[k][(cover[k].variant == MAIN_VARIANT[k])].assign(target_type=k) for k in KINDS])
    private = private[['target_type', 'station_id', 'config', 'model', 'h', 'issue', 'target_date', 'y', 'y0', 'pred']]
    private.round(4).to_csv(DEST / 'series_internal.csv.gz', index=False)
    (DEST / 'summary.json').write_text(json.dumps(summary, ensure_ascii=False), encoding='utf-8')
    (DEST / 'series_public.json').write_text(json.dumps(public_series, ensure_ascii=False), encoding='utf-8')
    files = ('summary.json', 'series_public.json', 'series_internal.csv.gz')
    (DEST / 'manifest.json').write_text(json.dumps(dict(version='research_forecast_v1', files={n: hashlib.sha256((DEST / n).read_bytes()).hexdigest() for n in files}), indent=2),
                                        encoding='utf-8')
    matrix = []
    for s in stations:
        flat = dict(station_id=s['station_id'], name=s['name'], branch=s['branch'], river_system=s['river_system'], group=s['group'], status=s['status'],
                    has_coordinate=bool(s['coordinate']), interpolatable=';'.join(s['interpolatable_labels']))
        for kind in KINDS:
            v = s['labels'].get(kind)
            flat[f'{kind}_group'] = v['group'] if v else ''
            flat[f'{kind}_configs'] = ';'.join(c for c in CONFIGS if v and sum(v['rows_by_config'][c].values()))
            for h in HORIZONS:
                cell = (v or {}).get('results', {}).get(str(h), {})
                for model in ('RF', 'MLP'):
                    got = cell.get('history', {}).get(model) or cell.get('direct', {}).get(model) or {}
                    flat[f'{kind}_h{h}_{model}_n'] = got.get('n', '')
                    flat[f'{kind}_h{h}_{model}_mae'] = got.get('mae', '')
                    flat[f'{kind}_h{h}_{model}_verdict'] = got.get('verdict', '')
        matrix.append(flat)
    pd.DataFrame(matrix).to_csv(OUT / 'station_forecast_matrix.csv', index=False, encoding='utf-8')
    print(json.dumps(summary['counts'], ensure_ascii=False))
    print(pd.DataFrame(reaches).drop(columns='geometry').to_string(index=False))


if __name__ == '__main__':
    main()
