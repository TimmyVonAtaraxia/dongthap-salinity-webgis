"""Coverage of STRICT, RESEARCH and EXPANDED on the same observations, per river system and observation type.

Read only. Writes outputs/data_acquisition_20261203/round5/research_coverage_*.csv (git-ignored). Anchor counts are per
day (or per period for period maxima) and never mix observation types. Supported length = distance between linked
adjacent anchors; segments of one river chain do not overlap, so lengths add without double counting.
"""
import json
import sys
from collections import defaultdict
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from backend.domain import daily_anchors as da  # noqa: E402
from backend.services import spatial_simulation as sim  # noqa: E402
from backend.services import station_research as research  # noqa: E402

R5 = ROOT / 'outputs/data_acquisition_20261203/round5'


def current_layers():
    """STRICT / RESEARCH as the web serves them (daily_anchors on ec_unified, routes_v1)."""
    config = sim.strict_config()
    locations, _ = sim._locations(config)
    network = sim._network(config)
    rows = []
    for policy in ('STRICT', 'RESEARCH'):
        for kind in da.OBSERVATION_TYPES:
            for day, values in sim._daily_values(kind).items():
                by_route, observations = da.place_anchors(values, locations, policy, network, config['snap_max_km'])
                segments = da.strict_segments(network, by_route, config['interpolation_method'], config['segment_step_km'], {}, config['max_anchor_spacing_km'])
                length = 0.0
                for f in segments:
                    p = f['properties']
                    if p['ec_mS_m'] is not None:
                        a, b = next(iter(p['route_chainage_km'].values()))
                        length += abs(b - a)
                rows.append(dict(config=policy, observation_type=kind, day=day, system='CUA_TIEU_SONG_TIEN+CUA_DAI',
                                 stations_with_value=len(values), anchors=max((len(v) for v in by_route.values()), default=0), supported_km=round(length, 3)))
    return rows


def expanded_layers():
    data = research.snapshot()
    rows = []
    for config, subset in (('EXPANDED', 'all'), ('EXPANDED_BENCHMARK', 'benchmark')):
        for kind in research.TYPES:
            for day, values in research._daily_values(data, kind).items():
                frame = research.expanded_frame(day, kind, 'linear', subset, True)
                present = defaultdict(int)
                for unit in values:
                    s = data['stations'].get(unit)
                    if s:
                        present[s['river_system'] or 'UNKNOWN'] += 1
                routes = {r['route_id']: r for r in frame['routes']}
                for system, n in present.items():
                    route = routes.get(system)
                    rows.append(dict(config=config, observation_type=kind, day=day, system=system, stations_with_value=n,
                                     anchors=route['n_anchors'] if route else 0, supported_km=round(sum(route['anchor_spacing_km']), 3) if route else 0.0,
                                     loso_possible=bool(route and route['loso_possible'])))
    return rows


def main():
    d = pd.DataFrame(current_layers() + expanded_layers())
    d.to_csv(R5 / 'research_coverage_by_day.csv', index=False, encoding='utf-8')
    out = []
    for (config, system, kind), g in d.groupby(['config', 'system', 'observation_type']):
        row = dict(config=config, system=system, observation_type=kind, dates=g.day.nunique(), first=g.day.min(), last=g.day.max(),
                   max_anchors=int(g.anchors.max()), median_supported_km=round(float(g.supported_km.median()), 2), max_supported_km=round(float(g.supported_km.max()), 2))
        for k in range(1, 8):
            row[f'dates_ge{k}'] = int((g.anchors >= k).sum())
        out.append(row)
    s = pd.DataFrame(out)
    s.to_csv(R5 / 'research_coverage_summary.csv', index=False, encoding='utf-8')
    union5 = {c: g[(g.anchors >= 5) & g.observation_type.isin(['at_07h', 'tidal_peak_am', 'tidal_peak_pm'])].day.nunique() for c, g in d.groupby('config')}
    # reconciliation with the 03/12 benchmark day list (6 candidate anchors, Song Tien)
    bench = pd.read_csv(R5 / 'sontien_5plus_anchor_days.csv')
    names = {'fixed_time_07h': 'at_07h', 'tidal_peak_am': 'tidal_peak_am', 'tidal_peak_pm': 'tidal_peak_pm'}
    mine = d[(d.config == 'EXPANDED_BENCHMARK') & (d.system == 'CUA_TIEU_SONG_TIEN')]
    check = []
    for stat, kind in names.items():
        a = set(bench[bench.statistic == stat].date)
        b = set(mine[(mine.observation_type == kind) & (mine.anchors >= 5)].day)
        check.append(dict(statistic=stat, benchmark_days=len(a), web_benchmark_subset_days=len(b), both=len(a & b), only_benchmark=len(a - b), only_web=len(b - a)))
    result = dict(distinct_days_ge5_07h_am_pm=union5, benchmark_union_days=int(bench.date.nunique()), by_statistic=check)
    (R5 / 'research_coverage_reconciliation.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
    pd.set_option('display.width', 250)
    print(s[['config', 'system', 'observation_type', 'dates', 'max_anchors', 'dates_ge1', 'dates_ge2', 'dates_ge3', 'dates_ge4', 'dates_ge5', 'dates_ge6', 'dates_ge7', 'max_supported_km', 'median_supported_km']].to_string(index=False))
    print(json.dumps(result))


if __name__ == '__main__':
    main()
