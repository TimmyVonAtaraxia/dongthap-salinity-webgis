"""Hide one station at a time and estimate it from the others on the same day, 07h readings (plan 16/12, việc 11).

The formula and parameters were fixed on 16/12/2026; readings up to that day were used to choose the method, so only
later days (--since 2026-12-17) are a fresh check. A case a method cannot estimate stays empty, never zero.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import sys
from pathlib import Path

import numpy as np
from scipy.sparse.csgraph import dijkstra

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from backend.domain.canal_interpolation import CanalGraph, KX, KY, MAX_STATION_KM, MIN_STATIONS, SNAP_KM  # noqa: E402
from scripts.spatial import build_canal_graph  # noqa: E402
from backend.services import canal_salinity, station_page, station_research  # noqa: E402

OUT = ROOT / 'outputs/canal_interpolation_20261216'
LOCKED = '2026-12-16'
G_PER_L = 0.0064
METHODS = ('laplacian', 'air_idw', 'graph_idw2', 'linear_chainage', 'laplacian_original_osm')
RULE = ('Keep the Laplacian if its MAE is not more than 0.1 g/L above trend + straight-line IDW on common cases and it '
        'misses no more readings at 4 g/L; otherwise use trend + straight-line IDW for the canal values.')


def readings():
    """07h salinity per day: the frozen snapshot, with later bulletin readings."""
    snapshot = station_research.base_snapshot()
    days = {day: {unit: value[0] * G_PER_L for unit, value in values.items()}
            for day, values in station_research._daily_values(snapshot, 'at_07h').items()}
    for unit in station_research.snapshot()['stations']:
        for row in station_page._live_salinity_rows(unit):
            if row['statistic'] == 'fixed_time_07h':
                days.setdefault(row['day'], {}).setdefault(unit, float(row['value_ec_mS_m_in_ec_unified']) * G_PER_L)
    return days


def original_network(graph):
    """The same nodes without the two reviewed joins."""
    nodes, edges, _ = build_canal_graph.read_network()
    edges = np.array(sorted(edges))
    lengths = np.hypot(*((nodes[edges[:, 0]] - nodes[edges[:, 1]]) * (KX, KY)).T)
    return CanalGraph(nodes, edges, lengths, graph.sea_km)


def idw(distances, values, k=None):
    order = [i for i in np.argsort(distances)[:k] if np.isfinite(distances[i])]
    if not order:
        return math.nan
    weights = 1 / np.maximum(distances[order], .05) ** 2
    return float((weights * values[order]).sum() / weights.sum())


def linear(chainage, others):
    low = [o for o in others if o[0] <= chainage]
    high = [o for o in others if o[0] >= chainage]
    if not low or not high:
        return math.nan
    a, b = max(low), min(high)
    return a[1] if a[0] == b[0] else a[1] + (b[1] - a[1]) * (chainage - a[0]) / (b[0] - a[0])


def cases(graph, original, stations, days, first, last):
    nodes = {}
    for unit, station in stations.items():
        where = station.get('location')
        node = where and graph.snap(where['lon'], where['lat'], SNAP_KM)
        if node is not None:
            nodes[unit] = node
    order = sorted(nodes)
    along = dijkstra(graph.distance, directed=False, indices=[nodes[u] for u in order])[:, [nodes[u] for u in order]]
    place = {u: i for i, u in enumerate(order)}
    for day in sorted(d for d in days if first <= d <= last):
        values = {u: v for u, v in days[day].items() if u in nodes}
        if len(values) < 6:
            continue
        for unit, measured in values.items():
            others = [u for u in values if u != unit]
            at = {}
            for u in others:
                at.setdefault(nodes[u], []).append(values[u])
            at = {node: float(np.mean(v)) for node, v in at.items()}
            predicted = dict.fromkeys(METHODS, math.nan)
            if len(at) >= MIN_STATIONS:
                a, b = graph.trend(list(at), list(at.values()))
                base = lambda node: a + b * graph.sea_km[node]
                left = np.array([math.sqrt(values[u]) - base(nodes[u]) for u in others])
                back = lambda z: min(30.0, max(0.0, base(nodes[unit]) + z) ** 2) if math.isfinite(z) else math.nan
                predicted['laplacian'] = float(graph.estimate(at)[nodes[unit]])
                predicted['laplacian_original_osm'] = float(original.estimate(at)[nodes[unit]])
                here = np.array(stations[unit]['location'] and [stations[unit]['location']['lon'], stations[unit]['location']['lat']])
                air = np.array([math.hypot((stations[u]['location']['lon'] - here[0]) * KX,
                                           (stations[u]['location']['lat'] - here[1]) * KY) for u in others])
                water = np.array([along[place[unit], place[u]] for u in others])
                water[water > MAX_STATION_KM] = np.inf
                predicted['air_idw'] = back(idw(air, left))
                predicted['graph_idw2'] = back(idw(water, left, 2))
            chainage = stations[unit].get('chainage_km')
            if chainage is not None:
                predicted['linear_chainage'] = linear(chainage, [(stations[u]['chainage_km'], values[u])
                                                                 for u in others if stations[u].get('chainage_km') is not None])
            yield dict(day=day, station=unit, measured=round(measured, 4),
                       **{m: '' if not math.isfinite(v) else round(v, 4) for m, v in predicted.items()})


def score(rows, method, common):
    used = [r for r in common if r[method] != '']
    if not used:
        return None
    measured = np.array([r['measured'] for r in used])
    predicted = np.array([r[method] for r in used])
    out = dict(method=method, estimated=int(sum(r[method] != '' for r in rows)), cases=len(rows), scored=len(used),
               mae_g_l=round(float(np.abs(predicted - measured).mean()), 3),
               bias_g_l=round(float((predicted - measured).mean()), 3))
    for mark in (1, 4):
        high = measured >= mark
        out[f'missed_{mark}'] = f'{int((high & (predicted < mark)).sum())}/{int(high.sum())}'
        out[f'false_{mark}'] = f'{int((~high & (predicted >= mark)).sum())}/{int((~high).sum())}'
    return out


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--since', help='score only readings from this day (after the lock date)')
    parser.add_argument('--until', default='2026-12-25')
    args = parser.parse_args()
    graph = canal_salinity.load_graph()
    original = original_network(graph)
    stations = station_research.snapshot()['stations']
    days = readings()
    periods = ([('after_lock', args.since, args.until)] if args.since else
               [('old_season', '2024-11-01', '2026-05-31'), ('new_readings', '2026-10-30', LOCKED)])
    OUT.mkdir(parents=True, exist_ok=True)
    predictions, metrics, restored = [], [], []
    for period, first, last in periods:
        rows = list(cases(graph, original, stations, days, first, last))
        predictions += [dict(period=period, **r) for r in rows]
        # the chainage line only exists where two stations bracket the place, so it is not part of the common set
        common = [r for r in rows if all(r[m] != '' for m in METHODS[:3])]
        for method in METHODS:
            shared = dict(linear_chainage=rows, laplacian_original_osm=[r for r in common if r['laplacian_original_osm'] != ''])
            line = score(rows, method, shared.get(method, common))
            if line:
                metrics.append(dict(period=period, **line))
        # the reviewed network on exactly the cases the original one could estimate, and what the joins add
        line = score(rows, 'laplacian', [r for r in common if r['laplacian_original_osm'] != ''])
        if line:
            metrics.append(dict(period=period, **dict(line, method='laplacian_on_original_cases')))
        for unit in sorted({r['station'] for r in rows}):
            added = sum(r['station'] == unit and r['laplacian'] != '' and r['laplacian_original_osm'] == '' for r in rows)
            if added:
                restored.append(dict(period=period, station=unit, restored_cases=added))
    suffix = '_after_lock' if args.since else ''
    for name, table in ((f'predictions{suffix}.csv', predictions), (f'metrics{suffix}.csv', metrics),
                        (f'restored_by_links{suffix}.csv', restored or [dict(period='', station='', restored_cases=0)])):
        if not table:
            print('no cases')
            return
        with (OUT / name).open('w', newline='', encoding='utf-8') as handle:
            writer = csv.DictWriter(handle, fieldnames=list(table[0]), lineterminator='\n')
            writer.writeheader()
            writer.writerows(table)
    (OUT / f'protocol{suffix}.json').write_text(json.dumps(dict(
        locked_on=LOCKED, rule=RULE, method='sqrt(S) = a + b*D (b<=0) plus Laplacian of the station residuals on the canal graph',
        max_station_km=MAX_STATION_KM, min_stations=MIN_STATIONS, periods=periods, variable='07h salinity, g/L',
        network=json.loads((canal_salinity.GRAPH / 'manifest.json').read_text(encoding='utf-8'))['files_sha256']),
        ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    for line in metrics + restored:
        print(line)


if __name__ == '__main__':
    main()
