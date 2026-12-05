"""Targeted ERA5 acquisition for the Son Doc study: 10 m wind and mean sea level pressure, hourly, 4 offshore nodes.

`download` asks the official CDS time-series product through cdsapi, which reads the owner's own CDS configuration;
this script never opens, prints or stores that file. If access or licence acceptance is missing, the run stops with the
service message. `derive` builds wind/pressure variables. ERA5 is reanalysis, not observation.
Output: data/staging/sondoc_research_20261204/era5/ (ignored by Git).
"""
import hashlib
import json
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'data/staging/sondoc_research_20261204/era5'
DATASET = 'reanalysis-era5-single-levels-timeseries'
REQUEST = {'variable': ['10m_u_component_of_wind', '10m_v_component_of_wind', 'mean_sea_level_pressure'],
           'area': [10.0, 106.75, 9.75, 107.0],  # N, W, S, E: four 0.25-degree nodes seaward of the Ham Luong mouth
           'date': '1995-10-01/2016-12-31', 'data_format': 'netcdf'}
RAW = OUT / 'era5_hamluong_hourly_19951001_20161231.zip'
PRIMARY = (10.0, 106.75)                      # chosen from geometry (nearest sea node to the mouth) before any use of salinity
SENSITIVITY = [(9.75, 106.75), (10.0, 107.0), (9.75, 107.0)]
SEAWARD_AZIMUTH = 117.0                       # deg from north; coast normal pointing to sea, from the land/sea mask (111-120)
AZIMUTH_SENSITIVITY = (97.0, 137.0)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def download():
    import cdsapi
    OUT.mkdir(parents=True, exist_ok=True)
    if RAW.exists():
        print('already downloaded', RAW.name, RAW.stat().st_size)
        return
    tmp = RAW.with_suffix('.part')
    cdsapi.Client(quiet=True, progress=False).retrieve(DATASET, REQUEST, str(tmp))
    tmp.replace(RAW)
    (OUT / 'request.json').write_text(json.dumps(dict(dataset=DATASET, request=REQUEST, retrieved_at_utc=datetime.now(timezone.utc).isoformat(),
                                                      file=RAW.name, bytes=RAW.stat().st_size, sha256=sha(RAW), licence='CC-BY-4.0',
                                                      doi='10.24381/1cf1ad76', status='REANALYSIS, retrospective'), indent=2), encoding='utf-8')
    print('downloaded', RAW.name, RAW.stat().st_size)


def wind_variables(u, v, seaward_azimuth):
    """u eastward, v northward (m/s). Onshore > 0 blows from sea to land; alongshore > 0 blows toward azimuth-90."""
    a = np.radians(seaward_azimuth)
    onshore = -(u * np.sin(a) + v * np.cos(a))
    t = np.radians(seaward_azimuth - 90.0)
    along = u * np.sin(t) + v * np.cos(t)
    return onshore, along


def load():
    import xarray as xr
    x = OUT / 'extracted'
    x.mkdir(exist_ok=True)
    if zipfile.is_zipfile(RAW):
        with zipfile.ZipFile(RAW) as z:
            for n in z.namelist():                     # flat names only: never follow paths from an archive
                (x / Path(n).name).write_bytes(z.read(n))
        files = sorted(x.glob('*.nc'))
    else:
        files = [RAW]
    sets = [xr.open_dataset(f, engine='netcdf4') for f in files]
    ds = xr.merge(sets, compat='override', join='outer')
    attrs = {n: dict(units=str(ds[n].attrs.get('units')), long_name=str(ds[n].attrs.get('long_name'))) for n in ds.data_vars}
    time_name = 'valid_time' if 'valid_time' in ds.coords else 'time'
    frame = ds[['u10', 'v10', 'msl']].to_dataframe().reset_index().rename(columns={time_name: 'time_utc', 'latitude': 'lat', 'longitude': 'lon'})
    meta = dict(variables=attrs, time_coordinate=time_name, time_encoding={k: str(v) for k, v in ds[time_name].encoding.items() if k in ('units', 'calendar')},
                latitudes=sorted(map(float, np.unique(ds.latitude.values))), longitudes=sorted(map(float, np.unique(ds.longitude.values))))
    for s in sets:
        s.close()
    return frame[['time_utc', 'lat', 'lon', 'u10', 'v10', 'msl']], meta


