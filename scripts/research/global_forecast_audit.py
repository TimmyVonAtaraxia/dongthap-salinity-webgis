"""Station audit for the multi-station daily forecasting study (no model, no correlation, no value statistics).

Targets are never pooled: peak2 (max of both tidal peaks), h07 (07h), morning (max up to the morning, notices),
dmean/dmax (all 12 two-hourly samples, Son Doc only), app_dmax (whole-day maximum read from the ĐBSCL V2 app).
Each label kind names its source statistic in LABELS; a training run chooses kinds explicitly. Writes outputs/monthly_research/global_multistation_20261204/.
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from backend.services import station_research as research  # noqa: E402

OUT = ROOT / 'outputs/monthly_research/global_multistation_20261204'
HORIZONS = (1, 3, 7)


# label kind -> statistics it is built from (explicit; no kind borrows another kind's rows)
LABELS = {
    'h07': 'fixed_time_07h; instantaneous_2hourly at 07:xx; app_instant read at exactly 07:00',
    'peak2': 'max(tidal_peak_am, tidal_peak_pm), only days with both bulletin peaks',
    'morning': 'max_to_morning (notices)',
    'dmean': 'mean of 12 instantaneous_2hourly samples (Son Doc)',
    'dmax': 'max of 12 instantaneous_2hourly samples (Son Doc)',
    'app_dmax': 'app_daily_max (whole-day maximum from the ĐBSCL V2 app; highest value if a day has several readings)',
}


def season(days):
    return days.year + (days.month == 12)


def targets():
    """Long table station_id, target_type, date, value (g/L). One value per station, type and day; nothing filled."""
    data = research.snapshot()
    out = []
    for unit, rows in data['by_unit'].items():
        d = pd.DataFrame(rows)
        d['g'] = pd.to_numeric(d.value_native, errors='coerce')
        ec = pd.to_numeric(d.value_ec_mS_m_in_ec_unified, errors='coerce')
        d.loc[ec.notna(), 'g'] = ec[ec.notna()] * 0.0064                      # one salinity scale; EC samples keep the project factor
        d['date'] = pd.to_datetime(d.day, errors='coerce')
        d = d.dropna(subset=['g', 'date'])

        def add(kind, series):
            out.extend(dict(station_id=unit, target_type=kind, date=i, value=float(v)) for i, v in series.items())

        def of(stat):
            return d[d.statistic == stat].groupby('date').g.mean()

        am, pm = of('tidal_peak_am'), of('tidal_peak_pm')
        both = pd.concat([am, pm], axis=1, join='inner')
        if len(both):
            add('peak2', both.max(axis=1))
        add('h07', of('fixed_time_07h'))
        add('morning', of('max_to_morning'))
        app = d[d.statistic == 'app_daily_max'].groupby('date').g.max()
        add('app_dmax', app)
        exact7 = d[(d.statistic == 'app_instant') & (d.parameter == 'salinity') & (d.observation_time_local.str[:5] == '07:00')]
        add('h07', exact7.groupby('date').g.mean())                         # app reading at exactly 07:00 is a 07h value
        two = d[d.statistic == 'instantaneous_2hourly']
        if len(two):
            g = two.groupby('date').g
            full = g.count() == 12
            add('dmean', g.mean()[full])
            add('dmax', g.max()[full])
            at7 = two[two.observation_time_local.str.startswith('07:')].groupby('date').g.mean()
            add('h07', at7)                                                     # same quantity: salinity at 07h
    return pd.DataFrame(out)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    data = research.snapshot()
    t = targets()
    t['season'] = season(pd.DatetimeIndex(t.date))
    rows = []
    for (unit, kind), g in t.groupby(['station_id', 'target_type']):
        s = data['stations'][unit]
        dates = pd.DatetimeIndex(sorted(g.date))
        have = set(dates)
        runs = np.split(np.arange(len(dates)), np.where(np.diff(dates.values).astype('timedelta64[D]').astype(int) > 1)[0] + 1)
        row = dict(station_id=unit, name=s['name'], system=s['river_system'], branch=s['branch'], chainage_km=s['chainage_km'], has_coordinate=bool(s['location']),
                   coordinate_quality=(s['location'] or {}).get('coordinate_quality', ''), target_type=kind, days=len(dates), seasons=g.season.nunique(),
                   first=str(dates[0].date()), last=str(dates[-1].date()), longest_run_days=max(len(r) for r in runs), runs=len(runs),
                   share_next_day=round(float(np.mean([d + pd.Timedelta(days=1) in have for d in dates])), 3),
                   targets_by_season=';'.join(f'{k}:{v}' for k, v in g.season.value_counts().sort_index().items()))
        for h in HORIZONS:
            row[f'pairs_h{h}'] = int(sum(d - pd.Timedelta(days=h) in have for d in dates))
        rows.append(row)
    a = pd.DataFrame(rows).sort_values(['target_type', 'system', 'chainage_km'])
    a.to_csv(OUT / 'station_target_audit.csv', index=False, encoding='utf-8')
    t.to_csv(OUT / 'targets_long.csv', index=False, encoding='utf-8')
    summary = a.assign(usable=a.pairs_h1 >= 60).groupby('target_type').agg(stations=('station_id', 'size'), stations_ge60_pairs=('usable', 'sum'), days=('days', 'sum'),
                                                                          pairs_h1=('pairs_h1', 'sum'), pairs_h3=('pairs_h3', 'sum'), pairs_h7=('pairs_h7', 'sum'))
    summary.to_csv(OUT / 'target_group_summary.csv', encoding='utf-8')
    pd.set_option('display.width', 250)
    print(summary.to_string())
    print(a[['target_type', 'name', 'system', 'has_coordinate', 'days', 'seasons', 'pairs_h1', 'pairs_h3', 'pairs_h7', 'targets_by_season']].to_string(index=False))
    print('catalogue stations', len(data['stations']), 'with any daily target', a.station_id.nunique())


if __name__ == '__main__':
    main()
