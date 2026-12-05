"""Hydrometeorological data readiness audit (read-only). Builds
  hydromet_source_characteristics.csv  one row per source x variable: coverage measured from the files themselves
  hydromet_overlap_matrix.csv          one row per salinity/EC target series x driver family: records that can actually be joined
  hydromet_sondoc_hourly_overlap.csv   timestamp-level join for the 2-hourly Son Doc record
No model is trained; nothing is downloaded. "Available at issue time" is a product-type statement, not a verified publication calendar.
"""
import glob
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import station_entity_model as m  # noqa: E402

ROOT, R5 = m.ROOT, m.R5
E, RAW = ROOT / 'data/external', ROOT / 'data/raw'
LAG_DAYS = 14  # fixed before looking at results: a sample is lag-ready if the driver exists on all 14 previous days
src_rows, FAMILY = [], {}   # FAMILY[name] = set of dates with at least one source


def add_source(family, source, variable, unit, kind, times, resolution, spatial, location, tz, datum, issue, expected_step=None):
    t = pd.to_datetime(pd.Series(times)).dropna()
    t = t.drop_duplicates().sort_values()
    days = set(t.dt.date)
    first, last = t.iloc[0], t.iloc[-1]
    span_days = (last.date() - first.date()).days + 1
    miss_days = 1 - len(days) / span_days
    miss_steps = ''
    if expected_step == 'h':
        miss_steps = round(1 - len(t) / (((last - first).total_seconds() / 3600) + 1), 4)
    src_rows.append(dict(family=family, source=source, variable=variable, unit=unit, data_kind=kind, time_resolution=resolution, spatial_resolution=spatial, location=location,
                         first=str(first)[:16], last=str(last)[:16], n_timestamps=len(t), n_days=len(days), missing_day_share=round(miss_days, 4), missing_hour_share=miss_steps,
                         timezone=tz, vertical_datum=datum, available_at_issue=issue))
    FAMILY.setdefault(family, set()).update(days)
    return t


ISSUE_ASTRO = 'computable in advance (astronomical); atlas released after hindcast dates'
ISSUE_RETRO = 'retrospective product only in this repo'
ISSUE_FC = 'provider also issues forecasts, but no archived forecast vintages are held'
ISSUE_NRT = 'near-real-time telemetry; historical publication lag not verified'

f = pd.read_csv(E / 'fes2022b_mouths_20261129/hourly_tide.csv', usecols=['station_id', 'observation_time', 'value'])
fes_t = None
for sid, g in f.groupby('station_id'):
    t = add_source('astronomical_tide', 'FES2022b (extracted)', f'astronomical tide @{sid}', 'cm', 'model (harmonic)', g.observation_time.str[:19], 'hourly', 'atlas cell at mouth', sid, 'UTC+7', 'about model mean sea level', ISSUE_ASTRO, 'h')
    if sid == 'FES_CUA_TIEU':
        fes_t = t

u = pd.read_csv(RAW / 'tides/uhslc_vungtau_hourly_20261030/vungtau_383b_hourly.csv')
u_t = add_source('coastal_total_water_level', 'UHSLC Vung Tau 383B', 'sea level (observed total)', 'mm', 'observed', u[u.sea_level_mm.notna()].time_local.str[:19], 'hourly', 'point gauge', 'Vung Tau', 'UTC+7 (converted)', 'station datum, not tied to MSL in repo', 'delayed delivery', 'h')
for kind, fam, lab in (('total_water_level', 'coastal_total_water_level', 'total water level'), ('storm_surge_residual', 'storm_surge', 'storm surge residual')):
    files = glob.glob(str(RAW / f'oceanography/gtsm_reanalysis_v3_mouths_20261202/extract/{kind}_hourly_*.csv'))
    g = pd.concat([pd.read_csv(p, usecols=['station', 'time_utc']) for p in files])
    add_source(fam, 'GTSM reanalysis v3 (selected months)', lab, 'm', 'model reanalysis', (pd.to_datetime(g.time_utc, utc=True) + pd.Timedelta('7h')).dt.tz_localize(None), 'hourly', f'{g.station.nunique()} offshore points', 'off the river mouths', 'UTC->UTC+7', 'model MSL', ISSUE_RETRO, 'h')

