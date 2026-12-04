"""Coverage-expansion experiment M1-M5, as registered in docs/research/global_coverage_protocol_2026-12-04.md.

Each configuration is fitted on every row it can serve; the common set is the M4-eligible test rows.
Training variants: all (registered main), commontrain (training restricted to M4-eligible rows) and, for h07,
Son Doc comparison sondoc_none / sondoc_only (all = bulletins plus Son Doc 1996-2009).
Usage: python global_coverage_experiment.py {selftest|run} [h07 peak2]
Writes only outputs/monthly_research/global_multistation_20261204/.
"""
import hashlib
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import global_forecast_audit as audit  # noqa: E402
import global_forecast_experiment as base  # noqa: E402
from backend.services import station_research as research  # noqa: E402

OUT = base.OUT
PROTOCOL = ROOT / 'docs/research/global_coverage_protocol_2026-12-04.md'
H, D, T, Q, W, M, C, X, N_BASE, N, HORIZONS = base.H, base.D, base.T, base.Q, base.W, base.M, base.C, base.X, base.N_BASE, base.N, base.HORIZONS
CONFIGS = {'M1': H + D, 'M2': H + D + T + Q + W, 'M3': H + D + T + Q + W + M + C, 'M4': H + D + T + Q + W + M + C + X + N,
           'M5': D + T + Q + W + M + C + X + ['x_missing'] + N_BASE}
# sea mouth per river system, fixed in the protocol; (FES point, ERA5 node)
MOUTHS = {'CUA_TIEU_SONG_TIEN': ('FES_CUA_TIEU', (10.25, 106.75)), 'HAM_LUONG': ('FES_HAM_LUONG', (10.0, 106.75)), 'CUA_DAI': ('FES_CUA_DAI', (10.25, 106.75))}
PROXY = 'CUA_TIEU_SONG_TIEN'                      # regional proxy for Tien Giang bulletin stations with unknown river system
KEEP = ['station_id', 'system', 'mouth', 'proxy', 'has_y0', 'm4', 'issue', 'target_date', 'h', 'y', 'y0']


def mouth_of(station, system):
    """(assigned mouth, is regional proxy). Other river systems get nothing."""
    if system in MOUTHS:
        return system, False
    if not system and station != 'SONDOC':
        return PROXY, True
    return '', False


def build(kind):
    """Every station x observed target day x horizon. y(d) may be missing (has_y0 = False): only M5 can serve such rows."""
    data = research.snapshot()
    t = audit.targets()
    t = t[t.target_type == kind]
    series = {u: dict(zip(g.date, g.value)) for u, g in t.groupby('station_id')}
    meta = {u: data['stations'][u] for u in series}
    upstream, tides, coast = base.drivers()
    rows = []
    for station, s in series.items():
        m = meta[station]
        system, km = m['river_system'] or '', m['chainage_km']
        mouth, proxy = mouth_of(station, system)
        spatial = system in MOUTHS and km is not None
        for target in sorted(s):
            for h in HORIZONS:
                d = target - pd.Timedelta(days=h)
                has = d in s
                hist = [s.get(d - pd.Timedelta(days=k)) for k in range(7)]
                week = [v for v in hist if v is not None]
                sea = base.neighbour(series, meta, station, system, d, True, frozenset()) if spatial else None
                land = base.neighbour(series, meta, station, system, d, False, frozenset()) if spatial else None
                doy = 2 * np.pi * target.dayofyear / 365.25
                row = dict(station_id=station, system=system, mouth=mouth, proxy=proxy, has_y0=has, issue=d, target_date=target, h=h, y=s[target],
                           y0=s[d] if has else np.nan, y1=hist[1] if hist[1] is not None else 0.0, y1_missing=int(hist[1] is None),
                           y2=hist[2] if hist[2] is not None else 0.0, y2_missing=int(hist[2] is None), mean7=float(np.mean(week)) if week else 0.0,
                           count7=len(week), doy_sin=np.sin(doy), doy_cos=np.cos(doy), chainage=km if spatial else 0.0,
                           sys_hamluong=int(system == 'HAM_LUONG'), x_missing=int(not spatial), spatial=spatial)
                for prefix, found in (('sea', sea), ('land', land)):
                    row.update({f'{prefix}_value': found[1] if found else 0.0, f'{prefix}_age': found[2] if found else 0, f'{prefix}_km': found[0] if found else 0.0,
                                f'{prefix}_missing': int(found is None), f'{prefix}_diff': (found[1] - s[d]) if (found and has) else 0.0})
                rows.append(row)
    f = pd.DataFrame(rows).join(upstream, on='issue')
    for c in T + C:
        f[c] = np.nan
    # Cua Dai has no entry in base.MOUTH; its protocol ERA5 node equals the Cua Tieu node
    for mouth, (tide_key, node) in MOUTHS.items():
        mask = f.mouth == mouth
        source = next(k for k, (_, n) in base.MOUTH.items() if n == node)
        f.loc[mask, T] = tides[tide_key].reindex(f.loc[mask, 'target_date'])[T].to_numpy()
        f.loc[mask, C] = coast[source].reindex(f.loc[mask, 'issue'])[C].to_numpy()
    f['ok_M1'] = f.has_y0
    f['ok_M2'] = f.has_y0 & f[T + Q + W].notna().all(axis=1)
    f['ok_M3'] = f.ok_M2 & f[M + C].notna().all(axis=1)
    f['ok_M4'] = f.ok_M3 & f.spatial
    f['ok_M5'] = f[T + Q + W + M + C].notna().all(axis=1)
    f['m4'] = f.ok_M4
    return f


