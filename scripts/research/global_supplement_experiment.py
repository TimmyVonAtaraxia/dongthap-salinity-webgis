"""Morning-max study and proxy-tide comparison, as registered in docs/research/global_morning_tide_protocol_2026-12-04.md.

Usage: python global_supplement_experiment.py {selftest|morning|tide}
Writes only outputs/monthly_research/global_multistation_20261204/.
"""
import hashlib
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import global_coverage_experiment as cover  # noqa: E402
import global_forecast_audit as audit  # noqa: E402
import global_forecast_experiment as base  # noqa: E402

OUT = base.OUT
PROTOCOL = ROOT / 'docs/research/global_morning_tide_protocol_2026-12-04.md'


def registered():
    value = (OUT / 'supplement_protocol.sha256').read_text().split()[0]
    assert hashlib.sha256(PROTOCOL.read_bytes()).hexdigest() == value, 'protocol changed after registration'
    return value


def build_morning():
    """Coverage samples for the morning-max quantity; the tide block is that of the day before the target (07h window)."""
    f = cover.build('morning')
    _, tides, _ = base.drivers()
    for mouth, (key, _) in cover.MOUTHS.items():
        mask = f.mouth == mouth
        f.loc[mask, base.T] = tides[key].reindex(f.loc[mask, 'target_date'] - pd.Timedelta(days=1))[base.T].to_numpy()
    return f


def morning_splits(f):
    cut, season = pd.Timestamp('2024-04-01'), pd.Timestamp('2024-10-01')
    return {'S1': (f[f.target_date < cut], f[(f.issue >= cut) & (f.target_date <= '2024-05-31')]),
            'S2': (f[f.target_date < season], f[f.target_date >= season])}


def morning():
    protocol = registered()
    table = audit.targets()
    audit.targets = lambda: table
    f = build_morning()
    counts = []
    for split, (train, test) in morning_splits(f).items():
        for config, columns in cover.CONFIGS.items():
            ok = f'ok_{config}'
            tr, served = train[train[ok]], test[test[ok]]
            counts.append(dict(split=split, config=config, train=len(tr), test=len(served), train_stations=tr.station_id.nunique(), test_stations=served.station_id.nunique(),
                               common=int(served.m4.sum())))
            if len(tr) < 60 or not len(served):
                continue
            for model in ('RF', 'MLP'):
                cover.checkpoint('morning', f'{split}__{config}__{model}', served, lambda: base.fit_predict(model, tr, served, columns, config == 'M5'), protocol,
                                 target_type='morning', config=config, model=model, variant=split)
        cover.checkpoint('morning', f'{split}__G0__persistence', test, lambda: test.y0.to_numpy(), protocol, target_type='morning', config='G0', model='persistence', variant=split)
        cover.checkpoint('morning', f'{split}__G0c__climatology', test, lambda: base.climatology(train[train.has_y0], test), protocol, target_type='morning',
                         config='G0c', model='climatology', variant=split)
    pd.DataFrame(counts).to_csv(OUT / 'coverage_counts_morning.csv', index=False)
    flags = ['station_id', 'system', 'mouth', 'proxy', 'h']
    f.groupby(flags, dropna=False)[[f'ok_{c}' for c in cover.CONFIGS]].sum().reset_index().to_csv(OUT / 'coverage_station_rows_morning.csv', index=False)
    print(pd.DataFrame(counts).to_string(index=False))


def tide():
    protocol = registered()
    table = audit.targets()
    audit.targets = lambda: table
    for kind in base.TYPES:
        f = cover.build(kind)
        train, test = f[base.is_train(f)], f[base.is_test(f)]
        for config in ('M2', 'M3', 'M5'):
            ok = f'ok_{config}'
            tr, served = train[train[ok]], test[test[ok]]           # identical rows for both variants
            for variant, columns in (('proxy_tide', cover.CONFIGS[config]), ('no_tide', [c for c in cover.CONFIGS[config] if c not in base.T])):
                for model in ('RF', 'MLP'):
                    cover.checkpoint(f'tide_{kind}', f'{variant}__{config}__{model}', served, lambda: base.fit_predict(model, tr, served, columns, config == 'M5'), protocol,
                                     target_type=kind, config=config, model=model, variant=variant)


def selftest():
    real = audit.targets
    a = build_morning()
    cut = pd.Timestamp('2024-03-15')
    audit.targets = lambda: real().assign(value=lambda t: np.where(t.date > cut, t.value + 100.0, t.value))
    b = build_morning()
    audit.targets = real
    key = ['station_id', 'issue', 'h']
    x, y = a[a.issue <= cut].set_index(key).sort_index(), b[b.issue <= cut].set_index(key).sort_index()
    assert x.index.equals(y.index)
    for config, columns in cover.CONFIGS.items():
        both = x[f'ok_{config}']
        inputs = [c for c in columns if c != 'h']
        assert np.allclose(x.loc[both, inputs].to_numpy(float), y.loc[both, inputs].to_numpy(float)), (config, 'future leaked')
    for split, (train, test) in morning_splits(a).items():
        assert train.target_date.max() < test.target_date.min() or split == 'S1' and train.target_date.max() <= test.issue.min()
        print(split, 'train', {c: int(train[f'ok_{c}'].sum()) for c in cover.CONFIGS}, 'test', {c: int(test[f'ok_{c}'].sum()) for c in cover.CONFIGS})
    print('morning selftest ok; stations', a.station_id.nunique(), 'rows', len(a))


if __name__ == '__main__':
    {'selftest': selftest, 'morning': morning, 'tide': tide}[sys.argv[1]]()
