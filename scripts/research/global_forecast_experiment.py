"""Multi-station D+1/D+3/D+7 study, exactly as registered in docs/research/global_multistation_protocol_2026-12-04.md.

Independent research: reads files only, writes only outputs/monthly_research/global_multistation_20261204/.
Usage: python global_forecast_experiment.py {features|selftest|run}
"""
import functools
import glob
import hashlib
import json
import sys
import warnings
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
OUT = ROOT / 'outputs/monthly_research/global_multistation_20261204'
PROTOCOL = ROOT / 'docs/research/global_multistation_protocol_2026-12-04.md'
HORIZONS = (1, 3, 7)
TYPES = ('h07', 'peak2')
TEST_FROM, SONDOC_TRAIN_END = pd.Timestamp('2025-10-01'), pd.Timestamp('2009-12-31')
SEEDS = (11, 23, 37, 53, 71)
MOUTH = {'CUA_TIEU_SONG_TIEN': ('FES_CUA_TIEU', (10.25, 106.75)), 'HAM_LUONG': ('FES_HAM_LUONG', (10.0, 106.75))}
THRESHOLD = 4.0

H = ['y0', 'y1', 'y1_missing', 'y2', 'y2_missing', 'mean7', 'count7']
D = ['doy_sin', 'doy_cos', 'h']
T = ['tide_range', 'tide_max']
Q = ['q1', 'q7', 'q30']
W = ['wl1', 'wl7']
M = ['rain1', 'rain7']
C = ['onshore1', 'along1', 'msl1', 'onshore3', 'along3', 'msl3']
X = ['chainage', 'sys_hamluong']
N_BASE = ['sea_value', 'sea_age', 'sea_km', 'sea_missing', 'land_value', 'land_age', 'land_km', 'land_missing']
N = N_BASE + ['sea_diff', 'land_diff']
CONFIGS = {'G1': H + D, 'G2': H + D + T, 'G3': H + D + Q + W, 'G4': H + D + C, 'G5': H + D + T + Q + W + M + C,
           'G6': H + D + T + Q + W + M + C + X, 'G7': H + D + T + Q + W + M + C + X + N, 'G8': D + T + Q + W + M + C + X + N_BASE}


# ------------------------------------------------------------------ drivers
def daily_csv(patterns, value='value'):
    parts = []
    for pattern in patterns:
        for f in sorted(glob.glob(str(ROOT / pattern))):
            if f.endswith('_daily.csv'):
                continue
            d = pd.read_csv(f, usecols=['observed_at', value])
            parts.append(pd.Series(d[value].to_numpy(float), index=pd.to_datetime(d.observed_at.astype(str).str[:10])))
    s = pd.concat(parts)
    return s.groupby(level=0).mean().sort_index()


