"""Metrics, registered criteria and forecast-then-interpolate test for the multi-station study.

Reads the checkpoints of global_forecast_experiment.py and global_coverage_experiment.py. The only fits made here are the
registered forecast-then-interpolate ones (G7 with the hidden station removed everywhere).
Usage: python global_forecast_analysis.py {interp|tables}
Writes outputs/monthly_research/global_multistation_20261204/.
"""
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
THRESHOLD = base.THRESHOLD
SEED, DRAWS = 20261204, 2000
KEY = ['station_id', 'issue', 'h']


def read(path):
    return pd.read_csv(path, parse_dates=['issue', 'target_date'])


# ------------------------------------------------------------------ forecast, then interpolate
def interp():
    data = research.snapshot()
    table = audit.targets()
    audit.targets = lambda: table
    km = {u: s['chainage_km'] for u, s in data['stations'].items()}
    for kind in base.TYPES:
        folder = OUT / 'interp_checkpoints' / kind
        folder.mkdir(parents=True, exist_ok=True)
        f = base.build(kind)
        test = f[base.is_test(f)]
        tien = sorted(test[test.system == 'CUA_TIEU_SONG_TIEN'].station_id.unique(), key=km.get)
        for station in tien:
            path = folder / f'{station}.csv.gz'
            if path.exists():
                continue
            g = base.build(kind, exclude=frozenset({station}))                  # hidden station gives no neighbour input
            train = g[base.is_train(g) & (g.station_id != station)]
            others = g[base.is_test(g) & (g.station_id != station) & (g.system == 'CUA_TIEU_SONG_TIEN')].copy()
            for model in ('RF', 'MLP'):
                others[f'pred_{model}'] = base.fit_predict(model, train, others, base.CONFIGS['G7'], False)
            held = test[test.station_id == station]
            rows = []
            for r in held.itertuples():
                near = others[(others.issue == r.issue) & (others.h == r.h)]
                x = km[station]
                sea = near[near.station_id.map(km) < x]
                land = near[near.station_id.map(km) > x]
                if not len(sea) or not len(land):
                    continue                                                    # not between two forecast anchors that day
                a = sea.loc[sea.station_id.map(km).idxmax()]
                b = land.loc[land.station_id.map(km).idxmin()]
                w = (x - km[a.station_id]) / (km[b.station_id] - km[a.station_id])
                item = dict(station_id=station, issue=r.issue, target_date=r.target_date, h=r.h, y=r.y, sea=a.station_id, land=b.station_id,
                            span_km=round(km[b.station_id] - km[a.station_id], 3), persistence_interp=a.y0 + w * (b.y0 - a.y0))
                for model in ('RF', 'MLP'):
                    item[f'{model}_interp'] = a[f'pred_{model}'] + w * (b[f'pred_{model}'] - a[f'pred_{model}'])
                rows.append(item)
            pd.DataFrame(rows, columns=['station_id', 'issue', 'target_date', 'h', 'y', 'sea', 'land', 'span_km', 'persistence_interp', 'RF_interp', 'MLP_interp']
                         ).to_csv(path, index=False, compression='gzip')
            print(kind, station, len(rows), flush=True)


# ------------------------------------------------------------------ metrics
def scores(g):
    g = g.dropna(subset=['pred', 'y'])
    if not len(g):
        return pd.Series(dict(n=0))
    e = g.pred - g.y
    high, said = g.y >= THRESHOLD, g.pred >= THRESHOLD
    tp, fn, fp = int((high & said).sum()), int((high & ~said).sum()), int((~high & said).sum())
    return pd.Series(dict(n=len(g), mae=e.abs().mean(), rmse=np.sqrt((e ** 2).mean()), bias=e.mean(), events=int(high.sum()), misses=fn, false_alarms=fp,
                          recall=tp / (tp + fn) if tp + fn else np.nan, precision=tp / (tp + fp) if tp + fp else np.nan))


def per_station(p, by):
    rows = []
    for key, g in p.groupby(by + ['station_id', 'h'], dropna=False):
        rows.append(dict(zip(by + ['station_id', 'h'], key), **scores(g)))
    return pd.DataFrame(rows)


def pooled(s, by):
    """Equal weight per station; counts of misses and false alarms are summed."""
    s = s[s.n > 0]
    return s.groupby(by + ['h'], dropna=False).agg(stations=('station_id', 'nunique'), n=('n', 'sum'), mae=('mae', 'mean'), rmse=('rmse', 'mean'), bias=('bias', 'mean'),
                                                   events=('events', 'sum'), misses=('misses', 'sum'), false_alarms=('false_alarms', 'sum')).reset_index()


