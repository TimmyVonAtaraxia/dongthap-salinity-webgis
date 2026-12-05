"""How much do stored model values add to the daily map, and how wrong is the result? Read-only, no fitting.

For every date with stored out-of-sample predictions: anchor counts and supported length (observed, model, combined),
and leave-one-station-out end-to-end error of the interpolated value at a held-out observed station, using observed,
model or mixed neighbours. Fixed configurations only; nothing is selected per station.
Outputs: outputs/map_anchors_20261205/{coverage.csv,loso.csv,summary.json}
"""
import csv
import json
import math
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from backend.services import station_research as research  # noqa: E402

OUT = ROOT / 'outputs/map_anchors_20261205'
TYPES = ('at_07h', 'daily_max_2peaks', 'max_to_morning')
RUNS = [(config, model) for config in ('M1', 'M2', 'M3', 'M5') for model in ('RF', 'MLP')]
HORIZONS = (1, 3, 7)
PEAK_G_L = 4.0


def chain(values, stations, pairs):
    """Adjacent connected anchors of one system, the same walk as the map layer."""
    ordered = sorted(values, key=lambda u: stations[u]['chainage_km'])
    out, i = [], 0
    while i < len(ordered) - 1:
        for j in range(i + 1, len(ordered)):
            if (ordered[i], ordered[j]) in pairs or (ordered[j], ordered[i]) in pairs:
                out.append((ordered[i], ordered[j]))
                i = j
                break
        else:
            i += 1
    return out


def by_system(values, stations):
    groups = defaultdict(dict)
    for unit, value in values.items():
        station = stations.get(unit)
        if station and research._is_anchor(station, 'all'):
            groups[station['river_system']][unit] = value
    return groups


def estimate_at(unit, others, stations, pairs):
    """Linear estimate at `unit` from the nearest connected neighbours on both sides, or None."""
    x = stations[unit]['chainage_km']
    linked = lambda a, b: (a, b) in pairs or (b, a) in pairs
    below = sorted((u for u in others if stations[u]['chainage_km'] < x and linked(u, unit)),
                   key=lambda u: -stations[u]['chainage_km'])
    above = sorted((u for u in others if stations[u]['chainage_km'] > x and linked(u, unit)),
                   key=lambda u: stations[u]['chainage_km'])
    for left in below:
        for right in above:
            if linked(left, right):
                x0, x1 = stations[left]['chainage_km'], stations[right]['chainage_km']
                return others[left] + (x - x0) / (x1 - x0) * (others[right] - others[left])
    return None


def metrics(rows, key):
    pairs = [(r['observed_g_l'], r[key]) for r in rows if r.get(key) is not None]
    if not pairs:
        return {'n': 0}
    peaks = [(y, p) for y, p in pairs if y >= PEAK_G_L]
    return {'n': len(pairs), 'mae_g_l': round(sum(abs(p - y) for y, p in pairs) / len(pairs), 4),
            'rmse_g_l': round(math.sqrt(sum((p - y) ** 2 for y, p in pairs) / len(pairs)), 4),
            'peaks': len(peaks), 'missed_peaks': sum(p < PEAK_G_L for _, p in peaks)}


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    data = research.snapshot()
    stations = data['stations']
    pairs_by_system = {s: {(p['a'], p['b']) for p in info['pairs']} for s, info in data['systems'].items()}
    coverage, loso, summary = [], [], []
    for observation_type in TYPES:
        observed_all = {d: {u: v[0] for u, v in values.items()}
                        for d, values in research._daily_values(data, observation_type).items()}
        for config, model in RUNS:
            for h in HORIZONS:
                modeled_all = research.model_values(observation_type, config, model, h)
                if not modeled_all:
                    continue
                dist = {k: defaultdict(int) for k in ('observed', 'model', 'combined')}
                added, km = set(), defaultdict(float)
                cases = []
                for day in sorted(modeled_all):
                    observed = observed_all.get(day, {})
                    modeled = modeled_all[day]
                    sets = {'observed': observed, 'model': modeled, 'combined': {**modeled, **observed}}
                    for name, values in sets.items():
                        groups = by_system(values, stations)
                        dist[name][min(max((len(g) for g in groups.values()), default=0), 6)] += 1
                        for system, group in groups.items():
                            km[name] += sum(stations[b]['chainage_km'] - stations[a]['chainage_km']
                                            for a, b in chain(group, stations, pairs_by_system.get(system, set())))
                    added |= {u for u in by_system(modeled, stations).values() for u in u if u not in observed}
                    for system, group in by_system(observed, stations).items():
                        pairs = pairs_by_system.get(system, set())
                        model_group = by_system(modeled, stations).get(system, {})
                        for unit, value in group.items():
                            rest = {u: v for u, v in group.items() if u != unit}
                            rest_model = {u: v for u, v in model_group.items() if u != unit}
                            row = {'type': observation_type, 'config': config, 'model': model, 'h': h, 'date': day,
                                   'station': unit, 'observed_g_l': value * research.TO_G_L}
                            for key, others in (('interp_observed', rest), ('interp_model', rest_model),
                                                ('interp_mixed', {**rest_model, **rest})):
                                got = estimate_at(unit, others, stations, pairs)
                                row[key] = None if got is None else got * research.TO_G_L
                            row['direct_model'] = modeled.get(unit, None) and modeled[unit] * research.TO_G_L
                            if any(row[k] is not None for k in ('interp_observed', 'interp_model', 'interp_mixed')):
                                cases.append(row)
                days = len(modeled_all)
                for name in dist:
                    coverage.append({'type': observation_type, 'config': config, 'model': model, 'h': h, 'basis': name,
                                     'days': days, **{f'days_{n}{"plus" if n == 6 else ""}_anchors': dist[name][n] for n in range(7)},
                                     'days_2plus': sum(v for k, v in dist[name].items() if k >= 2),
                                     'mean_supported_km_per_day': round(km[name] / days, 2),
                                     'stations_added_by_model': len(added) if name == 'combined' else 0})
                common = [r for r in cases if all(r[k] is not None for k in ('interp_observed', 'interp_model', 'interp_mixed', 'direct_model'))]
                for scope, rows in (('own_cases', cases), ('common_cases', common)):
                    for key in ('interp_observed', 'interp_model', 'interp_mixed', 'direct_model'):
                        summary.append({'type': observation_type, 'config': config, 'model': model, 'h': h, 'scope': scope,
                                        'method': key, 'stations': len({r['station'] for r in rows if r.get(key) is not None}),
                                        **metrics(rows, key)})
                loso.extend(cases)

    def write(name, rows):
        with (OUT / name).open('w', encoding='utf-8', newline='') as handle:
            writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)

    write('coverage.csv', coverage)
    write('loso.csv', loso)
    (OUT / 'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding='utf-8')
    for row in coverage:
        if row['config'] == 'M1' and row['model'] == 'RF' and row['h'] == 1:
            print('COV', json.dumps(row))
    for row in summary:
        if row['config'] == 'M1' and row['model'] == 'RF' and row['scope'] == 'common_cases':
            print('ERR', json.dumps(row))


if __name__ == '__main__':
    main()
