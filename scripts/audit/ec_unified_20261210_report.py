"""Count newly available records and unique station-days in deterministic source order."""
import csv
import json
from collections import Counter
from pathlib import Path
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / 'data/derived/ec_unified_20261210/ec_unified.csv'
OUT = ROOT / 'outputs/ec_unified_20261210_validation'


def main():
    OUT.mkdir(exist_ok=True, parents=True)
    with DATA.open(encoding='utf-8', newline='') as stream:
        rows = list(csv.DictReader(stream))
    seen = {(r['unit'], r['day']) for r in rows if r['record_origin'] == 'base_snapshot'}
    baseline_days = len(seen)
    counts = Counter()
    days = Counter()
    station_counts = Counter()
    station_days = Counter()
    order = ('older_release', 'staging_supplement', 'user_csv', 'public_http')
    for origin in order:
        for r in rows:
            if r['record_origin'] != origin:
                continue
            key = (origin, r['source_dataset'], r['day'][:4])
            station_key = (*key, r['unit'])
            counts[key] += 1
            station_counts[station_key] += 1
            day_key = (r['unit'], r['day'])
            if day_key not in seen:
                seen.add(day_key)
                days[key] += 1
                station_days[station_key] += 1
    fields = ('origin', 'source', 'station', 'year', 'new_rows', 'new_station_days')
    with (OUT / 'growth_by_source_station_year.csv').open('w', encoding='utf-8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, lineterminator='\n')
        writer.writeheader()
        for (origin, source, year, station), n in sorted(station_counts.items()):
            writer.writerow(dict(origin=origin, source=source, station=station, year=year,
                                 new_rows=n, new_station_days=station_days[(origin, source, year, station)]))
    totals = [dict(origin=o, source=s, year=y, new_rows=n, new_station_days=days[(o, s, y)])
              for (o, s, y), n in sorted(counts.items())]
    result = dict(baseline_rows=sum(r['record_origin'] == 'base_snapshot' for r in rows), baseline_station_days=baseline_days,
                  final_rows=len(rows), final_station_days=len(seen), added_rows=len(rows)-sum(r['record_origin'] == 'base_snapshot' for r in rows),
                  added_station_days=len(seen)-baseline_days, by_source_year=totals)
    (OUT / 'growth_summary.json').write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    # Reproduce the 9 December historical estimate gate: one-day origin, own
    # reading no older than seven calendar days. This explains every skipped day.
    previous = ROOT / 'outputs/integration_delivery_20261204/trained_daily/20261209T211950274235Z'
    targets = pd.read_csv(previous / 'input_targets.csv.gz', parse_dates=['date'])
    targets = targets[targets.target_type.eq('app_dmax')]
    reasons = Counter()
    by_station = Counter()
    for station, group in targets.groupby('station_id'):
        observed_days = set(group.date)
        for target in pd.date_range(group.date.min(), group.date.max()):
            origin = target - pd.Timedelta(days=1)
            prior = [day for day in observed_days if day <= origin]
            if not prior:
                reason = 'NO_PRIOR_READING'
            elif (origin - max(prior)).days > 7:
                reason = 'LAST_READING_OLDER_THAN_7_DAYS'
            else:
                reason = 'ELIGIBLE'
            reasons[reason] += 1
            by_station[(station, reason)] += 1
    result['historical_estimate_audit'] = dict(reasons=dict(reasons), by_station=[dict(station=s, reason=r, days=n)
                                                                     for (s,r),n in sorted(by_station.items())])
    (OUT / 'growth_summary.json').write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