@functools.lru_cache(maxsize=1)
def drivers():
    q = daily_csv(['data/external/mrc_kratie_discharge_20261029/*Calculated daily discharge*.csv'])
    wl = daily_csv([f'{d}/019803_Water_Level_Manual_*.csv' for d in ('data/raw/hydrology/tien_manual_long_20261029', 'data/raw/hydrology/tien_manual_history_20261029',
                                                                      'data/external/tien_manual_2024_2026_20261029')])
    om = pd.read_csv(ROOT / 'data/raw/meteorology/openmeteo/openmeteo_all_stations_daily.csv', encoding='utf-8-sig', parse_dates=['date'])
    rain = om[om.station == 'MyTho'].set_index('date').precipitation_sum
    # tide: locked mouth extraction 2015-2027, plus the 1996-2016 reconstruction at the same Ham Luong cell
    f = pd.read_csv(ROOT / 'data/external/fes2022b_mouths_20261129/hourly_tide.csv', usecols=['station_id', 'observation_time', 'value'], encoding='utf-8-sig')
    f['t'] = pd.to_datetime(f.observation_time.str[:19])
    tide = {k: g.set_index('t').value for k, g in f.groupby('station_id')}
    old = pd.read_csv(ROOT / 'data/staging/sondoc_research_20261204/fes_ham_luong_hourly_1996_2016.csv.gz', parse_dates=['time_local_utc7']).set_index('time_local_utc7').astronomical_tide_cm
    tide['FES_HAM_LUONG'] = pd.concat([old[old.index < '2015-01-01'], tide['FES_HAM_LUONG']])
    tides = {}
    for key, s in tide.items():
        day = s.resample('D')
        tides[key] = pd.DataFrame({'tide_range': day.max() - day.min(), 'tide_max': day.max()})
    # ERA5 coastal nodes: Son Doc extraction (1996-2016) and the earlier area extraction (2015-2026)
    import xarray as xr
    sources = [next((ROOT / 'data/staging/sondoc_research_20261204/era5/extracted').glob('*.nc'))]
    cache = OUT / 'era5_area'
    cache.mkdir(parents=True, exist_ok=True)
    import zipfile
    with zipfile.ZipFile(ROOT / 'data/raw/meteorology/era5_hourly_cuatieu_20261129/era5_area_hourly_series.zip') as z:
        for name in z.namelist():
            (cache / Path(name).name).write_bytes(z.read(name))
    sources += sorted(cache.glob('*.nc'))
    coast = {}
    sets = [xr.open_dataset(p, engine='netcdf4') for p in sources]
    for system, (_, (lat, lon)) in MOUTH.items():
        parts = []
        for ds in sets:
            if np.isclose(ds.latitude.values, lat).any() and np.isclose(ds.longitude.values, lon).any():
                p = ds.sel(latitude=lat, longitude=lon, method='nearest')[['u10', 'v10', 'msl']].to_dataframe()[['u10', 'v10', 'msl']]
                p.index = p.index + pd.Timedelta(hours=7)
                parts.append(p)
        h = pd.concat(parts)
        h = h[~h.index.duplicated()].sort_index()
        a = np.radians(117.0)
        along = np.radians(27.0)
        frame = pd.DataFrame({'onshore': -(h.u10 * np.sin(a) + h.v10 * np.cos(a)), 'along': h.u10 * np.sin(along) + h.v10 * np.cos(along), 'msl': h.msl / 100})
        day = frame.resample('D')
        coast[system] = day.mean()[day.count() >= 20]
    for ds in sets:
        ds.close()
    full = pd.date_range('1995-10-01', '2026-12-31')
    q, wl, rain = (x.reindex(full) for x in (q, wl, rain))
    upstream = pd.DataFrame({'q1': q.shift(1), 'q7': q.shift(1).rolling(7, min_periods=5).mean(), 'q30': q.shift(1).rolling(30, min_periods=20).mean(),
                             'wl1': wl.shift(1), 'wl7': wl.shift(1).rolling(7, min_periods=5).mean(), 'rain1': rain.shift(1), 'rain7': rain.shift(1).rolling(7, min_periods=7).sum()}, index=full)
    local = {}
    for system, frame in coast.items():
        f2 = frame.reindex(full)
        prev = f2.shift(1)
        three = f2.shift(1).rolling(3, min_periods=3).mean()
        local[system] = pd.DataFrame({'onshore1': prev.onshore, 'along1': prev.along, 'msl1': prev.msl, 'onshore3': three.onshore, 'along3': three.along, 'msl3': three.msl}, index=full)
    return upstream, tides, local


# ------------------------------------------------------------------ samples
def neighbour(series_by_station, meta, station, system, d, seaward, exclude):
    """Nearest station of the same river system on the sea side (smaller chainage) or the land side with an observation in (d-3, d]."""
    x0 = meta[station]['chainage_km']
    best = None
    for other, s in series_by_station.items():
        m = meta[other]
        if other == station or other in exclude or m['river_system'] != system or m['chainage_km'] is None:
            continue
        gap = (x0 - m['chainage_km']) if seaward else (m['chainage_km'] - x0)
        if gap <= 0.5 or (best is not None and gap >= best[0]):
            continue
        for age in range(0, 4):
            value = s.get(d - pd.Timedelta(days=age))
            if value is not None:
                best = (gap, value, age)
                break
    return best


