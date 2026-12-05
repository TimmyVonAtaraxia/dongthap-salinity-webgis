"""Cached, checksum-verified loaders for the figure library."""
import json
from functools import lru_cache

import pandas as pd

from common import ROOT, verified

GTSM = 'oceanography/gtsm_reanalysis_v3_mouths_20261202'
HULL_WL = 'hydrology/hull_vmd_waterlevel_2016_2018_20261202'
HULL_Q = 'hydrology/hull_vmd_discharge_2001_2018_20261202'


@lru_cache(maxsize=None)
def gtsm(var, year):
    frames = []
    for m in range(1, 13):
        p = verified(GTSM, f'extract/{var}_hourly_{year}{m:02d}_v3.csv')
        d = pd.read_csv(p, dtype={'station': str})
        d['t'] = pd.to_datetime(d.time_utc, utc=True).dt.tz_localize(None)
        frames.append(d)
    d = pd.concat(frames)
    return d.pivot(index='t', columns='station', values='value_m').sort_index()


def gtsm_tide(year):
    return gtsm('total_water_level', year) - gtsm('storm_surge_residual', year)


@lru_cache(maxsize=1)
def fes():
    p = verified('fes2022b_mouths_20261129', 'hourly_tide.csv', base=ROOT / 'data/external')
    d = pd.read_csv(p, usecols=['station_id', 'observation_time', 'value'], encoding='utf-8-sig')
    d['t'] = pd.to_datetime(d.observation_time, utc=True).dt.tz_localize(None)
    return d.pivot(index='t', columns='station_id', values='value').div(100).sort_index()


@lru_cache(maxsize=1)
def hull_wl():
    p = verified(HULL_WL, 'derived/waterlevel_long.csv.gz')
    d = pd.read_csv(p, compression='gzip', parse_dates=['time_local_naive'])
    d['t'] = d.time_local_naive.dt.round('min')
    return d.drop_duplicates(['station', 't']).pivot(index='t', columns='station', values='wl_m').sort_index()


def hull_shift(frame, hours):
    f = frame.copy()
    f.index = f.index - pd.Timedelta(hours=hours)
    return f


@lru_cache(maxsize=1)
def hull_q():
    p = verified(HULL_Q, 'derived/discharge_long_flagged.csv.gz')
    d = pd.read_csv(p, compression='gzip', parse_dates=['t'], low_memory=False)
    d = d[~d.qflags.fillna('').str.contains('PADDING|EXTRA_ROW|DUPLICATE_TIMESTAMP')].drop_duplicates(['station', 't'])
    return d[d.t.dt.year.isin([2016, 2018])].pivot(index='t', columns='station', values='q_m3s').sort_index()


def demean(s):
    return s - s.mean()


def gtsm_points():
    return pd.read_csv(verified(GTSM, 'provenance/gtsm_points.csv'), dtype={'station': str})


def routes():
    d = json.loads((ROOT / 'data/spatial/river_network/routes_v1/routes.geojson').read_text(encoding='utf-8'))
    return {f['properties']['route_id']: f for f in d['features']}


def network_lines():
    d = json.loads((ROOT / 'data/spatial/river_network/routes_v1/network_lines.geojson').read_text(encoding='utf-8'))
    return d['features']
