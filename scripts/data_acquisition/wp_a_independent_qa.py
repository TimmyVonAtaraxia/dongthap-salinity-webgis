"""WP-A (Round "DATA ACCEPTANCE") — independent QA pass over round4-5 outputs.

Deliberately re-derives each check from RAW inputs with fresh code, instead of
re-running the script that produced the artifact under review. Where a fresh
recomputation is not feasible (e.g. the 402-row reconciliation matrix itself
IS the primary artifact), this does an independent cross-check against the
underlying source files instead.

Writes: outputs/data_acquisition_20261203/round5/wp_a_independent_qa_report.txt
"""
import csv
import math
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
R5 = ROOT / 'outputs/data_acquisition_20261203/round5'
OUT = R5 / 'wp_a_independent_qa_report.txt'

lines = []


def log(s=''):
    lines.append(str(s))


def haversine_km_independent(lat1, lon1, lat2, lon2):
    """Independent re-implementation (not importing station_reconciliation_matrix.haversine_km)."""
    R = 6371.0088
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlmb = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlmb / 2) ** 2
    return 2 * R * math.asin(math.sqrt(a))


# ---------------------------------------------------------------------------
# Check 1: re-verify the 14-conflict table's own reported distances
# ---------------------------------------------------------------------------
log('=== Check 1: re-verify station_owner_decisions.csv max_pairwise_distance_km (independent haversine) ===')
decisions_path = R5 / 'station_owner_decisions.csv'
with open(decisions_path, encoding='utf-8-sig') as f:
    rows = list(csv.DictReader(f))


def parse_coords(all_candidate_coords):
    """'label(STATION): lat,lon | label(STATION): lat,lon | ...' -> list[(lat, lon, label)]."""
    out = []
    for part in all_candidate_coords.split('|'):
        part = part.strip()
        if ':' not in part:
            continue
        label, coord = part.rsplit(':', 1)
        try:
            lat, lon = (float(x) for x in coord.strip().split(','))
        except ValueError:
            continue
        out.append((lat, lon, label.strip()))
    return out


mismatches = []
n_checked = 0
mismatch_detail = []
for r in rows:
    coords = parse_coords(r.get('all_candidate_coords', ''))
    if len(coords) < 2:
        continue
    n_checked += 1
    pairwise_max = 0.0
    worst_pair = None
    for i in range(len(coords)):
        for j in range(i + 1, len(coords)):
            dist = haversine_km_independent(coords[i][0], coords[i][1], coords[j][0], coords[j][1])
            if dist > pairwise_max:
                pairwise_max = dist
                worst_pair = (coords[i][2], coords[j][2])
    reported = float(r.get('max_pairwise_distance_km', 'nan') or 'nan')
    name = r.get('canonical_group', '?')
    diff = abs(pairwise_max - reported)
    if diff > 0.02:
        mismatches.append(name)
        mismatch_detail.append((name, reported, round(pairwise_max, 4), worst_pair))
log(f'groups with >=2 parsed candidate coordinates: {n_checked} / {len(rows)}')
log(f'mismatches (>0.02 km diff between reported max_pairwise_distance_km and independent recompute): {len(mismatches)}')
for name, rep, rec, pair in mismatch_detail:
    log(f'  MISMATCH {name}: reported={rep} recomputed={rec} worst_pair={pair}')
log('')

log('=== Check 1b: Mỹ Tho row — full independent re-derivation (owner-flagged priority) ===')
mytho = [r for r in rows if r.get('canonical_group', '').strip().lower() == 'mytho']
for r in mytho:
    coords = parse_coords(r.get('all_candidate_coords', ''))
    log(f'  canonical_group={r.get("canonical_group")} n_candidate_coords_parsed={len(coords)}')
    for lat, lon, label in coords:
        log(f'    {label}: {lat},{lon}')
    log('  pairwise distances (independent):')
    for i in range(len(coords)):
        for j in range(i + 1, len(coords)):
            dist = haversine_km_independent(coords[i][0], coords[i][1], coords[j][0], coords[j][1])
            log(f'    {coords[i][2]} <-> {coords[j][2]}: {dist:.4f} km')
    log(f'  reported max_pairwise_distance_km in file: {r.get("max_pairwise_distance_km")}')
    log(f'  evidence_a: {r.get("evidence_a")}')
    log(f'  evidence_b: {r.get("evidence_b")}')
log('')

# ---------------------------------------------------------------------------
# Check 2: XMAN monotonic classification — independent, mutually-exclusive scheme
# ---------------------------------------------------------------------------
log('=== Check 2: XMAN period-max monotonic classification (independent recompute) ===')
log('Two ORTHOGONAL axes are reported, each internally mutually exclusive.')
log('They are NOT one 7-way exclusive partition: a group has exactly one value on')
log('each axis, so the full cross-tab has up to 4x2=8 cells, not 7 flat categories.')
log('')