def build(target_type, exclude=frozenset()):
    """All samples of one target type. Stations in `exclude` never provide neighbour information (leave-station-out)."""
    import global_forecast_audit as audit
    from backend.services import station_research as research
    data = research.snapshot()
    t = audit.targets()
    t = t[t.target_type == target_type]
    series = {u: dict(zip(g.date, g.value)) for u, g in t.groupby('station_id')}
    meta = {u: data['stations'][u] for u in series}
    upstream, tides, coast = drivers()
    rows = []
    for station, s in series.items():
        m = meta[station]
        system = m['river_system']
        if system not in MOUTH or m['chainage_km'] is None:
            continue                                                     # no matched sea condition
        for d in sorted(s):
            hist = [s.get(d - pd.Timedelta(days=k)) for k in range(7)]
            week = [v for v in hist if v is not None]
            sea = neighbour(series, meta, station, system, d, True, exclude)
            land = neighbour(series, meta, station, system, d, False, exclude)
            base = dict(station_id=station, system=system, issue=d, y0=s[d], y1=hist[1] if hist[1] is not None else 0.0, y1_missing=int(hist[1] is None),
                        y2=hist[2] if hist[2] is not None else 0.0, y2_missing=int(hist[2] is None), mean7=float(np.mean(week)), count7=len(week),
                        chainage=m['chainage_km'], sys_hamluong=int(system == 'HAM_LUONG'))
            for prefix, found in (('sea', sea), ('land', land)):
                base.update({f'{prefix}_value': found[1] if found else 0.0, f'{prefix}_age': found[2] if found else 0, f'{prefix}_km': found[0] if found else 0.0,
                             f'{prefix}_missing': int(found is None), f'{prefix}_diff': (found[1] - s[d]) if found else 0.0})
            for h in HORIZONS:
                target = d + pd.Timedelta(days=h)
                if target not in s:
                    continue
                doy = 2 * np.pi * target.dayofyear / 365.25
                rows.append(dict(base, h=h, target_date=target, y=s[target], doy_sin=np.sin(doy), doy_cos=np.cos(doy)))
    f = pd.DataFrame(rows)
    f = f.join(upstream, on='issue')
    f['tide_range'] = np.nan
    f['tide_max'] = np.nan
    for c in C:
        f[c] = np.nan
    for system, (tide_key, _) in MOUTH.items():
        mask = f.system == system
        f.loc[mask, ['tide_range', 'tide_max']] = tides[tide_key].reindex(f.loc[mask, 'target_date']).to_numpy()
        f.loc[mask, C] = coast[system].reindex(f.loc[mask, 'issue'])[C].to_numpy()
    before = len(f)
    f = f.dropna(subset=Q + W + M + T + C).reset_index(drop=True)
    f.attrs['dropped_missing_drivers'] = before - len(f)
    return f


def is_train(f):
    sondoc = f.station_id == 'SONDOC'
    return np.where(sondoc, f.target_date <= SONDOC_TRAIN_END, (f.target_date < TEST_FROM) & (f.target_date >= pd.Timestamp('2020-01-01')))


def is_test(f):
    return (f.station_id != 'SONDOC') & (f.target_date >= TEST_FROM)


def weights(train):
    n = train.groupby(['station_id', 'h']).y.transform('size')
    w = 1.0 / n
    return (w / w.mean()).to_numpy()


# ------------------------------------------------------------------ models
def fit_predict(model, train, test, columns, direct, weighted=True):
    from sklearn.ensemble import RandomForestRegressor
    from sklearn.neural_network import MLPRegressor
    from sklearn.preprocessing import StandardScaler
    target = train.y.to_numpy() if direct else (train.y - train.y0).to_numpy()
    w = weights(train) if weighted else np.ones(len(train))
    if model == 'RF':
        rf = RandomForestRegressor(n_estimators=500, max_depth=10, min_samples_leaf=5, max_features=1 / 3, random_state=42, n_jobs=-1)
        rf.fit(train[columns].to_numpy(float), target, sample_weight=w)
        out = rf.predict(test[columns].to_numpy(float))
    else:
        scaler = StandardScaler().fit(train[columns].to_numpy(float))
        a, b = scaler.transform(train[columns].to_numpy(float)), scaler.transform(test[columns].to_numpy(float))
        preds = []
        for seed in SEEDS:
            rows = np.random.default_rng(seed).choice(len(a), size=len(a), p=w / w.sum()) if weighted else np.arange(len(a))
            net = MLPRegressor(hidden_layer_sizes=(16, 8), alpha=0.01, max_iter=250, random_state=seed)
            with warnings.catch_warnings():
                warnings.simplefilter('ignore')
                net.fit(a[rows], target[rows])
            preds.append(net.predict(b))
        out = np.mean(preds, axis=0)
    if not direct:
        out = out + test.y0.to_numpy()
    return np.clip(out, 0, None)


