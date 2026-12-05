"""WP0 #3: check whether period-max salinity actually decreases monotonically with distance from the
river mouth within each (river, period_end) group, instead of asserting it from eyeballing the table."""
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
PRIORITY = ['Cửa Đại', 'Hàm Luông', 'Cổ Chiên', 'Ba Lai', 'Sông Hậu']

d = pd.read_csv(ROOT / 'outputs/data_acquisition_20261203/period_max_observations.csv')
d = d[d.km.notna()].copy()
d['km'] = d.km.astype(float)
d['value'] = pd.to_numeric(d.value, errors='coerce')
d = d[d.river.isin(PRIORITY) & d.value.notna()]

total = 0
strictly_mono = 0
non_increasing_ok = 0  # allow ties (non-strict monotonic, since two stations can tie)
violations = []
no_mouth_point = []
for (river, end), g in d.groupby(['river', 'period_end']):
    g = g.sort_values('km')
    if len(g) < 2:
        continue
    total += 1
    vals = g.value.tolist()
    kms = g.km.tolist()
    diffs = [vals[i + 1] - vals[i] for i in range(len(vals) - 1)]
    if all(x < 0 for x in diffs):
        strictly_mono += 1
    if all(x <= 0 for x in diffs):
        non_increasing_ok += 1
    else:
        bad = [(kms[i], vals[i], kms[i + 1], vals[i + 1]) for i, x in enumerate(diffs) if x > 0]
        violations.append((river, end, len(g), bad))
    if kms[0] > 15:  # "mouth" taken loosely as within 15 km of the sea in this bulletin's own distances
        no_mouth_point.append((river, end, kms[0]))

print('river-period groups with >=2 points:', total)
print('strictly decreasing (mouth -> inland):', strictly_mono)
print('non-increasing allowing ties:', non_increasing_ok)
print('groups WITH an increase somewhere (exception to "luôn giảm dần"):', len(violations))
for river, end, n, bad in violations:
    print('  EXCEPTION', river, end, 'n=%d' % n, 'increase at:', bad[:3])
print('groups whose first (closest-to-mouth) point is already >15 km from the sea (no true mouth point):', len(no_mouth_point))
for river, end, first_km in no_mouth_point:
    print('  NO_MOUTH_POINT', river, end, 'first_km=%.1f' % first_km)
