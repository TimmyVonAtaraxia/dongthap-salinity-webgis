"""Hindcast the days that have no observation, with the saved replay-verified artifacts. No fitting.

Only target dates inside each artifact's own test window (never training days), so no fitted value is produced.
This is a retrospective reconstruction: exogenous inputs are today's files, not what was available on that day.
`selftest` checks that the feature rows equal the registered builder on observed days.
Output: data/derived/map_hindcast_v1/{values.csv.gz,manifest.json} (derived from restricted labels; staff only).
"""
import gzip
import hashlib
import io
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import joblib
import numpy as np
import pandas as pd
import global_forecast_audit as audit
import global_forecast_experiment as base
import global_coverage_experiment as cover
import global_supplement_experiment as supplement
from backend.services import station_research

DELIVERY = ROOT / 'outputs/integration_delivery_20261204'
DEST = ROOT / 'data/derived/map_hindcast_v1'
CONFIGS = ('M1', 'M2', 'M3', 'M5')


def rows_for(kind, targets, upstream, tides, coast, series, meta):
    """Same columns and rules as cover.build, for the given {station: [target days]}. y is not used."""
    rows = []
    for station, days in targets.items():
        s, m = series[station], meta[station]
        system, km = m['river_system'] or '', m['chainage_km']
        mouth, proxy = cover.mouth_of(station, system)
        spatial = system in cover.MOUTHS and km is not None
        for target in days:
            for h in base.HORIZONS:
                d = target - pd.Timedelta(days=h)
                has = d in s
                hist = [s.get(d - pd.Timedelta(days=k)) for k in range(7)]
                week = [v for v in hist if v is not None]
                doy = 2 * np.pi * target.dayofyear / 365.25
                near = {}
                for prefix, seaward in (('sea', True), ('land', False)):
                    found = base.neighbour(series, meta, station, system, d, seaward, frozenset()) if spatial else None
                    near.update({f'{prefix}_value': found[1] if found else 0.0, f'{prefix}_age': found[2] if found else 0,
                                 f'{prefix}_km': found[0] if found else 0.0, f'{prefix}_missing': int(found is None),
                                 f'{prefix}_diff': (found[1] - s[d]) if (found and has) else 0.0})
                rows.append(dict(**near, x_missing=int(not spatial), spatial=spatial, station_id=station, mouth=mouth, issue=d, target_date=target, h=h, has_y0=has,
                                 y0=s[d] if has else np.nan, y1=hist[1] if hist[1] is not None else 0.0,
                                 y1_missing=int(hist[1] is None), y2=hist[2] if hist[2] is not None else 0.0,
                                 y2_missing=int(hist[2] is None), mean7=float(np.mean(week)) if week else 0.0,
                                 count7=len(week), doy_sin=np.sin(doy), doy_cos=np.cos(doy),
                                 chainage=km if spatial else 0.0, sys_hamluong=int(system == 'HAM_LUONG')))
    f = pd.DataFrame(rows).join(upstream, on='issue')
    for c in base.T + base.C:
        f[c] = np.nan
    for mouth, (tide_key, node) in cover.MOUTHS.items():
        mask = f.mouth == mouth
        if not mask.any():
            continue
        source = next(k for k, (_, n) in base.MOUTH.items() if n == node)
        tide_day = f.loc[mask, 'target_date'] - (pd.Timedelta(days=1) if kind == 'morning' else pd.Timedelta(0))
        f.loc[mask, base.T] = tides[tide_key].reindex(tide_day)[base.T].to_numpy()
        f.loc[mask, base.C] = coast[source].reindex(f.loc[mask, 'issue'])[base.C].to_numpy()
    return f


def context(kind):
    snapshot = station_research.snapshot()
    table = audit.targets()
    table = table[table.target_type == kind]
    series = {u: dict(zip(g.date, g.value)) for u, g in table.groupby('station_id')}
    return series, {u: snapshot['stations'][u] for u in series}


def window(kind, series):
    last = max(max(s) for s in series.values())
    if kind == 'morning':                       # S1 test window only: issue 2024-04-01..05-31
        return pd.date_range('2024-04-08', '2024-05-31')
    return pd.date_range('2025-10-08', last)   # test targets from 2025-10-01; +7 days so issue dates are test too


def predict(artifact, frame, direct):
    x = frame[artifact['schema']].to_numpy(float)
    if artifact['scaler'] is not None:
        x = artifact['scaler'].transform(x)
    value = np.mean([net.predict(x) for net in artifact['models']], axis=0)
    if not direct:
        value = value + frame.y0.to_numpy()
    return np.clip(value, 0, None)


def prepare():
    base.OUT = DELIVERY / 'driver_cache'
    base.OUT.mkdir(parents=True, exist_ok=True)
    return base.drivers()


