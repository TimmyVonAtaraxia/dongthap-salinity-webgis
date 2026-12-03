"""Anchor-density benchmark, protocol docs/research/anchor_density_benchmark_protocol_2026-12-03.md. Do not tune; report everything."""
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
ESLAMI = ROOT / 'data/raw/salinity_models/zenodo_salinity_sections_20261129'
BDJ = ROOT / 'data/staging/research_20261203r5/bdj_e105314'
OUT = ROOT / 'outputs/data_acquisition_20261203/round5'
STEPS = (2, 3, 4, 6)
METHODS = ('nearest', 'linear', 'log_linear', 'river_idw', 'euclid_idw')


def eslami_profiles():
    for path in sorted(ESLAMI.glob('mb_*.txt')):
        rows = [line.split(',') for line in path.read_text(encoding='utf-8', errors='replace').splitlines() if line.strip() and not line.startswith('#')]
        width = max(len(r) for r in rows)
        grid = np.full((len(rows), width), np.nan)
        for i, row in enumerate(rows):
            for j, cell in enumerate(row):
                try:
                    grid[i, j] = float(cell)
                except ValueError:
                    pass
        km = np.arange(width) * 3.0
        deepest = np.array([col[~np.isnan(col)][-1] if (~np.isnan(col)).any() else np.nan for col in grid.T])
        branch = 'Dinh An' if '_da_' in path.name else 'Tran De'
        for layer, values in (('surface', grid[0]), ('deepest', deepest)):
            keep = ~np.isnan(values)
            yield {'dataset': 'A', 'layer': layer, 'event': path.stem, 'branch': branch, 'km': km[keep], 'value': values[keep], 'xy': None, 'hours': None}


def local_xy(lat, lon):
    return np.column_stack([np.asarray(lon) * 111.32 * np.cos(np.radians(10.0)), np.asarray(lat) * 110.57])


def project(point, line_xy, line_km):
    """Chainage and offset (km) of the closest point on the polyline; None beyond either end."""
    best = None
    for i in range(len(line_xy) - 1):
        a, b = line_xy[i], line_xy[i + 1]
        ab = b - a
        t = float(np.dot(point - a, ab) / np.dot(ab, ab))
        tc = min(1.0, max(0.0, t))
        off = float(np.linalg.norm(point - (a + tc * ab)))
        if best is None or off < best[1]:
            outside = (i == 0 and t < 0) or (i == len(line_xy) - 2 and t > 1)
            best = (line_km[i] + tc * (line_km[i + 1] - line_km[i]), off, outside)
    return None if best is None or best[2] else best[:2]


def bdj_events(log):
    static = pd.read_csv(BDJ / 'file_919210.bin', sep=';')
    lines = {}
    for name, g in static.groupby('Waterbody'):
        p = g.groupby('Dist2mouth')[['Latitude', 'Longitude']].mean().sort_index()
        if len(p) >= 2:
            lines[name] = (local_xy(p.Latitude, p.Longitude), p.index.to_numpy(float))
    d = pd.read_csv(BDJ / 'file_919211.bin', sep=';')
    d['Datetime'] = pd.to_datetime(d.Datetime, errors='coerce')
    d = d.dropna(subset=['s.S', 'Datetime']).copy()
    d['lat'] = d[['SLatitude', 'ELatitude']].mean(axis=1)
    d['lon'] = d[['SLongitude', 'ELongitude']].mean(axis=1)
    excluded = {'no_branch_line': 0, 'off_line_or_beyond_end': 0, 'span_over_6h': 0, 'under_3_positions': 0}
    for (branch, day), g in d.groupby(['Waterbody', d.Datetime.dt.date]):
        if branch not in lines:
            excluded['no_branch_line'] += len(g)
            continue
        hours = (g.Datetime.max() - g.Datetime.min()).total_seconds() / 3600
        if hours > 6:
            excluded['span_over_6h'] += 1
            continue
        rows = []
        for r in g.itertuples():
            hit = project(local_xy([r.lat], [r.lon])[0], *lines[branch])
            if hit is None or hit[1] > 3:
                excluded['off_line_or_beyond_end'] += 1
                continue
            rows.append((hit[0], r._asdict()['lat'], r._asdict()['lon'], g.loc[r.Index, 's.S']))
        rows.sort()
        merged = []
        for row in rows:
            if merged and row[0] - merged[-1][0][0] < 1.0:
                merged[-1].append(row)
            else:
                merged.append([row])
        if len(merged) < 3:
            excluded['under_3_positions'] += 1
            continue
        a = np.array([np.mean(np.array(m, float), axis=0) for m in merged])
        yield {'dataset': 'B', 'layer': 'surface', 'event': f'{branch} {day}', 'branch': branch, 'km': a[:, 0], 'value': a[:, 3], 'xy': local_xy(a[:, 1], a[:, 2]),
               'hours': round(hours, 1)}
    log.update(excluded)


def idw(distance, values):
    if (distance < 1e-9).any():
        return float(values[distance < 1e-9][0])
    w = distance ** -2.0
    return float((w * values).sum() / w.sum())