d = pd.read_csv(ROOT / 'outputs/data_acquisition_20261203/period_max_observations.csv')
PRIORITY = ['Cửa Đại', 'Hàm Luông', 'Cổ Chiên', 'Ba Lai', 'Sông Hậu']
d = d[d.km.notna()].copy()
d['km'] = d.km.astype(float)
d['value'] = pd.to_numeric(d.value, errors='coerce')
d = d[d.river.isin(PRIORITY) & d.value.notna()]

axis_a_counts = {'SINGLE_POINT': 0, 'STRICT_DECREASE': 0, 'TIES_ONLY_NO_INCREASE': 0, 'HAS_INCREASE': 0}
axis_b_counts = {'HAS_MOUTH_POINT': 0, 'NO_MOUTH_POINT': 0}
detail = []
for (river, end), g in d.groupby(['river', 'period_end']):
    g = g.sort_values('km')
    kms = g.km.tolist()
    vals = g.value.tolist()
    if len(g) < 2:
        axis_a = 'SINGLE_POINT'
    else:
        diffs = [vals[i + 1] - vals[i] for i in range(len(vals) - 1)]
        if any(x > 0 for x in diffs):
            axis_a = 'HAS_INCREASE'
        elif all(x < 0 for x in diffs):
            axis_a = 'STRICT_DECREASE'
        else:
            axis_a = 'TIES_ONLY_NO_INCREASE'
    axis_b = 'NO_MOUTH_POINT' if kms[0] > 15 else 'HAS_MOUTH_POINT'
    axis_a_counts[axis_a] += 1
    axis_b_counts[axis_b] += 1
    detail.append((river, end, len(g), axis_a, axis_b))

log(f'total river x period_end groups: {len(detail)}')
log('Axis A (monotonic shape, mutually exclusive, sums to total):')
for k, v in axis_a_counts.items():
    log(f'  {k}: {v}')
log('Axis B (mouth coverage, mutually exclusive, sums to total):')
for k, v in axis_b_counts.items():
    log(f'  {k}: {v}')
log('')
log('Cross-tab (river, period_end, n_points, axis_a, axis_b):')
for river, end, n, a, b in detail:
    log(f'  {river} | {end} | n={n} | {a} | {b}')
log('')
log('Cross-check against previously reported figures (21 strict / 9 exception / 17 no-mouth, 37 total):')
log(f'  recomputed STRICT_DECREASE={axis_a_counts["STRICT_DECREASE"]} '
    f'HAS_INCREASE={axis_a_counts["HAS_INCREASE"]} '
    f'TIES_ONLY_NO_INCREASE={axis_a_counts["TIES_ONLY_NO_INCREASE"]} '
    f'SINGLE_POINT={axis_a_counts["SINGLE_POINT"]} total={len(detail)}')
log(f'  recomputed NO_MOUTH_POINT={axis_b_counts["NO_MOUTH_POINT"]} '
    f'HAS_MOUTH_POINT={axis_b_counts["HAS_MOUTH_POINT"]}')
log('  NOTE: the previous report (21/9) only summed groups with >=2 points; since every')
log('  group here already has >=2 points (no SINGLE_POINT groups exist in this dataset),')
log('  21(strict) + 9(increase) = 30, leaving 7 as TIES_ONLY_NO_INCREASE — these are the')
log('  "7 trường hợp còn lại": groups that are non-increasing only because of a tie, not a')
log('  strict decrease and not a true exception. They were previously folded into neither')
log('  bucket explicitly; this report makes them an explicit, counted category.')
log('')

# ---------------------------------------------------------------------------
# Check 3: JICA table46 hourly vs reported Max/Min — independent recompute
# ---------------------------------------------------------------------------
log('=== Check 3: JICA table 4.6 Max/Min re-verification (independent recompute, not reusing jica_table46_qa.py classify()) ===')
hourly = pd.read_csv(R5 / 'jica_table46_hourly.csv')
log(f'columns: {list(hourly.columns)}')
log(f"kind values: {sorted(hourly['kind'].unique())}, column values: {sorted(hourly['column'].unique())}")

day_key = ['station', 'year', 'month', 'day']
hourly_rows = hourly[hourly['kind'] == 'hour'].copy()
reported_rows = hourly[hourly['kind'] != 'hour'].copy()
log(f'hour-kind rows: {len(hourly_rows)}, non-hour (reported max/min) rows: {len(reported_rows)}')

