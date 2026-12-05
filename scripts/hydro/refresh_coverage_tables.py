"""Correct the yearly coverage tables after the GTSM 2016 and 2018 download (02/12/2026).

simultaneity_matrix_by_year.csv and pairwise_overlap_years.csv were produced before GTSM 2016/2018 existed, so their GTSM column showed 0
for those years and the GTSM overlap rows said 'no overlap with Hull'. This script recomputes ONLY the GTSM column (from the verified
extract files: values = hours x 14 points x 2 variables) and every pair that involves GTSM. All other cells are left exactly as they were.
Before = after for every non-GTSM number; the before/after difference is written to coverage_tables_correction.json.
Run, then rebuild the explorer results store (scripts/hydro/build_explorer_results_store.py).
"""
import json
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / 'outputs/data_acquisition_20261202_private'
GTSM = ROOT / 'data/raw/oceanography/gtsm_reanalysis_v3_mouths_20261202'
COL = 'GTSM_v3_point_hours(14 pts x 2 vars)'
NAME = {'EC (any)': 'EC_rows_all_sources', 'EC dense daily': 'EC_dense_daily_rows(bulletins,ODM)', 'Hull Q': 'HullQ_unique_hours_all_stations', 'Hull WL': 'HullWL_hours_all_stations',
        'FES2022b': 'FES2022b_hours(2 mouths proxies)', 'UHSLC Vung Tau': 'UHSLC_VungTau_hours', 'GTSM v3': COL}


def gtsm_values_by_year():
    manifest = json.loads((GTSM / 'manifest.json').read_bytes())
    import hashlib
    counts = {}
    for f in manifest['files']:
        rel = f['file']
        if not rel.startswith('extract/') or not rel.endswith('.csv'):
            continue
        data = (GTSM / rel).read_bytes()
        if hashlib.sha256(data).hexdigest() != f['sha256']:
            raise SystemExit(f'checksum mismatch: {rel}')
        year = int(rel.split('_hourly_')[1][:4])
        counts[year] = counts.get(year, 0) + data.count(b'\n') - 1
    return counts


def span(years):
    years = sorted(years)
    if not years:
        return '[]'
    if len(years) > 6 and years == list(range(years[0], years[-1] + 1)):
        return f'{years[0]}-{years[-1]} ({len(years)} yrs)'
    return '[' + ', '.join(str(y) for y in years) + ']'


def main():
    m = pd.read_csv(SRC / 'simultaneity_matrix_by_year.csv')
    before = m.set_index('year')[COL].to_dict()
    new = gtsm_values_by_year()
    for year, n in new.items():
        m.loc[m.year == year, COL] = n
    pairs = pd.read_csv(SRC / 'pairwise_overlap_years.csv')
    changed = {}
    for i, r in pairs.iterrows():
        if 'GTSM v3' not in (r.A, r.B):
            continue
        ya = set(m.loc[m[NAME[r.A]] > 0, 'year']); yb = set(m.loc[m[NAME[r.B]] > 0, 'year']); both = ya & yb
        old = (int(r.years_overlap), r.years)
        pairs.loc[i, 'years_overlap'] = len(both); pairs.loc[i, 'years'] = span(both)
        changed[f'{r.A} x {r.B}'] = {'before': old, 'after': (len(both), span(both))}
    m.to_csv(SRC / 'simultaneity_matrix_by_year.csv', index=False)
    pairs.to_csv(SRC / 'pairwise_overlap_years.csv', index=False)
    (SRC / 'coverage_tables_correction.json').write_text(json.dumps({'gtsm_column_before': {str(k): v for k, v in before.items() if v}, 'gtsm_column_after': {str(k): int(v) for k, v in new.items()},
                                                                      'pairs_changed': changed, 'reason': 'tables were built before the GTSM 2016/2018 download'}, ensure_ascii=False, indent=1), encoding='utf-8')
    print('GTSM years now:', {k: new[k] for k in sorted(new)})
    for k, v in changed.items():
        print(k, v['before'], '->', v['after'])


if __name__ == '__main__':
    sys.exit(main())
