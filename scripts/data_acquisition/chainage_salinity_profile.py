"""WP6: period-max salinity profile by published chainage (distance from river mouth), per branch,
using only the distances already printed in the bulletins. This is a profile of PERIOD MAXIMA across
one bulletin period, never called an instantaneous or daily salinity field. Branches with inconsistent
distance conventions across sources are not combined; the 1935-1942 JICA distances are never placed on
the same axis as these 2026 bulletin distances.
"""
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'outputs/data_acquisition_20261203'
OUT5 = OUT / 'round5'
PRIORITY = ['Cửa Đại', 'Hàm Luông', 'Cổ Chiên', 'Ba Lai', 'Sông Hậu']


def main():
    d = pd.read_csv(OUT / 'period_max_observations.csv')
    d = d[d['km'].notna()].copy()
    d['km'] = d.km.astype(float)
    d['value'] = pd.to_numeric(d.value, errors='coerce')
    d = d[d.river.isin(PRIORITY)]

    rows = []
    for (river, end), g in d.groupby(['river', 'period_end']):
        g = g.sort_values('km')
        gaps = g.km.diff().dropna().tolist()
        rows.append({'river': river, 'period_end': end, 'n_stations': len(g), 'km_min': g.km.min(), 'km_max': g.km.max(),
                     'max_gap_km': max(gaps) if gaps else None, 'value_max': g.value.max(), 'value_max_km': g.loc[g.value.idxmax(), 'km'] if g.value.notna().any() else None,
                     'n_ge_1_permil': int((g.value >= 1).sum()), 'n_ge_4_permil': int((g.value >= 4).sum())})
    profile = pd.DataFrame(rows).sort_values(['river', 'period_end'])
    profile.to_csv(OUT5 / 'chainage_profile_by_branch_period.csv', index=False)

    # change between consecutive bulletin periods on the same branch (not a time series - periods are weeks apart, often with gaps)
    changes = []
    for river, g in profile.groupby('river'):
        g = g.sort_values('period_end').reset_index(drop=True)
        for i in range(1, len(g)):
            prev, cur = g.iloc[i - 1], g.iloc[i]
            changes.append({'river': river, 'period_end_prev': prev.period_end, 'period_end_cur': cur.period_end,
                             'n_stations_prev': prev.n_stations, 'n_stations_cur': cur.n_stations,
                             'value_max_prev': prev.value_max, 'value_max_cur': cur.value_max,
                             'value_max_delta': None if pd.isna(prev.value_max) or pd.isna(cur.value_max) else round(cur.value_max - prev.value_max, 2)})
    pd.DataFrame(changes).to_csv(OUT5 / 'chainage_profile_period_changes.csv', index=False)

    print(profile.to_string(index=False))
    print()
    print('Exceedance totals by branch (station-periods, not stations):')
    print(profile.groupby('river')[['n_ge_1_permil', 'n_ge_4_permil']].sum().to_string())


if __name__ == '__main__':
    main()