c = pd.read_csv(E / 'copernicus_marine_cuatieu_20261129/daily.csv')
for var, fam, unit in (('so', 'sea_salinity', '1e-3'), ('thetao', 'sea_temperature', 'degC'), ('zos', 'coastal_total_water_level', 'm'), ('uo', 'sea_current', 'm/s')):
    g = c[(c.variable == var) & c.value.notna()]
    add_source(fam, 'Copernicus Marine (GLORYS12 + analysis)', var, unit, 'model reanalysis/analysis', g.date_local, 'daily', '~1/12 degree', 'Cua Tieu, Cua Dai', 'local date', 'geoid (zos)', ISSUE_FC)

er = pd.read_csv(RAW / 'meteorology/era5_hourly_cuatieu_20261129/daily.csv')
for var, fam in (('u10', 'wind'), ('msl', 'pressure')):
    g = er[(er.variable == var) & er.value.notna()]
    add_source(fam, 'ERA5 (aggregated daily)', var, 'm/s' if var == 'u10' else 'Pa', 'reanalysis', g.date_local, 'daily from hourly', '0.25 degree', 'Cua Tieu', 'local date', '-', ISSUE_FC)
om = pd.read_csv(E / 'openmeteo_cuatieu_daily_20261129/daily.csv')
add_source('wind', 'Open-Meteo archive (mouth)', 'wind speed/direction/gust', 'm/s', 'reanalysis-based', om[om.wind_speed_10m_max.notna()].date_local, 'daily', '~0.1-0.25 degree', 'Cua Tieu', 'local date', '-', ISSUE_FC)
add_source('pressure', 'Open-Meteo archive (mouth)', 'MSL pressure', 'hPa', 'reanalysis-based', om[om.pressure_msl_mean.notna()].date_local, 'daily', '~0.1-0.25 degree', 'Cua Tieu', 'local date', '-', ISSUE_FC)
ms = pd.read_csv(RAW / 'meteorology/openmeteo/openmeteo_all_stations_daily.csv')
for st, g in ms.groupby('station'):
    add_source('rain', 'Open-Meteo archive (stations)', f'precipitation @{st}', 'mm', 'reanalysis-based', g[g.precipitation_sum.notna()].date, 'daily', 'grid cell', st, 'local date', '-', ISSUE_FC)
    add_source('wind', 'Open-Meteo archive (stations, inland)', f'max wind speed @{st}', 'm/s', 'reanalysis-based', g[g.windspeed_10m_max.notna()].date, 'daily', 'grid cell', st, 'local date', '-', ISSUE_FC)
    add_source('air_temperature', 'Open-Meteo archive (stations)', f'air temperature @{st}', 'degC', 'reanalysis-based', g[g.temperature_2m_mean.notna()].date, 'daily', 'grid cell', st, 'local date', '-', ISSUE_FC)

k = pd.read_csv(glob.glob(str(E / 'mrc_kratie_discharge_20261029/*Calculated daily discharge*.csv'))[0], usecols=['observed_at', 'value'])
add_source('discharge', 'MRC Kratie (calculated daily)', 'discharge', 'm3/s', 'observed-derived', k[k.value.notna()].observed_at.str[:10], 'daily', 'station', 'Kratie (Cambodia)', 'UTC+7', '-', ISSUE_NRT)
md = pd.read_excel(RAW / 'hydrology/tanchau_discharge_mendeley_20261029/Daily-averaged_discharge_TanChau.xlsx', header=None, skiprows=3)
md = md[pd.to_datetime(md[0], errors='coerce').notna() & pd.to_numeric(md[1], errors='coerce').notna()]
add_source('discharge', 'Tan Chau daily discharge (Mendeley)', 'discharge', 'm3/s', 'published compilation', md[0], 'daily', 'station', 'Tan Chau', 'local date', '-', ISSUE_RETRO)
hq = pd.read_csv(RAW / 'hydrology/hull_vmd_discharge_2001_2018_20261202/derived/discharge_long_flagged.csv.gz', usecols=['station', 't', 'q_m3s'])
hq = hq[hq.q_m3s.notna()]
hq_t = add_source('discharge', 'Hull VMD discharge', f'hourly discharge ({hq.station.nunique()} stations)', 'm3/s', 'observed', hq.t, 'hourly', 'station', 'delta stations', 'local naive (assumed UTC+7)', '-', ISSUE_RETRO, 'h')
gl = pd.read_csv(RAW / 'hydrology/glofas_multipoint_20261129/daily.csv', usecols=['date_local', 'value'])
add_source('discharge', 'GloFAS (6 points)', 'river discharge', 'm3/s', 'model reanalysis', gl[gl.value.notna()].date_local, 'daily', '0.05 degree', 'Kratie..My Thuan', 'local date', '-', ISSUE_FC)

