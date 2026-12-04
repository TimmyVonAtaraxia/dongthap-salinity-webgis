"""Why can (or can't) a forecast be issued today? Inputs only: no model is loaded and no value is predicted.

Uses the same feature construction as issue_research_forecast.py. For every catalogue station x label x horizon it
records the latest observation, each driver's latest date, the missing features and the runnable configurations.
Scenarios answer "how many stations if blocker X were removed" by marking inputs as available, never by filling values.
Outputs: outputs/forecast_readiness_<date>/{forecast_readiness.csv,driver_status.csv,scenarios.csv,summary.json}
"""
import csv
import json
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import numpy as np
import pandas as pd
import global_forecast_audit as audit
import global_forecast_experiment as base
import global_coverage_experiment as cover
import issue_research_forecast as issue
from backend.services import station_research

KINDS = ('h07', 'peak2', 'morning')
GROUPS = {'history': base.H, 'tide': base.T, 'discharge': base.Q, 'water_level': base.W, 'rain': base.M,
          'coast': base.C}
# class of a missing input: what has to change for it to appear
CLASS = {'tide': 'INCOMPATIBLE_NO_RESEARCH_MOUTH', 'discharge': 'STALE_SOURCE_PUBLICATION_LAG',
         'water_level': 'STALE_SOURCE_PUBLICATION_LAG', 'rain': 'NO_PIPELINE', 'coast': 'NO_PIPELINE_AND_SOURCE_LAG'}
SCENARIOS = [
    ('S0_now', ()),
    ('S1_station_reading_on_issue_day', ('history',)),
    ('S2_plus_upstream_same_series', ('history', 'discharge', 'water_level')),
    ('S3_plus_rain', ('history', 'discharge', 'water_level', 'rain')),
    ('S4_plus_coastal_wind_pressure', ('history', 'discharge', 'water_level', 'rain', 'coast')),
]