def block_ci(diff, dates):
    """95 % interval of the mean error difference, resampling calendar blocks of 7 days."""
    block = ((dates - pd.Timestamp('2025-01-01')).dt.days // 7).to_numpy()
    ids, inverse = np.unique(block, return_inverse=True)
    sums = np.bincount(inverse, weights=diff.to_numpy())
    counts = np.bincount(inverse)
    draw = np.random.default_rng(SEED).integers(0, len(ids), size=(DRAWS, len(ids)))
    means = sums[draw].sum(axis=1) / counts[draw].sum(axis=1)
    return float(np.quantile(means, 0.025)), float(np.quantile(means, 0.975))


def against_persistence(model_rows):
    """Registered criterion per station x h on rows where persistence exists."""
    g = model_rows.dropna(subset=['y0', 'pred', 'y'])
    if not len(g):
        return dict(pairs=0, verdict='NO_TEST')
    e_model, e_base = (g.pred - g.y).abs(), (g.y0 - g.y).abs()
    miss_model = int(((g.y >= THRESHOLD) & (g.pred < THRESHOLD)).sum())
    miss_base = int(((g.y >= THRESHOLD) & (g.y0 < THRESHOLD)).sum())
    low, high = block_ci(e_model - e_base, g.target_date)
    better = len(g) >= 30 and e_model.mean() <= 0.95 * e_base.mean() and high < 0 and miss_model <= miss_base
    verdict = 'PASS' if better else ('TOO_FEW' if len(g) < 30 else ('WORSE' if e_model.mean() > e_base.mean() else 'EXPERIMENTAL'))
    return dict(pairs=len(g), mae=e_model.mean(), mae_persistence=e_base.mean(), ci_low=low, ci_high=high, misses=miss_model, misses_persistence=miss_base, verdict=verdict)


def verdicts(p, by):
    rows = []
    for key, g in p.groupby(by + ['station_id', 'h'], dropna=False):
        rows.append(dict(zip(by + ['station_id', 'h'], key), **against_persistence(g)))
    return pd.DataFrame(rows)


# ------------------------------------------------------------------ tables
def tables():
    v1 = pd.concat([read(OUT / f'predictions_{k}.csv.gz') for k in base.TYPES], ignore_index=True)
    cover = pd.concat([read(f) for k in base.TYPES for f in sorted((OUT / 'coverage_checkpoints' / k).glob('*.csv.gz'))], ignore_index=True)
    save = lambda frame, name: frame.round(4).to_csv(OUT / name, index=False, encoding='utf-8')

    by = ['target_type', 'experiment', 'config', 'model']
    s = per_station(v1, by)
    save(s, 'metrics_station.csv')
    save(pooled(s, by), 'metrics_pooled.csv')
    s2 = per_station(v1.assign(system=v1.system), by + ['system'])
    save(pooled(s2, by + ['system']), 'metrics_system.csv')
    temporal = v1[v1.experiment.isin(['temporal', 'local', 'loso']) & v1.model.isin(['RF', 'MLP'])]
    save(verdicts(temporal, by), 'criterion_v1.csv')

    # coverage: common set (M4-eligible test rows) and maximum sets
    cover['m4'] = cover.m4.astype(bool)
    by2 = ['target_type', 'variant', 'config', 'model']
    common = per_station(cover[cover.m4], by2)
    save(common, 'coverage_common_station.csv')
    save(pooled(common, by2), 'coverage_common_pooled.csv')
    maximum = per_station(cover, by2 + ['proxy'])
    save(maximum, 'coverage_max_station.csv')
    save(pooled(maximum, by2 + ['proxy']), 'coverage_max_pooled.csv')
    save(verdicts(cover[cover.model.isin(['RF', 'MLP'])], by2), 'criterion_coverage.csv')

    # Son Doc: bulletins only (a), with Son Doc (b), Son Doc only (c); Cua Tieu - Song Tien, h07, common rows
    sd = common[(common.target_type == 'h07') & common.variant.isin(['all', 'sondoc_none', 'sondoc_only']) & common.model.isin(['RF', 'MLP'])]
    tien = set(cover[cover.system == 'CUA_TIEU_SONG_TIEN'].station_id)
    sd = sd[sd.station_id.isin(tien) & (sd.n > 0)]
    rows = []
    for (config, model, h), g in sd.groupby(['config', 'model', 'h']):
        wide = g.pivot(index='station_id', columns='variant', values=['mae', 'misses'])
        for other, reference in (('all', 'sondoc_none'), ('sondoc_only', 'sondoc_none')):
            if other not in wide.mae or reference not in wide.mae:
                continue
            w = wide.dropna(subset=[('mae', other), ('mae', reference)])
            if not len(w):
                continue
            a, b = w.mae[other], w.mae[reference]
            change = a.mean() / b.mean() - 1
            share = float((a < b).mean())
            extra = int(w.misses[other].sum() - w.misses[reference].sum())
            rows.append(dict(config=config, model=model, h=h, compare=f'{other}_vs_{reference}', stations=len(w), mae=a.mean(), mae_reference=b.mean(),
                             change=change, share_stations_better=share, extra_misses=extra, helps=bool(change <= -0.05 and share > 0.5 and extra <= 0)))
    save(pd.DataFrame(rows), 'sondoc_contribution.csv')

    # morning maximum: its own splits, never pooled with the other labels
    morning = pd.concat([read(f) for f in sorted((OUT / 'coverage_checkpoints' / 'morning').glob('*.csv.gz'))], ignore_index=True)
    morning['m4'] = morning.m4.astype(bool)
    for label, rows_ in (('common', morning[morning.m4]), ('max', morning)):
        m = per_station(rows_, ['variant', 'config', 'model'])
        save(m, f'morning_{label}_station.csv')
        save(pooled(m, ['variant', 'config', 'model']), f'morning_{label}_pooled.csv')
    save(verdicts(morning[morning.model.isin(['RF', 'MLP'])], ['variant', 'config', 'model']), 'criterion_morning.csv')

    # proxy tide against no tide, identical rows
    tide = []
    for kind in base.TYPES:
        t = pd.concat([read(f) for f in sorted((OUT / 'coverage_checkpoints' / f'tide_{kind}').glob('*.csv.gz'))], ignore_index=True)
        t['proxy'] = t.proxy.astype(bool)
        m = per_station(t, ['target_type', 'proxy', 'config', 'model', 'variant'])
        for (proxy, config, model, h), g in m[m.n > 0].groupby(['proxy', 'config', 'model', 'h']):
            w = g.pivot(index='station_id', columns='variant', values=['mae', 'misses']).dropna()
            if not len(w):
                continue
            a, b = w.mae['proxy_tide'], w.mae['no_tide']
            change, share = a.mean() / b.mean() - 1, float((a < b).mean())
            extra = int(w.misses['proxy_tide'].sum() - w.misses['no_tide'].sum())
            tide.append(dict(target_type=kind, proxy_stations=bool(proxy), config=config, model=model, h=h, stations=len(w), mae_with_tide=a.mean(), mae_without=b.mean(),
                             change=change, share_stations_better=share, extra_misses=extra, helps=bool(change <= -0.05 and share > 0.5 and extra <= 0)))
    save(pd.DataFrame(tide), 'tide_proxy_summary.csv')

    # forecast-then-interpolate against the two registered controls, on identical rows
    rows = []
    for kind in base.TYPES:
        for path in sorted((OUT / 'interp_checkpoints' / kind).glob('*.csv.gz')):
            g = pd.read_csv(path, parse_dates=['issue', 'target_date'])
            if not len(g):
                continue
            station = g.station_id.iloc[0]
            loso = v1[(v1.target_type == kind) & (v1.experiment == 'loso') & (v1.station_id == station)]
            for (config, model), part in loso[loso.config.isin(['G7', 'G8'])].groupby(['config', 'model']):
                g = g.merge(part[KEY + ['pred']].rename(columns={'pred': f'loso_{config}_{model}'}), on=KEY, how='left')
            for h, part in g.groupby('h'):
                for column in [c for c in part.columns if c.endswith('_interp') or c.startswith('loso_')]:
                    rows.append(dict(target_type=kind, station_id=station, h=h, method=column, span_km=part.span_km.mean(),
                                     **scores(part.assign(pred=part[column]))))
    it = pd.DataFrame(rows)
    save(it, 'interpolation_station.csv')
    save(pooled(it, ['target_type', 'method']), 'interpolation_pooled.csv')
    print('tables written:', len(s), 'station rows v1;', len(common), 'common;', len(it), 'interpolation')


if __name__ == '__main__':
    {'interp': interp, 'tables': tables}[sys.argv[1]]()