for p in glob.glob(str(RAW / 'hydrology/tien_manual_long_20261029/*Manual*.csv')) + glob.glob(str(RAW / 'hydrology/tien_manual_history_20261029/*Manual*.csv')) + glob.glob(str(E / 'tien_manual_2024_2026_20261029/*Manual*.csv')):
    cols = pd.read_csv(p, nrows=1).columns
    if 'observed_at' not in cols:
        continue
    d = pd.read_csv(p, usecols=['site_code', 'parameter', 'observed_at', 'value'])
    if d.parameter.iloc[0] != 'Water Level':
        continue
    add_source('inland_water_level', f'MRC manual water level ({Path(p).parent.name})', f'water level @{d.site_code.iloc[0]}', 'm', 'observed', d[d.value.notna()].observed_at.str[:10], 'sub-daily', 'station', d.site_code.iloc[0], 'UTC+7', 'station gauge datum (not unified)', ISSUE_NRT)
vk = pd.read_csv(E / 'mrc_vamkenh_wl_2024_2026_20261129/telemetry.csv', usecols=['date_local', 'level_m'])
add_source('inland_water_level', 'MRC Vam Kenh telemetry', 'water level', 'm', 'observed telemetry', vk[vk.level_m.notna()].date_local, '15 min', 'station', 'Vam Kenh', 'UTC+7', 'station datum', ISSUE_NRT)
hw = pd.read_csv(RAW / 'hydrology/hull_vmd_waterlevel_2016_2018_20261202/derived/waterlevel_long.csv.gz', usecols=['station', 'time_local_naive', 'wl_m'])
add_source('inland_water_level', 'Hull VMD water level', f'hourly level ({hw.station.nunique()} stations)', 'm', 'observed', hw[hw.wl_m.notna()].time_local_naive, 'hourly', 'station', 'delta stations', 'local naive', 'local datum', ISSUE_RETRO, 'h')
pd.DataFrame(src_rows).to_csv(R5 / 'hydromet_source_characteristics.csv', index=False, encoding='utf-8')

# ------------------------------------------------------------------ salinity / EC targets from the candidate layer
obs = pd.read_csv(R5 / 'observations_candidate.csv', low_memory=False)
obs = obs[~obs.quality_flag.astype(str).str.startswith('IDENTITY_CONFLICT')].copy()
obs['d'] = pd.to_datetime(obs.observation_date.astype(str).str[:10], errors='coerce').dt.date
s = obs.source_station_id.astype(str)
TARGETS = {
    'Son Doc 2h (GFZ)': obs.source_dataset == 'gfz_4_4_2024_004',
    'Vam Kenh bulletins daily': (s == 'VAM_KENH') & obs.observation_class.isin(['B', 'C']),
    'Vam Kenh period max': (s == 'VAM_KENH') & (obs.observation_class == 'E'),
    'Vam Giong daily': (s == 'VAM_GIONG') & obs.observation_class.isin(['B', 'C']),
    'Rach Muong daily': (s == 'RACH_MUONG') & obs.observation_class.isin(['B', 'C']),
    'My Tho monthly EC (MRC)': (s == 'MY_THO') & (obs.parameter_family == 'EC_MEASURED') & (obs.observation_class == 'D'),
    'My Thuan monthly EC (MRC)': (s == 'MY_THUAN') & (obs.parameter_family == 'EC_MEASURED'),
    'Tan Chau monthly EC (MRC)': (s == 'TAN_CHAU') & (obs.parameter_family == 'EC_MEASURED'),
    'Ham Luong daily (My Hoa, An Hiep)': (obs.branch == 'Hàm Luông') & obs.canonical_entity_id.isin(['MYHOA', 'ANHIEP']) & (obs.observation_class == 'C'),
    'Ham Luong period max (XMAN)': (obs.branch == 'Hàm Luông') & (obs.source_dataset == 'xman_bulletins'),
    'Song Hau field surveys (BDJ)': (obs.branch == 'Sông Hậu') & (obs.observation_class == 'F'),
    'Song Hau period max (ODM/NCHMF/XMAN)': (obs.branch == 'Sông Hậu') & (obs.observation_class == 'E'),
}
DRIVERS = ['astronomical_tide', 'coastal_total_water_level', 'storm_surge', 'discharge', 'inland_water_level', 'wind', 'pressure', 'rain', 'sea_salinity', 'sea_temperature']
CORE = ['astronomical_tide', 'discharge', 'inland_water_level', 'wind', 'pressure', 'rain']
FAMILY['core_set(tide,Q,WL,wind,pressure,rain)'] = set.intersection(*[FAMILY[k] for k in CORE])
FAMILY['core_plus_sea(salinity,total WL)'] = FAMILY['core_set(tide,Q,WL,wind,pressure,rain)'] & FAMILY['sea_salinity'] & FAMILY['coastal_total_water_level']