def estimate(km, values, anchors, i, xy):
    ak, av = km[anchors], values[anchors]
    x = km[i]
    out = {'nearest': float(av[np.argmin(np.abs(ak - x))]),
           'linear': float(np.interp(x, ak, av)),
           'log_linear': float(np.exp(np.interp(x, ak, np.log(av + 0.1))) - 0.1),
           'river_idw': idw(np.abs(ak - x), av)}
    if xy is not None:
        out['euclid_idw'] = idw(np.linalg.norm(xy[anchors] - xy[i], axis=1), av)
    upper = int(np.searchsorted(ak, x))
    return out, float(ak[upper] - ak[upper - 1])


def run(events):
    records = []
    for e in events:
        n = len(e['km'])
        if n < 3:
            continue
        for k in STEPS:
            anchors = sorted(set(range(0, n, k)) | {n - 1})
            for i in sorted(set(range(n)) - set(anchors)):
                out, gap = estimate(e['km'], e['value'], anchors, i, e['xy'])
                for method, est in out.items():
                    records.append((e['dataset'], e['layer'], e['event'], e['branch'], k, method, gap, float(e['value'][i]), est))
    return pd.DataFrame(records, columns=['dataset', 'layer', 'event', 'branch', 'k', 'method', 'gap_km', 'observed', 'estimate'])


def metrics(g):
    err = g.estimate - g.observed
    row = {'n': len(g), 'events': g.event.nunique(), 'MAE': err.abs().mean(), 'RMSE': float(np.sqrt((err ** 2).mean())), 'bias': err.mean(),
           'event_mean_MAE': err.abs().groupby(g.event).mean().mean()}
    for t in (1, 4):
        obs, est = g.observed >= t, g.estimate >= t
        row[f'POD{t}'] = float((obs & est).sum() / obs.sum()) if obs.sum() else np.nan
        row[f'FAR{t}'] = float((~obs & est).sum() / est.sum()) if est.sum() else np.nan
    return pd.Series(row)


def main():
    # self-check: linear is exact on a straight profile and anchors are never test points
    km = np.arange(7.0)
    toy = run([{'dataset': 'T', 'layer': 's', 'event': 't', 'branch': 't', 'km': km, 'value': 2 * km + 1, 'xy': None}])
    assert np.allclose(toy[toy.method == 'linear'].estimate, toy[toy.method == 'linear'].observed)
    assert len(toy[(toy.method == 'linear') & (toy.k == 6)]) == 5
    OUT.mkdir(parents=True, exist_ok=True)
    log = {}
    events = list(eslami_profiles()) + list(bdj_events(log))
    summary = pd.DataFrame([{'dataset': e['dataset'], 'layer': e['layer'], 'event': e['event'], 'positions': len(e['km']),
                             'span_km': float(e['km'].max() - e['km'].min()), 'max_value': float(e['value'].max()), 'hours': e['hours']} for e in events])
    res = run(events)
    res.to_csv(OUT / 'benchmark_predictions.csv', index=False)
    summary.to_csv(OUT / 'benchmark_events.csv', index=False)
    table = res.groupby(['dataset', 'layer', 'k', 'method']).apply(metrics, include_groups=False) if hasattr(pd, '__version__') else None
    table.to_csv(OUT / 'benchmark_metrics.csv')
    res['gap_class'] = pd.cut(res.gap_km, [0, 6, 12, 24, np.inf], labels=['0-6', '6-12', '12-24', '>24'])
    gaps = res.groupby(['dataset', 'layer', 'gap_class', 'method'], observed=True).apply(lambda g: pd.Series({'n': len(g), 'MAE': (g.estimate - g.observed).abs().mean()}),
                                                                                            include_groups=False)
    gaps.to_csv(OUT / 'benchmark_gap_error.csv')

    # WP7: sensitivity to the event's own time span (dataset B only; dataset A has no per-event timestamp spread)
    ev = summary.set_index(['dataset', 'layer', 'event'])
    res_ev = res.join(ev[['hours']], on=['dataset', 'layer', 'event'])
    b = res_ev[res_ev.dataset == 'B'].dropna(subset=['hours'])
    b['hour_bin'] = pd.cut(b.hours, [0, 1, 2, 3, 6], labels=['0-1h', '1-2h', '2-3h', '3-6h'])
    time_sens = b.groupby(['hour_bin', 'method'], observed=True).apply(
        lambda g: pd.Series({'n': len(g), 'events': g.event.nunique(), 'branches': g.branch.nunique(), 'gap_km_mean': g.gap_km.mean(),
                              'observed_mean': g.observed.mean(), 'observed_median': g.observed.median(), 'MAE': (g.estimate - g.observed).abs().mean()}),
        include_groups=False)
    time_sens.to_csv(OUT / 'benchmark_time_window_sensitivity.csv')
    print('\nSensitivity to event time span (dataset B) - groups are NOT equivalent (see branches/gap_km_mean/observed_mean columns); no causal read:')
    print(time_sens.round(2).to_string())

    # dataset A's own published caveat: its values are themselves partly model-interpolated before release (README)
    print('\nCaveat already in dataset A\'s own README: "values are post-processed and some missing values were interpolated" '
          '- dataset A is therefore not an unqualified independent ground truth; kept as the best available reference, flagged here, not treated as absolute.')
    print(summary.groupby(['dataset', 'layer']).agg(events=('event', 'size'), positions_median=('positions', 'median'), positions_max=('positions', 'max'),
                                                     span_median=('span_km', 'median')).to_string())
    print('B exclusions:', log)
    pd.set_option('display.width', 160)
    print(table.round(2).to_string())
    print(gaps.round(2).to_string())


if __name__ == '__main__':
    main()
