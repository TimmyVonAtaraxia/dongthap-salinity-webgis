"""Profile of the already-held GFZ Son Doc salinity series (DOI 10.5880/GFZ.4.4.2024.004, CC BY 4.0) and its real time overlap with other project series.
Reads existing files only; writes a separate historical research table (NOT ec_unified).
Daily rule (research choice, stated in the output): a day gives DAILY_MAX_OBSERVED with >= 6 samples spanning >= 18 h; DAILY_MEAN with >= 12 samples
(the sampling is 2-hourly when complete). Time zone is assumed UTC+7: the source does not declare it.
Run: python -X utf8 scripts/data_acquisition/profile_sondoc.py   (pandas)"""
import json
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / 'data/research/source_discovery/research_tls_20261010_215230/sondoc_observations.csv'
OUT = ROOT / 'data/staging/sondoc_20261203'


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    d = pd.read_csv(SRC)
    d['t'] = pd.to_datetime(d['observed_at'].str[:19])
    d['date'] = d['t'].dt.date
    g = d.groupby('date')
    day = pd.DataFrame({'n': g.size(), 'span_h': (g['t'].max() - g['t'].min()).dt.total_seconds() / 3600, 'max_g_L': g['salinity_g_per_l'].max(), 'mean_g_L': g['salinity_g_per_l'].mean().round(3)})
    day['max_eligible'] = (day['n'] >= 6) & (day['span_h'] >= 18)
    day['mean_eligible'] = day['n'] >= 12
    day.index = pd.to_datetime(day.index)
    table = day.reset_index(names='date')
    table.insert(0, 'station_code', 'GFZ_SONDOC')
    table.loc[~table['max_eligible'], 'max_g_L'] = None
    table.loc[~table['mean_eligible'], 'mean_g_L'] = None
    table['date'] = table['date'].dt.date
    table['time_zone_status'] = 'ASSUMED_UTC+7'
    table['licence'] = 'CC BY 4.0'
    table.to_csv(OUT / 'sondoc_daily_research.csv', index=False, encoding='utf-8-sig')
    months = day.groupby([day.index.year, day.index.month]).size()
    dry = []
    for year in sorted(set(day.index.year)):
        have = day[(day.index >= f'{year}-01-01') & (day.index <= f'{year}-05-31')]
        total = len(pd.date_range(f'{year}-01-01', f'{year}-05-31'))
        dry.append({'year': year, 'dry_season_days_with_data_Jan_May': len(have), 'of_days': total, 'max_eligible_days': int(have['max_eligible'].sum())})
    pd.DataFrame(dry).to_csv(OUT / 'sondoc_dry_season_coverage.csv', index=False, encoding='utf-8-sig')

    eligible = set(day.index[day['max_eligible']].date)
    years = {y: sum(1 for x in eligible if x.year == y) for y in (2016,)}
    # overlap with other project series: counted from the files themselves
    uni = pd.read_csv(ROOT / 'data/derived/ec_unified_20261129/ec_unified.csv')
    mrc = uni[uni['source_id'].str.startswith('mrc')]
    mrc_dates = {s: set(pd.to_datetime(x['observation_date']).dt.date) for s, x in mrc.groupby('station')}
    old = pd.read_csv(ROOT / 'data/raw/observations/bulletins_2016_2020_20261129/observed_salinity.csv')
    cols = list(old.columns)
    datecol = next((c for c in cols if 'date' in c.lower()), None)
    old_dates = set(pd.to_datetime(old[datecol], errors='coerce').dropna().dt.date) if datecol else set()
    overlap = {
        'mrc_same_day_with_sondoc_data': {s: len(v & set(day.index.date)) for s, v in mrc_dates.items()},
        'mrc_same_day_with_sondoc_max_eligible': {s: len(v & eligible) for s, v in mrc_dates.items()},
        'bulletins_2016_2020_columns': cols,
        'bulletins_2016_2020_same_days': len(old_dates & set(day.index.date)),
        'sondoc_max_eligible_days_in_2016_(Hull_and_GTSM_year)': years[2016],
        'sondoc_last_day': str(day.index.max().date()),
    }
    info = {'rows': len(d), 'first': str(d['t'].min()), 'last': str(d['t'].max()), 'days_with_data': len(day), 'days_max_eligible': int(day['max_eligible'].sum()), 'days_mean_eligible': int(day['mean_eligible'].sum()),
            'months_with_data': len(months), 'samples_per_day': {str(k): int(v) for k, v in day['n'].value_counts().sort_index().items()}, 'sampling_hours': {str(k): int(v) for k, v in d['t'].dt.hour.value_counts().sort_index().items()},
            'years_with_data': sorted(int(y) for y in set(day.index.year)), 'coordinates_published': {'lat': 10.06425, 'lon': 106.45747, 'source': 'GFZ data description'}, 'licence': 'CC BY 4.0', 'overlap': overlap}
    (OUT / 'sondoc_profile.json').write_text(json.dumps(info, ensure_ascii=False, indent=1), encoding='utf-8')
    print(json.dumps({k: v for k, v in info.items() if k not in ('sampling_hours',)}, ensure_ascii=False)[:2600])


if __name__ == '__main__':
    main()