FAMILY['core_pre2015(Q,WL,wind,rain)'] = FAMILY['discharge'] & FAMILY['inland_water_level'] & FAMILY['wind'] & FAMILY['rain']


def dry_season(day):
    return day.year + 1 if day.month == 12 else (day.year if day.month <= 5 else None)


def longest_run(days):
    best = cur = 0
    prev = None
    for x in sorted(days):
        cur = cur + 1 if prev is not None and (x - prev).days == 1 else 1
        best, prev = max(best, cur), x
    return best


import datetime as dt  # noqa: E402

rows = []
for name, mask in TARGETS.items():
    g = obs[mask & obs.d.notna()]
    tdays = set(g.d)
    monthly = 'monthly' in name or 'period' in name or 'survey' in name
    own_seasons = pd.Series([dry_season(x) for x in tdays]).dropna().value_counts()
    for fam in DRIVERS + ['core_set(tide,Q,WL,wind,pressure,rain)', 'core_plus_sea(salinity,total WL)', 'core_pre2015(Q,WL,wind,rain)']:
        have = FAMILY.get(fam, set())
        match = tdays & have
        lag = {x for x in match if all((x - dt.timedelta(days=i)) in have for i in range(1, LAG_DAYS + 1))}
        seasons = pd.Series([dry_season(x) for x in match]).dropna().value_counts()
        need = 3 if monthly else 30
        usable = int((seasons >= need).sum())
        rows.append(dict(target=name, driver=fam, target_records=len(g), target_days=len(tdays), target_dry_seasons=len(own_seasons), target_longest_run_days=longest_run(tdays), matched_days=len(match), matched_records=int(g.d.isin(match).sum()),
                         matched_months=len({(x.year, x.month) for x in match}), dry_seasons_with_data=len(seasons), dry_seasons_usable=usable,
                         usable_rule=f'>={need} matched target days in the Dec-May season', longest_consecutive_days=longest_run(match), lag14_ready_days=len(lag),
                         first_match=min(match).isoformat() if match else '', last_match=max(match).isoformat() if match else '', time_split_train_val_test=usable >= 3))
res = pd.DataFrame(rows)
res.to_csv(R5 / 'hydromet_overlap_matrix.csv', index=False, encoding='utf-8')

# ------------------------------------------------------------------ Son Doc at timestamp level (UTC+7 assumed for the GFZ record)
sd = obs[TARGETS['Son Doc 2h (GFZ)']]
ts = pd.to_datetime(sd.observation_date.astype(str) + ' ' + sd.observation_time_local.astype(str))
hourly = {'FES2022b astronomical tide (Cua Tieu cell)': fes_t, 'UHSLC Vung Tau observed sea level': u_t, 'Hull hourly discharge (any delta station)': hq_t}
sdr = [dict(driver=k, sondoc_timestamps=len(ts), matched_timestamps=int(ts.isin(v).sum()), matched_days=ts[ts.isin(v)].dt.date.nunique(),
            first=str(ts[ts.isin(v)].min())[:10], last=str(ts[ts.isin(v)].max())[:10]) for k, v in hourly.items()]
pd.DataFrame(sdr).to_csv(R5 / 'hydromet_sondoc_hourly_overlap.csv', index=False, encoding='utf-8')

pd.set_option('display.width', 250)
print(pd.DataFrame(src_rows)[['family', 'source', 'location', 'first', 'last', 'n_days', 'missing_day_share']].to_string(index=False, max_colwidth=44))
piv = res.pivot(index='target', columns='driver', values='matched_days')
print(piv[DRIVERS].to_string())
print(res[res.driver.str.startswith('core')][['target', 'driver', 'target_days', 'matched_days', 'dry_seasons_usable', 'longest_consecutive_days', 'lag14_ready_days', 'time_split_train_val_test']].to_string(index=False))
print(pd.DataFrame(sdr).to_string(index=False))