def splits(f, kind):
    train, test = f[base.is_train(f)], f[base.is_test(f)]
    variants = {'all': train, 'commontrain': train[train.m4]}
    if kind == 'h07':
        variants['sondoc_none'] = train[train.station_id != 'SONDOC']
        variants['sondoc_only'] = train[train.station_id == 'SONDOC']
    return variants, test


def checkpoint(kind, name, rows, predict, registered, **tags):
    folder = OUT / 'coverage_checkpoints' / kind
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f'{name}.csv.gz'
    if path.exists():
        return
    part = rows[KEEP].copy()
    part['pred'] = predict()
    for k, v in tags.items():
        part[k] = v
    tmp = path.with_suffix('.tmp')
    part.to_csv(tmp, index=False, compression='gzip')
    tmp.replace(path)
    with (folder / 'manifest.jsonl').open('a', encoding='utf-8') as stream:
        stream.write(json.dumps(dict(unit=name, rows=len(part), sha256=hashlib.sha256(path.read_bytes()).hexdigest(), finished=str(pd.Timestamp.now()),
                                     protocol_sha256=registered)) + chr(10))
    print(kind, name, len(part), flush=True)


def run():
    registered = (OUT / 'coverage_protocol.sha256').read_text().split()[0]
    assert hashlib.sha256(PROTOCOL.read_bytes()).hexdigest() == registered, 'protocol changed after registration'
    table = audit.targets()
    audit.targets = lambda: table
    for kind in (sys.argv[2:] or base.TYPES):
        f = build(kind)
        variants, test = splits(f, kind)
        counts = []
        for config in CONFIGS:
            ok = f'ok_{config}'
            served = test[test[ok]]
            for variant, train in variants.items():
                tr = train[train[ok]]
                counts.append(dict(target_type=kind, config=config, variant=variant, train=len(tr), test=len(served), common=int(served.m4.sum()),
                                   train_stations=tr.station_id.nunique(), test_stations=served.station_id.nunique()))
                if len(tr) < 60 or not len(served):
                    continue
                for model in ('RF', 'MLP'):
                    checkpoint(kind, f'{variant}__{config}__{model}', served, lambda: base.fit_predict(model, tr, served, CONFIGS[config], config == 'M5'),
                               registered, target_type=kind, config=config, model=model, variant=variant)
        # baselines over every test row; persistence is undefined without y(d)
        checkpoint(kind, 'all__G0__persistence', test, lambda: test.y0.to_numpy(), registered, target_type=kind, config='G0', model='persistence', variant='all')
        for variant, train in variants.items():
            tr = train[train.has_y0]
            checkpoint(kind, f'{variant}__G0c__climatology', test, lambda: base.climatology(tr, test), registered, target_type=kind, config='G0c', model='climatology', variant=variant)
        pd.DataFrame(counts).to_csv(OUT / f'coverage_counts_{kind}.csv', index=False)
        flags = ['station_id', 'system', 'mouth', 'proxy', 'h']
        coverage = f.assign(split=np.where(base.is_train(f), 'train', np.where(base.is_test(f), 'test', 'unused')))
        coverage.groupby(flags + ['split'], dropna=False)[[f'ok_{c}' for c in CONFIGS]].sum().reset_index().to_csv(OUT / f'coverage_station_rows_{kind}.csv', index=False)
        (OUT / f'coverage_manifest_{kind}.json').write_text(json.dumps(dict(protocol_sha256=registered, script_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                                                                            finished=str(pd.Timestamp.now())), indent=2), encoding='utf-8')
        print(kind, 'done', flush=True)


def selftest():
    """Inputs never see anything after the issue date; M4 rows equal the rows of the registered v1 experiment."""
    real = audit.targets
    for kind in base.TYPES:
        a = build(kind)
        v1 = base.build(kind)
        key = ['station_id', 'issue', 'h']
        m4 = a[a.ok_M4].set_index(key).sort_index()
        old = v1.set_index(key).sort_index()
        assert m4.index.equals(old.index), (kind, len(m4), len(old))
        columns = [c for c in CONFIGS['M4'] if c != 'h']                      # h is part of the row key
        assert np.allclose(m4[columns].to_numpy(float), old[columns].to_numpy(float)), 'M4 inputs differ from v1 G7 inputs'
        cut = pd.Timestamp('2026-02-15')
        audit.targets = lambda: real().assign(value=lambda t: np.where(t.date > cut, t.value + 100.0, t.value))
        b = build(kind)
        audit.targets = real
        x = a[a.issue <= cut].set_index(key).sort_index()
        y = b[b.issue <= cut].set_index(key).sort_index()
        assert x.index.equals(y.index)
        for config, cols in CONFIGS.items():
            inputs = [c for c in cols if c != 'h']
            both = x[f'ok_{config}']
            assert np.allclose(x.loc[both, inputs].to_numpy(float), y.loc[both, inputs].to_numpy(float)), (kind, config, 'future leaked')
        variants, test = splits(a, kind)
        print(kind, 'selftest ok; rows', len(a), 'test per config', {c: int(test[f'ok_{c}'].sum()) for c in CONFIGS}, 'common', int(test.m4.sum()),
              'train all', {c: int(variants['all'][f'ok_{c}'].sum()) for c in CONFIGS})


if __name__ == '__main__':
    {'selftest': selftest, 'run': run}[sys.argv[1]]()
