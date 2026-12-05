"""Son Doc research data preparation and feasibility counts (no model, no correlation with salinity is computed).

Reads locked/staged sources only; writes data/staging/sondoc_research_20261204/ (ignored) and round5/sondoc_*.csv.
Time handling: GFZ stamps are interpreted as UTC+7 (ASSUMPTION, UNVERIFIED); counts are repeated under a UTC reading.
Every lag / lead uses exact timestamp or calendar arithmetic, never "previous row". Salinity gaps are never filled.
"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import station_entity_model as m  # noqa: E402

ROOT, R5 = m.ROOT, m.R5
OUT = ROOT / 'data/staging/sondoc_research_20261204'
GFZ = ROOT / 'data/research/source_discovery/new_data_search_20261029/gfz_apel_2024'
RAW, EXT = ROOT / 'data/raw', ROOT / 'data/external'
LEADS_H = (2, 6, 12, 24)


def save(name, rows):
    pd.DataFrame(rows).to_csv(R5 / name, index=False, encoding='utf-8')


# ------------------------------------------------------------------ salinity: reconciliation and time structure
lines = (GFZ / '2024-004_Apel_salinity_SONDOC_1996-2016.csv').read_text(encoding='utf-8-sig').splitlines()[9:]
raw = pd.DataFrame([x.split(';') for x in lines if ';' in x], columns=['t', 'v'])
raw['t'] = pd.to_datetime(raw.t)
val = raw[raw.v.str.strip() != ''].copy()
val['v'] = val.v.astype(float)
dup = val.t.duplicated(keep=False)
sal = val[~dup].set_index('t').v.sort_index()                    # 18,300 valid samples (conflicting stamps removed, never averaged)
days_all = sal.groupby(sal.index.date)
n_day = days_all.size()
span = days_all.apply(lambda s: (s.index.max() - s.index.min()).total_seconds() / 3600)
full = n_day[n_day == 12].index
max_ok = n_day[(n_day >= 6) & (span >= 18)].index                # same rule as the existing derived daily maxima
recon = [('raw data lines', len(raw)), ('blank values', int((raw.v.str.strip() == '').sum())), ('rows with a value', len(val)),
         ('rows in conflicting timestamps (12 stamps, 2008-02-02)', int(dup.sum())), ('valid samples used', len(sal)),
         ('calendar days with data, raw values', val.t.dt.date.nunique()), ('calendar days with valid samples', len(n_day)),
         ('days with all 12 slots', len(full)), ('days with fewer than 12', int((n_day < 12).sum())),
         ('days eligible for a daily maximum (>=6 samples spanning >=18 h)', len(max_ok)),
         ('days with data but NOT eligible for a daily maximum', '; '.join(f'{d} ({n_day[d]} sample)' for d in n_day.index if d not in set(max_ok))),
         ('days with 11 samples', '; '.join(str(d) for d in n_day[n_day == 11].index)), ('sampling clock hours', ','.join(map(str, sorted(set(sal.index.hour))))),
         ('months present', ','.join(map(str, sorted(set(sal.index.month)))))]
save('sondoc_reconciliation.csv', [dict(item=a, value=b) for a, b in recon])

days = pd.DatetimeIndex(sorted(pd.to_datetime(list(n_day.index))))
breaks = np.r_[True, np.diff(days.values).astype('timedelta64[D]').astype(int) > 1]
seg_id = np.cumsum(breaks)
segs = pd.DataFrame({'day': days, 'seg': seg_id}).groupby('seg').day.agg(['min', 'max', 'size'])
segs['gap_days_before'] = (segs['min'] - segs['max'].shift()).dt.days - 1
segs.loc[segs['min'].dt.year != segs['max'].shift().dt.year, 'gap_days_before'] = np.nan  # between seasons: not a within-season gap
save('sondoc_segments.csv', segs.rename(columns={'min': 'start', 'max': 'end', 'size': 'length_days'}).to_dict('records'))
gaps = segs.gap_days_before.dropna()
seg_summary = dict(segments=len(segs), length_days_median=float(segs['size'].median()), length_days_p90=float(segs['size'].quantile(.9)), length_days_max=int(segs['size'].max()),
                   within_season_gap_median=float(gaps.median()), within_season_gap_p90=float(gaps.quantile(.9)), within_season_gap_max=int(gaps.max()))
save('sondoc_segment_summary.csv', [seg_summary])
seasons = []
for y, s in sal.groupby(sal.index.year):
    f = [d for d in full if d.year == y]
    fm = pd.Series([d.month for d in f]).value_counts()
    seasons.append(dict(season=y, samples=len(s), days=s.index.normalize().nunique(), full_days=len(f), first=str(s.index.min().date()), last=str(s.index.max().date()),
                        longest_run_days=int(segs[segs['min'].dt.year == y]['size'].max()), full_days_feb=int(fm.get(2, 0)), full_days_mar=int(fm.get(3, 0)), full_days_apr=int(fm.get(4, 0)),
                        usable=bool(len(f) >= 40 and all(fm.get(k, 0) >= 10 for k in (2, 3, 4)))))   # rule fixed before analysis
save('sondoc_seasons.csv', seasons)

# ------------------------------------------------------------------ drivers (all past or deterministic; sources kept separate)
fes = pd.read_csv(OUT / 'fes_ham_luong_hourly_1996_2016.csv.gz', parse_dates=['time_local_utc7']).set_index('time_local_utc7').astronomical_tide_cm
hq = pd.read_csv(RAW / 'hydrology/hull_vmd_discharge_2001_2018_20261202/derived/discharge_long_flagged.csv.gz', usecols=['station', 't', 'q_m3s'], low_memory=False)
hq['t'], hq['q'] = pd.to_datetime(hq.t, errors='coerce'), pd.to_numeric(hq.q_m3s, errors='coerce')
hq = hq.dropna(subset=['t', 'q'])
q_tc = hq[hq.station == 'TanChau'].drop_duplicates('t').set_index('t').q.sort_index()
q_mt = hq[hq.station == 'MyTHuan'].drop_duplicates('t').set_index('t').q.sort_index()
u = pd.read_csv(RAW / 'tides/uhslc_vungtau_hourly_20261030/vungtau_383b_hourly.csv')
u = u[u.sea_level_mm.notna()]
vt = pd.Series(u.sea_level_mm.to_numpy() / 10.0, index=pd.to_datetime(u.time_local.str[:19]))
vt = vt[~vt.index.duplicated()].sort_index()
hourly = pd.DataFrame({'tide_fes_ham_luong_cm': fes, 'q_tanchau_m3s': q_tc, 'q_mythuan_m3s': q_mt, 'sea_level_vungtau_cm': vt}).loc['1996-01-01':'2016-12-31']
hourly.to_csv(OUT / 'drivers_hourly_1996_2016.csv.gz', index_label='time_local_utc7')


def daily_mean(s, min_n=20):
    g = s.resample('D')
    return g.mean()[g.count() >= min_n]


om = pd.read_csv(RAW / 'meteorology/openmeteo/openmeteo_all_stations_daily.csv', encoding='utf-8-sig', parse_dates=['date'])
mt = om[om.station == 'MyTho'].set_index('date')
wl = []
for p in list((RAW / 'hydrology/tien_manual_long_20261029').glob('019804_Water_Level_Manual_*.csv')) + list((RAW / 'hydrology/tien_manual_history_20261029').glob('019804_Water_Level_Manual_*.csv')):
    if p.stem.endswith('_daily'):
        continue
    d = pd.read_csv(p, usecols=['observed_at', 'value'])
    wl.append(pd.Series(d.value.to_numpy(), index=pd.to_datetime(d.observed_at.str[:19])))
wl = pd.concat(wl).sort_index()
wl_d = wl[~wl.index.duplicated()].resample('D').mean().dropna()
eh = pd.read_csv(OUT / 'era5/era5_primary_hourly_features.csv.gz', parse_dates=['time_local_utc7']).set_index('time_local_utc7')
COAST_H = ['wind_onshore_ms', 'wind_alongshore_ms', 'msl_hpa', 'msl_anomaly_hpa', 'msl_change24h_hpa', 'msl_std72h_hpa'] + [
    f'{c}_mean{w}h' for w in (24, 72, 120) for c in ('wind_onshore_ms', 'wind_alongshore_ms', 'msl_hpa')]
ed = pd.read_csv(OUT / 'era5/era5_primary_daily.csv', parse_dates=['date_local']).set_index('date_local')
cm = pd.read_csv(EXT / 'copernicus_marine_cuatieu_20261129/daily.csv', parse_dates=['date_local'])
so = cm[(cm.variable == 'so') & (cm.point_id == 'CUA_DAI')].groupby('date_local').value.mean()
gt = list((RAW / 'oceanography/gtsm_reanalysis_v3_mouths_20261202/extract').glob('storm_surge_residual_hourly_*_v3.csv'))
sg = pd.concat([pd.read_csv(p, usecols=['time_utc', 'value_m']) for p in gt])
sg_d = pd.Series(sg.value_m.to_numpy(), index=(pd.to_datetime(sg.time_utc, utc=True) + pd.Timedelta(hours=7)).dt.tz_localize(None)).resample('D').mean().dropna()
daily = pd.DataFrame({
    'tide_range_fes_cm': fes.resample('D').max() - fes.resample('D').min(), 'q_tanchau_daily_mean_m3s': daily_mean(q_tc), 'q_mythuan_daily_mean_m3s': daily_mean(q_mt),
    'wl_mythuan_daily_mean_m': wl_d, 'rain_mytho_mm': mt.precipitation_sum, 'temp_mytho_c': mt.temperature_2m_mean, 'wind_max_mytho_ms': mt.windspeed_10m_max,
    'msl_coast_hpa': ed.msl_hpa, 'wind_onshore_coast_ms': ed.wind_onshore_ms, 'wind_alongshore_coast_ms': ed.wind_alongshore_ms,
    'surge_gtsm_m': sg_d, 'sea_salinity_cuadai': so,
    'sea_level_vungtau_daily_cm': daily_mean(vt)}).loc['1995-10-01':'2016-12-31']
daily.to_csv(OUT / 'drivers_daily_1996_2016.csv', index_label='date_local')

# ------------------------------------------------------------------ joint availability
hourly = hourly.join(eh.loc['1996-01-01':'2016-12-31', COAST_H])
HOURLY = {'tide': ['tide_fes_ham_luong_cm'], 'q_tc_h': ['q_tanchau_m3s'], 'q_mt_h': ['q_mythuan_m3s'], 'coast': COAST_H, 'sea_vt': ['sea_level_vungtau_cm']}
DAILY = {'q_tc': (['q_tanchau_daily_mean_m3s'], 30), 'wl': (['wl_mythuan_daily_mean_m'], 7), 'met': (['rain_mytho_mm', 'temp_mytho_c', 'wind_max_mytho_ms'], 7),
         'surge': (['surge_gtsm_m'], 1), 'sea_sal': (['sea_salinity_cuadai'], 1)}          # (columns, complete preceding days required)
CORE = ['tide', 'q_tc', 'wl', 'met']
full_window = {}
for k, (cols, L) in DAILY.items():           # True at day d when every one of days d-L..d-1 is present
    ok = daily[cols].notna().all(axis=1).astype(float)
    full_window[k] = ok.rolling(L, min_periods=L).sum().shift(1).eq(L)


def have_at(times, keys, lead_h=0):
    # tide is deterministic (checked at target time); measured/reanalysis hourly values are checked at the issue time;
    # daily variables need all complete days of their window BEFORE the issue date
    issue = times - pd.Timedelta(hours=lead_h)
    ok = np.ones(len(times), bool)
    for k in keys:
        if k in HOURLY:
            ok &= hourly[HOURLY[k]].reindex(times if k == 'tide' else issue).notna().all(axis=1).to_numpy()
        else:
            ok &= full_window[k].reindex(issue.normalize()).fillna(False).astype(bool).to_numpy()
    return ok


comparable = {r['season'] for r in seasons if r['usable']}          # salinity-only rule (15 of 21), distinct from "has data"


def burst_ids(t):
    d = pd.DatetimeIndex(sorted(t.normalize().unique()))
    return int(1 + (np.diff(d.values).astype('timedelta64[D]').astype(int) > 1).sum()) if len(d) else 0


COMBOS = {'M1 tide': ['tide'], 'M2 tide+Q': ['tide', 'q_tc'], 'M3 tide+Q+WL': ['tide', 'q_tc', 'wl'], 'M4 CORE (tide+Q+WL+inland met)': CORE,
          'M5 COASTAL (CORE+ERA5 coast)': CORE + ['coast'], 'M6 OPTIONAL COASTAL+Vung Tau sea level': CORE + ['coast', 'sea_vt'],
          'M7 OPTIONAL COASTAL+GTSM surge': CORE + ['coast', 'surge'], 'M8 OPTIONAL COASTAL+model sea salinity': CORE + ['coast', 'sea_sal'], 'Q Mythuan hourly': ['q_mt_h']}
matrix, month_rows, season_rows = [], [], []
for tz_label, shift in (('GFZ read as UTC+7 (assumption)', 0), ('GFZ read as UTC (sensitivity)', 7)):
    sh = sal.copy()
    sh.index = sh.index + pd.Timedelta(hours=shift)
    for name, keys in COMBOS.items():
        t = sh.index[have_at(sh.index, keys)]
        n_per_day = pd.Series(1, index=t).groupby(t.normalize()).sum()
        d_ok = n_per_day[n_per_day == 12].index
        months = pd.Series(1, index=d_ok).groupby([d_ok.year, d_ok.month]).sum()
        seas = pd.Series(1, index=d_ok).groupby(d_ok.year).sum()
        matrix.append(dict(time_reading=tz_label, combo=name, rows_2h=len(t), days_any=t.normalize().nunique(), days_full12=len(d_ok), bursts=burst_ids(t),
                           months_with_data=len(set(zip(t.year, t.month))), months_with_10_full_days=int((months >= 10).sum()), seasons_with_data=t.year.nunique(),
                           seasons_with_40_full_days=int((seas >= 40).sum()), comparable_seasons_with_data=len(comparable & set(t.year)),
                           first=str(t.min())[:10] if len(t) else '', last=str(t.max())[:10] if len(t) else ''))
        if not shift:
            for (y, mo), g in pd.Series(1, index=t).groupby([t.year, t.month]):
                month_rows.append(dict(combo=name, year=y, month=mo, rows_2h=len(g), days=g.index.normalize().nunique(), full_days=int(((d_ok.year == y) & (d_ok.month == mo)).sum())))
            for y, g in pd.Series(1, index=t).groupby(t.year):
                season_rows.append(dict(combo=name, season=y, rows_2h=len(g), days=g.index.normalize().nunique(), full_days=int((d_ok.year == y).sum()), comparable_season=y in comparable))
save('sondoc_overlap_matrix.csv', matrix)
save('sondoc_month_matrix.csv', month_rows)
save('sondoc_season_matrix.csv', season_rows)

# ------------------------------------------------------------------ forecast-lead sample counts (issue time t, target t+h)
CONFIGS = [('E1 history+season', []), ('E2 +tide', ['tide']), ('E3 +Q', ['q_tc']), ('E4 +inland met', ['met']), ('E5 +tide+Q', ['tide', 'q_tc']), ('E6 CORE', CORE),
           ('E4c +ERA5 coast', ['coast']), ('E6c COASTAL', CORE + ['coast']), ('O1 E6c+Vung Tau', CORE + ['coast', 'sea_vt']), ('O2 E6c+surge', CORE + ['coast', 'surge']),
           ('O3 E6c+sea salinity', CORE + ['coast', 'sea_sal'])]
lead_rows, season_lead_rows = [], []


season_lead_rows = []


def count(h, name, ok):
    t = sal.index[ok] + pd.Timedelta(hours=h)          # target times
    per_season = pd.Series(1, index=t).groupby(t.year).sum()
    n = lambda mask: int(mask.sum())
    for y in range(1996, 2017):                      # every season listed, zero included
        season_lead_rows.append(dict(lead_h=h, set=name, season=y, split='train' if y <= 2009 else ('validation' if y <= 2012 else 'test'), rows=n(t.year == y)))
    lead_rows.append(dict(lead_h=h, set=name, rows=len(t), days=t.normalize().nunique(), bursts=burst_ids(t), seasons_with_data=len(per_season),
                          seasons_with_200_rows=int((per_season >= 200).sum()), comparable_seasons=len(comparable & set(t.year)),
                          train_rows=n(t.year <= 2009), validation_rows=n(t.year.isin([2010, 2011, 2012])), test_rows=n(t.year >= 2013),
                          train_seasons=len({y for y in t.year if y <= 2009}), validation_seasons=len({y for y in t.year if 2010 <= y <= 2012}), test_seasons=len({y for y in t.year if y >= 2013})))


for h in LEADS_H:
    issue = sal.index                                                    # issue times are salinity stamps t; target t+h must also be observed
    target_ok = sal.reindex(issue + pd.Timedelta(hours=h)).notna().to_numpy()
    hist = np.ones(len(sal), bool)
    for back in range(0, 24, 2):                                         # exactly t-22h, t-20h, ..., t (12 samples)
        hist &= sal.reindex(issue - pd.Timedelta(hours=back)).notna().to_numpy()
    same_hour = sal.reindex(issue + pd.Timedelta(hours=h - 24)).notna().to_numpy()   # E0b: target hour on the previous day
    count(h, 'E0 persistence S(t) alone', target_ok)
    count(h, 'E0b S(t+h-24h) alone', target_ok & same_hour)
    for name, keys in CONFIGS:
        count(h, name, target_ok & hist & have_at(issue + pd.Timedelta(hours=h), keys, lead_h=h))
    count(h, 'COMMON E0-E6 and E6c', target_ok & hist & same_hour & have_at(issue + pd.Timedelta(hours=h), CORE + ['coast'], lead_h=h))
save('sondoc_lead_samples.csv', lead_rows)
save('sondoc_lead_by_season.csv', season_lead_rows)

# ------------------------------------------------------------------ daily targets and lag windows (windows fixed in the protocol)
WINDOWS = {'tide range, lags 0-14 d': (['tide_range_fes_cm'], 14), 'Q Tan Chau daily, lags 0-30 d': (['q_tanchau_daily_mean_m3s'], 30),
           'water level My Thuan, lags 0-14 d': (['wl_mythuan_daily_mean_m'], 14), 'coastal wind+pressure ERA5, lags 0-5 d': (['wind_onshore_coast_ms', 'wind_alongshore_coast_ms', 'msl_coast_hpa'], 5),
           'inland wind speed, lags 0-5 d': (['wind_max_mytho_ms'], 5), 'rain, lags 0-10 d': (['rain_mytho_mm'], 10)}
max_days = pd.DatetimeIndex(pd.to_datetime(list(max_ok)))
lag_rows = []
for target_name, target in (('y1 daily mean / y3 daily range (12-sample days)', pd.DatetimeIndex(pd.to_datetime(list(full)))), ('y2 daily maximum (eligible days)', max_days)):
    prev = np.isin((target - pd.Timedelta(days=1)).values, target.values)
    lag_rows.append(dict(target=target_name, window='previous day also eligible', target_days=len(target), usable=int(prev.sum()), seasons=target[prev].year.nunique()))
    for w, (cols, L) in WINDOWS.items():
        ok = np.ones(len(target), bool)
        for lag in range(L + 1):
            ok &= daily[cols].reindex(target - pd.Timedelta(days=lag)).notna().all(axis=1).to_numpy()
        lag_rows.append(dict(target=target_name, window=w, target_days=len(target), usable=int(ok.sum()), seasons=target[ok].year.nunique()))
save('sondoc_lag_window_samples.csv', lag_rows)
(OUT / 'prep_manifest.json').write_text(json.dumps(dict(valid_samples=len(sal), time_assumption='GFZ stamps read as UTC+7: UNVERIFIED', hourly_rows=len(hourly), daily_rows=len(daily),
                                                         notes='drivers keep source resolution; monthly discharge not converted to hourly; no salinity gap filling'), indent=2), encoding='utf-8')
