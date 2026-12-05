"""Retrospective reconstruction of the FES2022b astronomical tide, 1996-2016, at the SAME Ham Luong offshore cell used by the
locked 2015+ extraction (fes2022b_mouths), plus a Vung Tau cell for validation against the UHSLC gauge. Writes only into
data/staging/sondoc_research_20261204/ (ignored). FES is astronomical tide only: not total water level, not river stage at
Son Doc, never a salinity estimate. Locked FES/hydro assets are read, not modified.
"""
import hashlib
import json
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pyfes

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from scripts.experiment_fes_ec import ATLAS, CONFIG, MASK, choose_native_ocean_point  # noqa: E402

OUT = ROOT / 'data/staging/sondoc_research_20261204'
LOCKED = ROOT / 'data/external/fes2022b_mouths_20261129'
VUNG_TAU = (107.0716, 10.34)  # UHSLC 383B gauge vicinity, validation only


def predict(points, start, end):
    names = list(points)
    xs = np.array([points[n]['lon'] for n in names])
    ys = np.array([points[n]['lat'] for n in names])
    config = pyfes.config.load(CONFIG, bbox=(float(xs.min() - .2), float(ys.min() - .2), float(xs.max() + .2), float(ys.max() + .2)))
    out = []
    for year in range(start, end + 1):
        hours = pd.date_range(f'{year}-01-01', f'{year + 1}-01-01', freq='h', inclusive='left', tz='Asia/Ho_Chi_Minh')
        utc = hours.tz_convert('UTC').tz_localize(None).to_numpy(dtype='datetime64[s]')
        n = len(utc)
        tide, long_period, flags = pyfes.evaluate_tide(config.models['tide'], np.tile(utc, len(names)), np.repeat(xs, n), np.repeat(ys, n), settings=config.settings)
        if not np.isfinite(tide).all() or not np.isfinite(long_period).all() or not np.all(flags == 4):
            raise ValueError(f'non-native or missing FES values in {year}')
        v = tide + long_period
        out.append(pd.DataFrame({nm: v[i * n:(i + 1) * n] for i, nm in enumerate(names)}, index=hours.tz_localize(None)))
    return pd.concat(out)


def compare(a, b, label):
    """a = reference series, b = FES; both hourly naive UTC+7. Lag > 0 means b later than a."""
    j = pd.concat([a.rename('a'), b.rename('b')], axis=1).dropna()
    am, bm = j.a - j.a.mean(), j.b - j.b.mean()
    lags = {}
    for lag in range(-6, 7):
        s = pd.concat([am, b.shift(-lag).rename('s')], axis=1).dropna()
        lags[lag] = float(np.corrcoef(s.iloc[:, 0], s.s)[0, 1])
    best = max(lags, key=lags.get)
    return dict(comparison=label, n_hours=len(j), first=str(j.index.min())[:10], last=str(j.index.max())[:10], r_at_zero_lag=round(lags[0], 4), best_lag_h=best,
                r_at_best_lag=round(lags[best], 4), std_ratio_fes_over_ref=round(float(bm.std() / am.std()), 3), rmse_demeaned_cm=round(float(np.sqrt(((am - bm) ** 2).mean())), 1))


def main():
    manifest_locked = json.loads((LOCKED / 'manifest.json').read_text(encoding='utf-8'))
    ham = manifest_locked['grid_selection']['ham_luong']
    os.environ['FES_DATA'] = str(ATLAS.resolve())
    vt = choose_native_ocean_point(mask_path=MASK, mouth=VUNG_TAU)
    points = {'ham_luong': ham, 'vung_tau': vt}
    f = predict(points, 1996, 2016)
    # reproduction check against the locked 2015-2016 extraction at the same cell
    old = pd.read_csv(LOCKED / 'hourly_tide.csv', usecols=['station_id', 'observation_time', 'value'], encoding='utf-8-sig')
    old = old[old.station_id == 'FES_HAM_LUONG']
    old.index = pd.to_datetime(old.observation_time.str[:19])
    both = pd.concat([f.ham_luong, old.value], axis=1, join='inner').dropna()
    repro = dict(hours_compared=len(both), max_abs_difference_cm=float((both.ham_luong - both.value).abs().max()))
    checks = []
    u = pd.read_csv(ROOT / 'data/raw/tides/uhslc_vungtau_hourly_20261030/vungtau_383b_hourly.csv')
    u = u[u.sea_level_mm.notna()]
    u = pd.Series(u.sea_level_mm.to_numpy() / 10.0, index=pd.to_datetime(u.time_local.str[:19]))
    u = u[~u.index.duplicated()]
    checks.append(compare(u[u.index <= '2016-12-31 23:00'], f.vung_tau, 'UHSLC Vung Tau observed vs FES Vung Tau cell'))
    for yr in range(2008, 2017):
        s = u[str(yr):str(yr)]
        if len(s) > 2000:
            checks.append(compare(s, f.vung_tau, f'UHSLC vs FES Vung Tau, {yr}'))
    g = ROOT / 'data/raw/oceanography/gtsm_reanalysis_v3_mouths_20261202/extract'
    files = sorted(g.glob('total_water_level_hourly_2016*_v3.csv'))
    if files:
        d = pd.concat([pd.read_csv(p) for p in files])
        near = d.groupby('station')[['lon', 'lat']].first()
        sid = ((near.lon - ham['lon']) ** 2 + (near.lat - ham['lat']) ** 2).idxmin()
        s = d[d.station == sid]
        s = pd.Series(s.value_m.to_numpy() * 100, index=(pd.to_datetime(s.time_utc, utc=True) + pd.Timedelta(hours=7)).dt.tz_localize(None))
        checks.append(compare(s[~s.index.duplicated()].sort_index(), f.ham_luong, f'GTSM total water level (station {sid}) vs FES Ham Luong cell, 2016'))
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / 'fes_ham_luong_hourly_1996_2016.csv.gz'
    pd.DataFrame({'time_local_utc7': f.index, 'astronomical_tide_cm': f.ham_luong.to_numpy()}).to_csv(path, index=False)
    meta = dict(product='FES2022b ocean_tide_extrapolated (same config as locked extraction)', constituents_files=len(list(ATLAS.glob('*.nc'))), pyfes=pyfes.__version__,
                cell=ham, validation_cell_vung_tau=vt, time_convention='prediction evaluated in UTC, indexed UTC+7', unit='cm', frequency='hourly', rows=len(f),
                data_status='RETROSPECTIVE_RECONSTRUCTION; SIMULATED astronomical tide offshore; not total water level; not Son Doc river stage; atlas released after the period',
                reproduction_vs_locked_2015_2016=repro, validation=checks, sha256=hashlib.sha256(path.read_bytes()).hexdigest())
    (OUT / 'manifest.json').write_text(json.dumps(meta, indent=2), encoding='utf-8')
    print(json.dumps({k: meta[k] for k in ('cell', 'rows', 'reproduction_vs_locked_2015_2016', 'constituents_files')}, indent=1))
    print(pd.DataFrame(checks).to_string(index=False))


if __name__ == '__main__':
    main()