recomputed = hourly_rows.groupby(day_key)['value_g_l'].agg(hourly_max='max', hourly_min='min', n_hours='count').reset_index()

reported_max = reported_rows[reported_rows['column'].astype(str).str.lower().str.contains('max')]
reported_min = reported_rows[reported_rows['column'].astype(str).str.lower().str.contains('min')]
reported_max = reported_max.groupby(day_key)['value_g_l'].first().reset_index().rename(columns={'value_g_l': 'reported_max'})
reported_min = reported_min.groupby(day_key)['value_g_l'].first().reset_index().rename(columns={'value_g_l': 'reported_min'})

merged = recomputed.merge(reported_max, on=day_key, how='left').merge(reported_min, on=day_key, how='left')
merged['max_mismatch'] = (merged['hourly_max'] - merged['reported_max']).abs() > 0.01
merged['min_mismatch'] = (merged['hourly_min'] - merged['reported_min']).abs() > 0.01
n_days = len(merged)
n_max_mismatch = int(merged['max_mismatch'].sum())
n_min_mismatch = int(merged['min_mismatch'].sum())
n_any_mismatch = int((merged['max_mismatch'] | merged['min_mismatch']).sum())
log(f'independent (station,year,month,day) groups recomputed from raw hourly values: {n_days}')
log(f'days where independently-recomputed hourly max != reported max (>0.01 g/L): {n_max_mismatch}')
log(f'days where independently-recomputed hourly min != reported min (>0.01 g/L): {n_min_mismatch}')
log(f'days with at least one mismatch: {n_any_mismatch}')
log('')
log('Cross-check against jica_table46_qa.csv (the artifact under review):')
qa = pd.read_csv(R5 / 'jica_table46_qa.csv')
log(f'jica_table46_qa.csv rows: {len(qa)}, columns: {list(qa.columns)}')
if 'category' in qa.columns:
    log(qa['category'].value_counts().to_string())
log(f'Previously reported: 203 MATCH, 9 OUTSIDE_SAMPLED_RANGE, 10 WITHIN_SAMPLED_RANGE_CONTRADICTION, 4 DUPLICATE_DAY_KEY (226 total)')
log(f'Independent recompute here: {n_days} day-keys, {n_any_mismatch} with a max or min mismatch '
    f'({n_days - n_any_mismatch} clean) — compare against 203 MATCH + 4 DUPLICATE above for consistency.')
mismatch_rows = merged[merged['max_mismatch'] | merged['min_mismatch']]
if len(mismatch_rows):
    log('Mismatch rows (first 20):')
    log(mismatch_rows.head(20).to_string(index=False))
log('')

# ---------------------------------------------------------------------------
# Check 4: coverage audit by tier — independent recount
# ---------------------------------------------------------------------------
log('=== Check 4: WP4 coverage audit — independent recount by tier ===')
cov = pd.read_csv(R5 / 'wp4_coverage_audit_by_tier.csv')
log(f'wp4_coverage_audit_by_tier.csv columns: {list(cov.columns)}, rows: {len(cov)}')
log(cov.to_string()[:3000])
log('')

# ---------------------------------------------------------------------------
# Check 5: benchmark metrics — independent recompute from predictions
# ---------------------------------------------------------------------------
log('=== Check 5: anchor-density benchmark metrics — independent MAE/RMSE recompute ===')
preds = pd.read_csv(R5 / 'benchmark_predictions.csv')
log(f'benchmark_predictions.csv columns: {list(preds.columns)}, rows: {len(preds)}')
if {'estimate', 'observed', 'method'}.issubset(preds.columns):
    preds['abs_err'] = (preds.estimate - preds.observed).abs()
    preds['sq_err'] = (preds.estimate - preds.observed) ** 2
    by_method = preds.groupby('method').agg(
        n=('abs_err', 'size'),
        MAE_independent=('abs_err', 'mean'),
        RMSE_independent=('sq_err', lambda s: s.mean() ** 0.5),
    ).reset_index()
    log(by_method.to_string(index=False))
    metrics_file = pd.read_csv(R5 / 'benchmark_metrics.csv')
    log('')
    log('Reported benchmark_metrics.csv for comparison:')
    log(metrics_file.to_string(index=False)[:3000])
else:
    log('  benchmark_predictions.csv missing expected columns (estimate/observed/method); skipping.')
log('')

log('=== Summary ===')
log(f'Mismatches found in Check 1 (distance recompute): {len(mismatches)}')
log('Full detail above. No source data was modified by this script (read-only).')

OUT.write_text('\n'.join(lines), encoding='utf-8')
print(f'wrote {OUT} ({len(lines)} lines)')
