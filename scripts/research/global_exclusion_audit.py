"""Why each of the catalogue stations is or is not in the registered multi-station experiment, and what each cause hides.

Counts only; no forecast error is read. Writes station_exclusion_audit.csv, exclusion_cause_summary.csv and
branch_pairing_summary.csv to outputs/monthly_research/global_multistation_20261204/.
"""
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from backend.services import station_research as research  # noqa: E402
import global_forecast_audit as audit  # noqa: E402
import global_forecast_experiment as experiment  # noqa: E402

OUT = audit.OUT
MAIN = experiment.TYPES                                       # h07, peak2
FES = {'CUA_TIEU_SONG_TIEN': 'FES_CUA_TIEU', 'CUA_DAI': 'FES_CUA_DAI', 'HAM_LUONG': 'FES_HAM_LUONG'}   # extracted points
HORIZONS = experiment.HORIZONS
MIN_TRAIN_PAIRS = 60


def pairs(days, h, start=None, end=None):
    have = set(days)
    return sum(1 for d in have if d + pd.Timedelta(days=h) in have
               and (start is None or d + pd.Timedelta(days=h) >= start) and (end is None or d + pd.Timedelta(days=h) <= end))


def main():
    data = research.snapshot()
    t = audit.targets()
    upstream, _, _ = experiment.drivers()
    in_run = {}
    for kind in MAIN:
        f = pd.read_csv(OUT / f'features_{kind}.csv.gz', parse_dates=['issue', 'target_date'])
        in_run[kind] = f
    rows = []
    for unit, s in sorted(data['stations'].items()):
        raw = pd.DataFrame(data['by_unit'].get(unit, []))
        location = s['location'] or {}
        system = s['river_system'] or ''
        row = dict(station_id=unit, name=s['name'], branch=s['branch'], river_system=system, province=location.get('province', ''),
                   rows=len(raw), labels=';'.join(f'{k}:{v}' for k, v in raw.statistic.value_counts().items()) if len(raw) else '',
                   public_rows=s['public_rows'])
        own = t[t.station_id == unit]
        main = own[own.target_type.isin(MAIN)]
        sondoc = unit == 'SONDOC'
        train_pairs, test_pairs, any_pairs = 0, 0, 0
        for kind in MAIN:
            days = list(own[own.target_type == kind].date)
            row[f'{kind}_days'] = len(days)
            for h in HORIZONS:
                row[f'{kind}_pairs_h{h}'] = pairs(days, h)
                used = in_run[kind]
                row[f'{kind}_used_h{h}'] = int(((used.station_id == unit) & (used.h == h)).sum())
            if sondoc:
                train_pairs = max(train_pairs, pairs(days, 1, end=experiment.SONDOC_TRAIN_END))
            else:
                train_pairs = max(train_pairs, pairs(days, 1, pd.Timestamp('2020-01-01'), experiment.TEST_FROM - pd.Timedelta(days=1)))
                test_pairs = max(test_pairs, pairs(days, 1, start=experiment.TEST_FROM))
            any_pairs = max(any_pairs, max(pairs(days, h) for h in HORIZONS))
        row['morning_days'] = int((own.target_type == 'morning').sum())
        # causes: independent flags, several may hold for one station
        row['no_daily_label'] = int(not len(own))
        row['no_main_label'] = int(not len(main))
        row['incompatible_type_only'] = int(not len(main) and len(raw) > 0)        # morning, period max or monthly only
        row['no_pairs'] = int(len(main) > 0 and any_pairs == 0)
        row['train_pairs_lt60'] = int(len(main) > 0 and train_pairs < MIN_TRAIN_PAIRS)
        row['no_test_pairs'] = int(len(main) > 0 and not sondoc and test_pairs == 0)
        row['no_coordinate'] = int(not location)
        row['unknown_system'] = int(not system)
        row['no_chainage'] = int(s['chainage_km'] is None)
        row['no_fes'] = int(system not in FES)
        row['no_era5'] = int(system not in FES)                                   # ERA5 nodes are prepared for the same three mouths
        row['rights_not_public'] = int(len(raw) > 0 and s['public_rows'] == 0)    # blocks publication, not research
        row['in_v1_experiment'] = int(any(row[f'{k}_used_h{h}'] for k in MAIN for h in HORIZONS))
        row['train_pairs_h1_best'], row['test_pairs_h1_best'] = train_pairs, test_pairs
        for kind in MAIN:                                                         # samples where no neighbour was observed within 3 days
            own_rows = in_run[kind][in_run[kind].station_id == unit]
            row[f'{kind}_no_neighbour_share'] = round(float((own_rows.sea_missing.astype(bool) & own_rows.land_missing.astype(bool)).mean()), 3) if len(own_rows) else None
        if row['in_v1_experiment']:
            status = 'IN_V1'
        elif row['no_daily_label']:
            status = 'NO_DAILY_LABEL'
        elif row['no_main_label']:
            status = 'MORNING_OR_OTHER_LABEL_ONLY'
        elif row['no_pairs']:
            status = 'NO_FORECAST_PAIRS'
        elif row['unknown_system']:
            status = 'UNKNOWN_RIVER_SYSTEM'
        elif row['no_chainage']:
            status = 'NO_CHAINAGE'
        else:
            status = 'NO_MATCHED_SEA_CONDITION'
        row['primary_status'] = status
        rows.append(row)
    a = pd.DataFrame(rows)
    a.to_csv(OUT / 'station_exclusion_audit.csv', index=False, encoding='utf-8')

    # what is hidden behind each cause: stations carrying the flag and not in the experiment, with their forecast pairs
    causes = ['no_daily_label', 'incompatible_type_only', 'no_pairs', 'train_pairs_lt60', 'no_test_pairs', 'no_coordinate', 'unknown_system',
              'no_chainage', 'no_fes', 'rights_not_public']
    outside = a[a.in_v1_experiment == 0]
    summary = []
    for c in causes:
        g = outside[outside[c] == 1]
        item = dict(cause=c, stations_with_flag=int(a[c].sum()), stations_outside_experiment=len(g),
                    stations_outside_with_pairs=int(((g[[f'{k}_pairs_h{h}' for k in MAIN for h in HORIZONS]].sum(axis=1)) > 0).sum()))
        for k in MAIN:
            for h in HORIZONS:
                item[f'{k}_pairs_h{h}'] = int(g[f'{k}_pairs_h{h}'].sum())
        summary.append(item)
    pd.DataFrame(summary).to_csv(OUT / 'exclusion_cause_summary.csv', index=False)

    # driver gaps inside the issue window of the bulletin seasons (global inputs, same for every station)
    days = sorted(set(t[t.target_type.isin(MAIN) & (t.station_id != 'SONDOC')].date))
    gaps = {c: int(upstream.reindex(days)[c].isna().sum()) for c in upstream.columns}

    a['branch_label'] = a.branch.where(a.branch.astype(bool), '(chưa rõ)')
    b = a.groupby(['river_system', 'branch_label']).agg(stations=('station_id', 'size'), with_main_label=('no_main_label', lambda x: int((x == 0).sum())),
                                                         in_v1=('in_v1_experiment', 'sum'), with_coordinate=('no_coordinate', lambda x: int((x == 0).sum())),
                                                         with_chainage=('no_chainage', lambda x: int((x == 0).sum())))
    b.to_csv(OUT / 'branch_pairing_summary.csv', encoding='utf-8')

    pd.set_option('display.width', 250)
    print(a.primary_status.value_counts().to_string())
    print(pd.DataFrame(summary).to_string(index=False))
    print(b.to_string())
    print('driver gaps over', len(days), 'bulletin observation days:', gaps)


if __name__ == '__main__':
    main()