def main():
    captured = datetime.now(timezone.utc)
    today = pd.Timestamp(str(captured.astimezone(issue.VN).date())).as_unit('ns')
    base.OUT = issue.DEST / 'driver_cache'
    base.OUT.mkdir(parents=True, exist_ok=True)
    upstream, tides, coast = base.drivers()
    live = issue.current_live_drivers(today, captured, upstream)
    snapshot = station_research.snapshot()
    table = pd.concat([audit.targets(), issue.live_targets(captured)], ignore_index=True)
    table = table.drop_duplicates(['station_id', 'target_type', 'date'], keep='last')
    table = table[table.date <= today]
    live_rows = issue.live_targets(captured)
    out = DEST = ROOT / f'outputs/forecast_readiness_{today:%Y%m%d}'
    out.mkdir(parents=True, exist_ok=True)

    def last(frame, column):
        s = frame[column].dropna()
        return str(s.index.max().date()) if len(s) else ''

    # upstream rows are indexed by issue date and describe the day before it
    def raw_last(column):
        s = upstream[column].dropna()
        return str((s.index.max() - pd.Timedelta(days=1)).date()) if len(s) else ''

    def mrc_last(station, variable):
        """Newest day of the SAME series used for training, from the study files and every live collection."""
        wanted = {'q': '22a8130e3593419784367fb4f1d864c0', 'wl': '3bd17f3a15804c76bbad950867370528'}[variable]
        days = [raw_last('q1' if variable == 'q' else 'wl1')]
        for path in (ROOT / 'data/live/mrc').glob('*/features.csv'):
            with path.open(encoding='utf-8-sig', newline='') as handle:
                days += [r['date_local'] for r in csv.DictReader(handle) if r.get('series_id') == wanted]
        return max(d for d in days if d)

    drivers = [
        dict(input='FES2022b tide', latest=str(max(f.index.max() for f in tides.values()).date()), needed='ngày đích D+h',
             status='AVAILABLE', daily_update='Không cần: đã tính tới 31/12/2027', collector='-'),
        dict(input='Lưu lượng Kratie (MRC, Calculated daily)', latest=mrc_last('KRATIE', 'q'), needed='ngày D-1',
             status='STALE', daily_update='Nguồn công bố trễ; chưa đo được lịch', collector='scripts/live/collect_live.py (mrc)'),
        dict(input='Mực nước Tân Châu (MRC, Manual)', latest=mrc_last('TAN_CHAU', 'wl'), needed='ngày D-1',
             status='STALE', daily_update='Nguồn công bố trễ; Telemetry là chuỗi khác, không thay',
             collector='scripts/live/collect_live.py (mrc)'),
        dict(input='Mưa Mỹ Tho (Open-Meteo archive)', latest=raw_last('rain1'), needed='ngày D-1, cửa sổ 7 ngày',
             status='NO_PIPELINE', daily_update='Có thể: API Open-Meteo hằng ngày', collector='chưa có (collector chỉ lấy gió max và khí áp)'),
        dict(input='Gió và khí áp ven biển (ERA5)', latest=str(max(f.msl1.dropna().index.max() for f in coast.values()).date() - pd.Timedelta(days=1).to_pytimedelta()),
             needed='ngày D-1, cửa sổ 3 ngày', status='NO_PIPELINE', daily_update='ERA5T trễ khoảng 5 ngày: D-1 không bao giờ có',
             collector='chưa có'),
    ]
    live_latest = live_rows.groupby('station_id').date.max().to_dict()
    for station, when in sorted(live_latest.items()):
        drivers.append(dict(input=f'Độ mặn trạm {station}', latest=str(when.date()), needed='ngày D',
                            status='AVAILABLE' if when == today else 'WAITING_TODAY' if (today - when).days == 1 else 'STALE',
                            daily_update='Bản tin hằng ngày trong mùa', collector='scripts/live/collect_live.py (tiengiang)'))

    rows, tallies = [], defaultdict(set)
    for kind in KINDS:
        data = table[table.target_type == kind]
        series = {u: dict(zip(g.date, g.value)) for u, g in data.groupby('station_id')}
        meta = {u: snapshot['stations'][u] for u in series}
        for unit, station in sorted(snapshot['stations'].items()):
            if unit not in series:
                for h in base.HORIZONS:
                    rows.append(dict(station_id=unit, name=station['name'], label=kind, horizon=h, as_of=str(today.date()),
                                     latest_observation='', age_days='', live_collector='NO', runnable_configs='',
                                     chosen_config='', blocker_class='NO_DATA', missing_features='toàn bộ lịch sử nhãn'))
                continue
            values = series[unit]
            s, system, mouth, proxy, spatial, features, age = issue.station_inputs(unit, values, series, meta, today, kind, upstream, coast)
            collected = unit in set(live_rows[live_rows.target_type == kind].station_id)
            for h in base.HORIZONS:
                target = today + pd.Timedelta(days=h)
                f = issue.horizon_inputs(features, mouth, kind, target, h, tides)
                missing = issue.missing_inputs(f, spatial)
                runnable = [c for c in cover.CONFIGS if not missing[c] and (c == 'M5' or f['y0'] is not None)]
                chosen = next((c for c in ('M4', 'M3', 'M2', 'M1') if c in runnable), None) if f['y0'] is not None \
                    else ('M5' if 'M5' in runnable else None)
                absent = sorted({x for config in missing.values() for x in config})
                classes = []
                if f['y0'] is None:
                    classes.append('STALE' if collected else 'NO_PIPELINE_FOR_STATION')
                for group, columns in GROUPS.items():
                    if group != 'history' and any(x in columns for x in absent):
                        classes.append(f'{group}:{CLASS[group]}')
                rows.append(dict(station_id=unit, name=station['name'], label=kind, horizon=h, as_of=str(today.date()),
                                 latest_observation=str(max(values).date()), age_days=age,
                                 live_collector='YES' if collected else 'NO', runnable_configs=' '.join(runnable),
                                 chosen_config=chosen or '', blocker_class=';'.join(classes),
                                 missing_features=' '.join(absent)))
                for name, granted in SCENARIOS:
                    # S1+ assume the daily reading only for stations the collector actually follows
                    have = lambda column: any(column in GROUPS[g] for g in granted if g != 'history') or (
                        f.get(column) is not None and np.isfinite(f.get(column)))
                    y0 = f['y0'] is not None or ('history' in granted and collected)
                    for config, columns in cover.CONFIGS.items():
                        needs_history = config != 'M5'
                        others = [c for c in columns if c not in base.H]
                        if (needs_history and not y0) or (config == 'M4' and not spatial):
                            continue
                        if all(have(c) for c in others):
                            tallies[(name, kind, h, config)].add(unit)
                            tallies[(name, kind, h, 'ANY')].add(unit)

    def write(name, items):
        with (out / name).open('w', encoding='utf-8-sig', newline='') as handle:
            writer = csv.DictWriter(handle, fieldnames=list(items[0]))
            writer.writeheader()
            writer.writerows(items)

    scenarios = [dict(scenario=name, label=kind, horizon=h,
                      **{c: len(tallies[(name, kind, h, c)]) for c in (*cover.CONFIGS, 'ANY')})
                 for name, _ in SCENARIOS for kind in KINDS for h in base.HORIZONS]
    write('forecast_readiness.csv', rows)
    write('driver_status.csv', drivers)
    write('scenarios.csv', scenarios)
    summary = dict(as_of_utc=captured.isoformat(), issue_date=str(today.date()),
                   catalogue_stations=len(snapshot['stations']),
                   stations_issuable_now=len({r['station_id'] for r in rows if r['chosen_config']}),
                   collector_stations=sorted(live_latest),
                   scenario_distinct_stations={name: len(set().union(*[v for k, v in tallies.items() if k[0] == name and k[3] == 'ANY']))
                                               for name, _ in SCENARIOS},
                   out_of_training_season=today.month not in (1, 2, 3, 4, 5, 6),
                   note='Kịch bản chỉ đánh dấu đầu vào là có; không điền giá trị, không dự đoán, không phát hành.')
    (out / 'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    print(pd.DataFrame(scenarios).query('horizon == 1').to_string(index=False))
    print(pd.DataFrame(drivers).iloc[:, :4].to_string(index=False))


if __name__ == '__main__':
    main()