def climatology(train, test):
    by_station = train.groupby(['station_id', train.target_date.dt.month]).y.mean()
    pooled = train.groupby(train.target_date.dt.month).y.mean()
    values = []
    for r in test.itertuples():
        key = (r.station_id, r.target_date.month)
        values.append(by_station[key] if key in by_station.index else pooled.get(r.target_date.month, train.y.mean()))
    return np.array(values)


KEEP = ['station_id', 'system', 'issue', 'target_date', 'h', 'y', 'y0']


def record(store, frame, pred, **tags):
    part = frame[KEEP].copy()
    part['pred'] = pred
    for k, v in tags.items():
        part[k] = v
    store.append(part)


def checkpoint(name, test, predict, tags):
    """Predictions of one fitted unit (all horizons). A finished unit is reused, never recomputed or overwritten."""
    folder = OUT / 'checkpoints' / tags['target_type']
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f'{name}.csv.gz'
    if path.exists():
        return pd.read_csv(path, parse_dates=['issue', 'target_date'])
    part = test[KEEP].copy()
    part['pred'] = predict()
    for k, v in tags.items():
        part[k] = v
    tmp = path.with_suffix('.tmp')
    part.to_csv(tmp, index=False, compression='gzip')
    tmp.replace(path)
    with (folder / 'manifest.jsonl').open('a', encoding='utf-8') as stream:
        stream.write(json.dumps(dict(unit=name, rows=len(part), sha256=hashlib.sha256(path.read_bytes()).hexdigest(), finished=str(pd.Timestamp.now()),
                                     protocol_sha256=(OUT / 'protocol.sha256').read_text().split()[0])) + chr(10))
    return part