def derive():
    frame, meta = load()
    assert meta['variables']['u10']['units'] in ('m s**-1', 'm s-1') and meta['variables']['msl']['units'] == 'Pa', meta['variables']
    assert 'since' in meta['time_encoding'].get('units', ''), meta['time_encoding']      # CF time without offset: UTC
    expected = pd.date_range('1995-10-01', '2016-12-31 23:00', freq='h')
    nodes = []
    for (lat, lon), g in frame.groupby(['lat', 'lon']):
        g = g.drop_duplicates('time_utc').set_index('time_utc').sort_index()
        nodes.append(dict(lat=float(lat), lon=float(lon), hours=len(g), missing_hours=int(len(expected.difference(g.index))),
                          nan_u10=int(g.u10.isna().sum()), nan_v10=int(g.v10.isna().sum()), nan_msl=int(g.msl.isna().sum()),
                          msl_min_hpa=round(float(g.msl.min()) / 100, 1), msl_max_hpa=round(float(g.msl.max()) / 100, 1),
                          speed_max_ms=round(float(np.hypot(g.u10, g.v10).max()), 2),
                          role='PRIMARY' if (round(lat, 2), round(lon, 2)) == PRIMARY else 'SENSITIVITY'))
    g = frame[(frame.lat.round(2) == PRIMARY[0]) & (frame.lon.round(2) == PRIMARY[1])].drop_duplicates('time_utc').set_index('time_utc').sort_index()
    assert len(g), 'primary node not returned'
    g = g.reindex(expected)
    h = pd.DataFrame(index=expected + pd.Timedelta(hours=7))
    u, v = g.u10.to_numpy(), g.v10.to_numpy()
    h['u10_ms'], h['v10_ms'] = u, v
    h['wind_speed_ms'] = np.hypot(u, v)
    h['wind_from_deg'] = np.degrees(np.arctan2(-u, -v)) % 360            # meteorological: direction the wind comes FROM
    h['wind_onshore_ms'], h['wind_alongshore_ms'] = wind_variables(u, v, SEAWARD_AZIMUTH)
    for az in AZIMUTH_SENSITIVITY:
        h[f'wind_onshore_az{int(az)}_ms'] = wind_variables(u, v, az)[0]
    h['msl_hpa'] = g.msl.to_numpy() / 100
    for w in (24, 72, 120):                                              # trailing windows fixed before analysis
        for c in ('wind_onshore_ms', 'wind_alongshore_ms', 'msl_hpa'):
            h[f'{c}_mean{w}h'] = h[c].rolling(w, min_periods=w).mean()
    h['msl_change24h_hpa'] = h.msl_hpa - h.msl_hpa.shift(24)
    h['msl_std72h_hpa'] = h.msl_hpa.rolling(72, min_periods=72).std()
    # pressure anomaly: day-of-year and hour climatology from TRAINING YEARS ONLY (1996-2009), so test seasons add nothing
    train = h.loc['1996-01-01':'2009-12-31', 'msl_hpa']
    doy = train.groupby(train.index.dayofyear).mean()
    doy = pd.concat([doy, doy, doy]).rolling(31, center=True, min_periods=1).mean().iloc[len(doy):2 * len(doy)]
    hour = (train - train.index.dayofyear.map(doy).to_numpy()).groupby(train.index.hour).mean()
    h['msl_anomaly_hpa'] = h.msl_hpa - h.index.dayofyear.map(doy).to_numpy() - h.index.hour.map(hour).to_numpy()
    h.to_csv(OUT / 'era5_primary_hourly_features.csv.gz', index_label='time_local_utc7')
    daily = h.drop(columns=[c for c in h.columns if c.endswith('h') or c.endswith('h_hpa') or c == 'wind_from_deg']).resample('D').agg(['mean', 'count'])
    d = daily.xs('mean', axis=1, level=1).where(daily.xs('count', axis=1, level=1) == 24)
    d.to_csv(OUT / 'era5_primary_daily.csv', index_label='date_local')
    meta.update(dataset=DATASET, status='ERA5 REANALYSIS, not an observation', time='CDS timestamps are UTC; features indexed at UTC+7',
                primary_node=PRIMARY, sensitivity_nodes=SENSITIVITY, seaward_azimuth_deg=SEAWARD_AZIMUTH, nodes=nodes,
                feature_rows=len(h), daily_rows_complete=int(d.msl_hpa.notna().sum()))
    (OUT / 'metadata.json').write_text(json.dumps(meta, indent=2), encoding='utf-8')
    print(json.dumps({k: meta[k] for k in ('variables', 'time_encoding', 'latitudes', 'longitudes', 'feature_rows', 'daily_rows_complete')}, indent=1))
    print(pd.DataFrame(nodes).to_string(index=False))


def selftest():
    # coast normal due east: an easterly wind (u<0) blows onshore; a southerly wind (v>0) blows toward azimuth 0 = alongshore positive
    on, al = wind_variables(np.array([-5.0, 0.0]), np.array([0.0, 3.0]), 90.0)
    assert np.allclose(on, [5.0, 0.0]) and np.allclose(al, [0.0, 3.0]), (on, al)
    assert np.isclose(np.degrees(np.arctan2(5.0, 0.0)) % 360, 90.0)      # u=-5, v=0 comes FROM the east
    print('selftest ok')


if __name__ == '__main__':
    {'download': download, 'derive': derive, 'selftest': selftest}[sys.argv[1]]()
