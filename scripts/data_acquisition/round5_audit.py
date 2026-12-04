"""Audit of the datasets downloaded in rounds 4-5: counts, completeness, depth, concurrency and how salinity was derived.

Read-only on data/staging; writes summaries to outputs/data_acquisition_20261203/round5/. No value is merged into project datasets.
"""
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / 'data/staging/research_20261203r5'
OUT = ROOT / 'outputs/data_acquisition_20261203/round5'


def pss78(conductivity_us_cm, t_c):
    """Practical salinity from in-situ conductivity at atmospheric pressure (UNESCO 1983)."""
    rt_ratio = (conductivity_us_cm / 1000.0) / 42.914
    c = [0.6766097, 2.00564e-2, 1.104259e-4, -6.9698e-7, 1.0031e-9]
    r = rt_ratio / sum(k * t_c ** i for i, k in enumerate(c))
    a = [0.0080, -0.1692, 25.3851, 14.0941, -7.0261, 2.7081]
    b = [0.0005, -0.0056, -0.0066, -0.0375, 0.0636, -0.0144]
    f = (t_c - 15) / (1 + 0.0162 * (t_c - 15))
    return sum(k * r ** (i / 2) for i, k in enumerate(a)) + f * sum(k * r ** (i / 2) for i, k in enumerate(b))


def static_stations():
    d = pd.read_csv(SRC / 'bdj_e105314/file_919210.bin', sep=';')
    d['Datetime'] = pd.to_datetime(d['Datetime'], errors='coerce')
    d['date'] = d['Datetime'].dt.date
    print('== BDJ static stations ==')
    print('rows', len(d), '| station numbers', d.Station.nunique(), '| coordinate pairs', len(d[['Latitude', 'Longitude']].drop_duplicates()),
          '| visits (station,date)', len(d[['Station', 'date']].drop_duplicates()), '| dates', d.date.nunique())
    print('time range', d.Datetime.min(), '->', d.Datetime.max(), '| unparsed datetime', int(d.Datetime.isna().sum()))
    print('lat', d.Latitude.min(), d.Latitude.max(), '| lon', d.Longitude.min(), d.Longitude.max(), '| depth m', d.Depth.min(), d.Depth.max())
    for col in ['T', 'Cond', 'SCond', 'Sal', 'TDS', 'Vel', 'Dist2mouth']:
        print(f'  {col}: non-null {int(d[col].notna().sum())} min {d[col].min()} max {d[col].max()}')
    full = d.dropna(subset=['T', 'Cond', 'Sal'])
    print('rows with T+Cond+Sal', len(full))
    diff = pss78(full.Cond, full['T']) - full.Sal
    print('Sal - PSS78(Cond,T): median abs', round(float(diff.abs().median()), 4), '| p95 abs', round(float(diff.abs().quantile(.95)), 4))
    both = d.dropna(subset=['SCond', 'TDS'])
    print('TDS/SCond ratio median', round(float((both.TDS / both.SCond.replace(0, np.nan)).median()), 4), '(constant ratio means TDS is computed)')
    # surface value per station visit: the shallowest sample, only if it is within 1 m of the surface
    s = d.sort_values('Depth').groupby(['Station', 'date'], as_index=False).first()
    s = s[(s.Depth <= 1) & s.Sal.notna()]
    print('surface visits (shallowest sample <=1 m with Sal):', len(s))
    by = s.groupby(['Waterbody', 'date']).agg(points=('Station', 'nunique'), sal_max=('Sal', 'max'), km_min=('Dist2mouth', 'min'),
                                                 km_max=('Dist2mouth', 'max'), t_first=('Datetime', 'min'), t_last=('Datetime', 'max')).reset_index()
    by['hours'] = ((by.t_last - by.t_first).dt.total_seconds() / 3600).round(1)
    # samples across the width at one distance are one along-river anchor, so count distinct distances
    by = by.merge(s.groupby(['Waterbody', 'date'], as_index=False).agg(positions=('Dist2mouth', 'nunique')), on=['Waterbody', 'date'])
    for n in (2, 3, 4, 5):
        sel = by[by.positions >= n]
        print(f'  branch-days with >={n} distinct along-river positions: {len(sel)}; with max salinity >=1: {int((sel.sal_max >= 1).sum())}; branches {sel.Waterbody.nunique()}')
    sentinel = (d.Cond >= 32767) | (d.SCond >= 32767)
    ok = full[~sentinel.loc[full.index]]
    res = (pss78(ok.Cond, ok['T']) - ok.Sal).abs()
    print('conductivity overflow value 32767:', int(sentinel.sum()), 'rows | residual without them: median', round(float(res.median()), 4), 'p95', round(float(res.quantile(.95)), 4))
    print(by.groupby('Waterbody').agg(branch_days=('date', 'size'), max_points=('points', 'max'), sal_max=('sal_max', 'max')).to_string())
    by.to_csv(OUT / 'bdj_static_branch_days.csv', index=False)
    s.to_csv(OUT / 'bdj_static_surface.csv', index=False)