def run():
    registered = (OUT / 'protocol.sha256').read_text().split()[0]
    assert hashlib.sha256(PROTOCOL.read_bytes()).hexdigest() == registered, 'protocol changed after registration'
    import global_forecast_audit as audit
    table = audit.targets()
    audit.targets = lambda: table                                             # read once; identical for every build
    for kind in (sys.argv[2:] or TYPES):
        store, counts = [], []
        f = build(kind)
        train, test = f[is_train(f)], f[is_test(f)]
        counts.append(dict(target_type=kind, samples=len(f), dropped_missing_drivers=f.attrs['dropped_missing_drivers'], train=len(train), test=len(test),
                           train_stations=train.station_id.nunique(), test_stations=test.station_id.nunique()))
        for (st, h), g in f.assign(split=np.where(is_train(f), 'train', np.where(is_test(f), 'test', 'unused'))).groupby(['station_id', 'h']):
            counts.append(dict(target_type=kind, station_id=st, h=h, train=int((g.split == 'train').sum()), test=int((g.split == 'test').sum())))
        def unit(name, frame, predict, **tags):
            store.append(checkpoint(name, frame, predict, dict(tags, target_type=kind)))

        unit('temporal__G0', test, lambda: test.y0.to_numpy(), config='G0', model='persistence', experiment='temporal')
        unit('temporal__G0c', test, lambda: climatology(train, test), config='G0c', model='climatology', experiment='temporal')
        for config, columns in CONFIGS.items():
            for model in ('RF', 'MLP'):
                unit(f'temporal__{config}__{model}', test, lambda: fit_predict(model, train, test, columns, config == 'G8'), config=config, model=model, experiment='temporal')
        for config in ('G7', 'G8'):                                           # sensitivity without weighting
            for model in ('RF', 'MLP'):
                unit(f'unweighted__{config}__{model}', test, lambda: fit_predict(model, train, test, CONFIGS[config], config == 'G8', weighted=False),
                     config=config, model=model, experiment='temporal_unweighted')
        for station, own_test in test.groupby('station_id'):                   # local models
            own = train[train.station_id == station]
            if len(own) < 60:
                continue
            for config in ('G5', 'G7'):
                for model in ('RF', 'MLP'):
                    unit(f'local__{station}__{config}__{model}', own_test, lambda: fit_predict(model, own, own_test, CONFIGS[config], False), config=config, model=model, experiment='local')
        print(kind, 'temporal and local done', flush=True)
        for station in sorted(test.station_id.unique()):                       # leave one station out
            cache = {}

            def parts():
                if not cache:
                    g = build(kind, exclude=frozenset({station}))
                    cache['others'] = g[is_train(g) & (g.station_id != station)]
                    cache['held'] = g[is_test(g) & (g.station_id == station)]
                    key = ['station_id', 'issue', 'h']
                    assert cache['held'][key].reset_index(drop=True).equals(test[test.station_id == station][key].reset_index(drop=True))
                return cache['others'], cache['held']

            held = test[test.station_id == station]                            # same rows; neighbour inputs rebuilt without the station
            unit(f'loso__{station}__G0c', held, lambda: climatology(*parts()), config='G0c', model='climatology', experiment='loso')
            for config in ('G7', 'G8'):
                for model in ('RF', 'MLP'):
                    unit(f'loso__{station}__{config}__{model}', held, lambda: fit_predict(model, parts()[0], parts()[1], CONFIGS[config], config == 'G8'), config=config, model=model, experiment='loso')
            print(kind, 'loso', station, len(held), flush=True)
        # leave one branch out
        tien = f.system == 'CUA_TIEU_SONG_TIEN'
        splits = [('lobo_train_tien_test_hamluong', train[train.system == 'CUA_TIEU_SONG_TIEN'],
                   f[(f.station_id == 'SONDOC') & f.target_date.between('2010-01-01', '2012-12-31')]),
                  ('lobo_train_hamluong_test_tien', train[train.system == 'HAM_LUONG'], test[test.system == 'CUA_TIEU_SONG_TIEN'])]
        for name, tr, te in splits:
            if len(tr) < 60 or len(te) < 30:
                continue
            unit(f'{name}__G0', te, lambda: te.y0.to_numpy(), config='G0', model='persistence', experiment=name)
            for config in ('G5', 'G8'):
                for model in ('RF', 'MLP'):
                    unit(f'{name}__{config}__{model}', te, lambda: fit_predict(model, tr, te, CONFIGS[config], config == 'G8'), config=config, model=model, experiment=name)
        del tien
        p = pd.concat(store, ignore_index=True)
        p.to_csv(OUT / f'predictions_{kind}.csv.gz', index=False)
        pd.DataFrame(counts).to_csv(OUT / f'sample_counts_{kind}.csv', index=False)
        (OUT / f'run_manifest_{kind}.json').write_text(json.dumps(dict(protocol_sha256=registered, script_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                                                                       predictions=len(p), finished=str(pd.Timestamp.now())), indent=2), encoding='utf-8')
        print(kind, 'saved', len(p), flush=True)


def features():
    for kind in TYPES:
        f = build(kind)
        f.to_csv(OUT / f'features_{kind}.csv.gz', index=False)
        print(kind, len(f), 'dropped', f.attrs['dropped_missing_drivers'], 'train', int(is_train(f).sum()), 'test', int(is_test(f).sum()),
              'stations', f.station_id.nunique(), 'test stations', f[is_test(f)].station_id.nunique())


def selftest():
    """No input of a sample may use anything after its issue date (tide of the target day excepted: astronomical)."""
    import global_forecast_audit as audit
    real = audit.targets
    base = build('h07')
    cut = pd.Timestamp('2026-02-15')
    audit.targets = lambda: real().assign(value=lambda t: np.where(t.date > cut, t.value + 100.0, t.value))
    changed = build('h07')
    audit.targets = real
    key = ['station_id', 'issue', 'h']
    a = base[base.issue <= cut].set_index(key).sort_index()
    b = changed[changed.issue <= cut].set_index(key).sort_index()
    inputs = [c for c in CONFIGS['G7'] + CONFIGS['G8'] if c != 'h']
    assert a.index.equals(b.index)
    assert np.allclose(a[inputs].to_numpy(float), b[inputs].to_numpy(float)), 'an input changed when only the future changed'
    held = build('h07', exclude=frozenset({'VAM_GIONG'}))
    assert len(held) == len(base)
    print('selftest ok: no future observation reaches any input;', len(a), 'rows checked')


if __name__ == '__main__':
    OUT.mkdir(parents=True, exist_ok=True)
    {'features': features, 'selftest': selftest, 'run': run}[sys.argv[1]]()