def selftest():
    upstream, tides, coast = prepare()
    for kind in ('h07', 'peak2'):
        series, meta = context(kind)
        registered = cover.build(kind)
        sample = registered[registered.target_date >= pd.Timestamp('2026-02-01')]
        targets = {u: sorted(set(g.target_date)) for u, g in sample.groupby('station_id')}
        mine = rows_for(kind, targets, upstream, tides, coast, series, meta)
        key = ['station_id', 'target_date', 'h']
        a, b = sample.set_index(key).sort_index(), mine.set_index(key).sort_index()
        assert a.index.equals(b.index), (kind, len(a), len(b))
        for config in CONFIGS:
            cols = [c for c in cover.CONFIGS[config] if c != 'h']
            mask = a[f'ok_{config}']
            assert np.allclose(a.loc[mask, cols].to_numpy(float), b.loc[mask, cols].to_numpy(float)), (kind, config)
        print(kind, 'feature rows match registered builder:', len(a))


def run():
    upstream, tides, coast = prepare()
    parts, used = [], {}
    for kind in ('h07', 'peak2', 'morning'):
        series, meta = context(kind)
        days = window(kind, series)
        missing = {u: [d for d in days if d not in series[u]] for u in series}
        frame = rows_for(kind, {u: v for u, v in missing.items() if v}, upstream, tides, coast, series, meta)
        variant = 'S1' if kind == 'morning' else 'all'
        for config in CONFIGS:
            for family in ('RF', 'MLP'):
                name = f'{kind}__{variant}__{config}__{family}'
                info = json.loads((DELIVERY / 'artifacts' / f'{name}.json').read_text(encoding='utf-8'))
                path = ROOT / info['artifact_file']
                if not info['replay_verified'] or hashlib.sha256(path.read_bytes()).hexdigest() != info['sha256']:
                    print('skip unverified', name)
                    continue
                artifact = joblib.load(path)
                ok = frame[artifact['schema']].notna().all(axis=1)
                if config != 'M5':
                    ok &= frame.has_y0
                rows = frame[ok]
                if not len(rows):
                    continue
                out = rows[['station_id', 'target_date', 'h']].copy()
                out['pred'] = np.round(predict(artifact, rows, config == 'M5'), 4)
                parts.append(out.assign(target_type=kind, config=config, model=family))
                used[name] = info['sha256']
                print(name, len(rows), rows.station_id.nunique(), flush=True)
    result = pd.concat(parts, ignore_index=True)
    result['target_date'] = result.target_date.dt.strftime('%Y-%m-%d')
    DEST.mkdir(parents=True, exist_ok=True)
    buffer = io.BytesIO()
    with gzip.GzipFile(fileobj=buffer, mode='wb', mtime=0) as stream:
        stream.write(result[['station_id', 'target_type', 'config', 'model', 'h', 'target_date', 'pred']]
                     .to_csv(index=False).encode())
    (DEST / 'values.csv.gz').write_bytes(buffer.getvalue())
    (DEST / 'manifest.json').write_text(json.dumps(dict(
        files={'values.csv.gz': hashlib.sha256(buffer.getvalue()).hexdigest()}, rows=len(result), artifacts=used,
        nature='Hindcast of days without observation inside each test window; not issued forecasts, not evaluated '
               'at those station-days.'), indent=1), encoding='utf-8')
    print('rows', len(result), 'stations', result.station_id.nunique())


def drivers():
    """Daily exogenous inputs exactly as the models receive them (issue-date rows), for display."""
    upstream, tides, coast = prepare()
    table = upstream.copy()
    for mouth, (tide_key, node) in cover.MOUTHS.items():
        source = next(k for k, (_, n) in base.MOUTH.items() if n == node)
        table = table.join(tides[tide_key].add_prefix(f'{mouth}:')).join(coast[source].add_prefix(f'{mouth}:'))
    table = table.dropna(how='all')
    records = {str(day.date()): {k: round(float(v), 4) for k, v in row.items() if np.isfinite(v)}
               for day, row in table.iterrows()}
    payload = gzip.compress(json.dumps(records, separators=(',', ':')).encode(), mtime=0)
    DEST.mkdir(parents=True, exist_ok=True)
    (DEST / 'drivers.json.gz').write_bytes(payload)
    (DEST / 'drivers_manifest.json').write_text(json.dumps(dict(
        files={'drivers.json.gz': hashlib.sha256(payload).hexdigest()}, days=len(records),
        configs=cover.CONFIGS), indent=1), encoding='utf-8')
    print('driver days', len(records), {k: len(v) for k, v in cover.CONFIGS.items()})
    print(cover.CONFIGS)


if __name__ == '__main__':
    {'selftest': selftest, 'run': run, 'drivers': drivers}[sys.argv[1]]()