def trawls():
    d = pd.read_csv(SRC / 'bdj_e105314/file_919211.bin', sep=';')
    d['Datetime'] = pd.to_datetime(d['Datetime'], errors='coerce')
    d['date'] = d.Datetime.dt.date
    print('== BDJ bottom trawls ==')
    print('rows', len(d), '| dates', d.date.nunique(), '| range', d.Datetime.min(), '->', d.Datetime.max())
    print('surface salinity', int(d['s.S'].notna().sum()), '| bottom salinity', int(d['b.S'].notna().sum()), '| both', int((d['s.S'].notna() & d['b.S'].notna()).sum()))
    by = d.dropna(subset=['s.S']).groupby(['Waterbody', 'date']).size()
    print('branch-days with surface salinity at >=3 trawls:', int((by >= 3).sum()), '| >=5:', int((by >= 5).sum()))
    by.rename('trawls').reset_index().to_csv(OUT / 'bdj_trawl_branch_days.csv', index=False)
    p = pd.read_csv(SRC / 'bdj_e105314/file_919366.bin', sep=';')
    print('== BDJ pelagic trawls == rows', len(p), '| trawls', p.Trawl.nunique(), '| salinity column present:', any(c in p.columns for c in ('Sal', 's.S')))


def reconstructed():
    d = pd.read_csv(SRC / 'zenodo_23497554/salinity_daily_reconstructed.csv')
    st = pd.read_csv(SRC / 'zenodo_23497554/stations.csv')
    print('== Zenodo 23497554 ==')
    print('rows', len(d), '| stations', d.station.nunique(), '| dates', d.date.nunique(), d.date.min(), d.date.max())
    print(d.groupby('type').agg(rows=('date', 'size'), values=('salinity_ppt', 'count')).to_string())
    print('coordinate sources:', st.coord_source.value_counts().to_dict(), '| approximate', int(st.approximate_position.sum()))


def bentre():
    d = pd.read_csv(SRC / 'bentre_github/bentre_station_year.csv')
    b = d[d.network == 'Ben Tre']
    print('== Ben Tre station-year panel (GitHub) ==')
    print('rows', len(d), '| Ben Tre rows', len(b), 'stations', b.stationName.nunique(), 'years', b.year.min(), b.year.max(),
          '| salinity annual', int(b.Salinity_annual.notna().sum()), '| dry', int(b.Salinity_dry.notna().sum()), '| salinity max', b.Salinity_annual.max())
    b[['stationName', 'River', 'latitude', 'longitude']].drop_duplicates().to_csv(OUT / 'bentre_panel_coordinates.csv', index=False)


if __name__ == '__main__':
    OUT.mkdir(parents=True, exist_ok=True)
    static_stations()
    trawls()
    reconstructed()
    bentre()
