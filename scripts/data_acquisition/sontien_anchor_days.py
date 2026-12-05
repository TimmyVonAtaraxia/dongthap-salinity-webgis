"""Song Tien: days with >=5 compatible anchors under configuration D (expanded location policy + canonical entities).

For each (statistic group, date): the actual anchors, chainage (GRIT network km to outlet), observation type, parameter, gaps,
link quality, metadata conflicts, interpolation support, and a hydrological-route check (do the anchors lie on the same
GRIT route or only share the label "Song Tien"?). Also COUNTS leave-one-station-out cases (no errors are computed here, no
parameter is chosen on observed values). Read-only; writes round5/sontien_*.csv
"""
import itertools
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.sparse.csgraph import dijkstra

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / 'outputs/spatial/spatial_audit_20261201'))
import audit_coverage as ac  # noqa: E402
import station_entity_model as m  # noqa: E402
import station_geometry_check as gc  # noqa: E402

ac.GPKG = ROOT / 'outputs/spatial/grit_delta_network_20261029/grit_lower_mekong_subset.gpkg'
R5 = m.R5
EXP = ('STRICT', 'RESEARCH', 'RESEARCH_CANDIDATE')
ROUTE_TOL_KM = 3.0  # network distance vs |chainage difference|: heuristic screening tolerance, fixed before looking at errors

df = pd.read_csv(R5 / 'observations_candidate.csv', low_memory=False)
df = df[~df.quality_flag.astype(str).str.startswith('IDENTITY_CONFLICT')]
df = df[(df.branch == 'Sông Tiền') & df.coordinate_tier.isin(EXP) & df.observation_class.isin(['B', 'C']) & df.support_km.notna() & (df.support_km.astype(str) != '')].copy()
df['unit'] = np.where(df.canonical_entity_id.fillna('') != '', df.canonical_entity_id, df.source_station_id)
df['support_km'] = pd.to_numeric(df.support_km)
df['group'] = df.observation_class + '|' + df.statistic + '|' + df.parameter_family
ents = pd.read_csv(R5 / 'station_entities.csv').set_index('entity_id')
pool = m.load_pool()
v5 = {r['location_id']: r for r in pd.read_csv(m.V5, dtype=str).fillna('').to_dict('records')}

# ---- anchor units: coordinate, route metadata
units = {}
for u, g in df.groupby('unit'):
    r0 = g.iloc[0]
    if u in ents.index:
        cid = ents.loc[u, 'representative_candidate_id']
        c = pool[cid]
    else:
        cand = [x for x in pool.values() if x.source_key == 'station_location_v5' and x.name == u and x.review_state == 'OWNER_APPROVED']
        c = cand[0]
        cid = c.candidate_id
    row = v5.get(c.source_station_id, {}) if c.source_key == 'station_location_v5' else {}
    units[u] = dict(unit=u, candidate_id=cid, lat=c.lat, lon=c.lon, tier=g.coordinate_tier.mode().iloc[0], chainage_km=float(g.support_km.median()),
                    chainage_basis='GRIT_NETWORK', coord_quality=c.quality, v5_review_state=row.get('review_state', ''), v5_link_status=row.get('link_status', ''),
                    v5_route_condition=row.get('route_condition', ''), branch_link_status=g.branch_link_status.mode().iloc[0],
                    branch_conflict_note=(g.branch_conflict_note.dropna().iloc[0] if g.branch_conflict_note.notna().any() else ''),
                    n_records=len(g), series_link_basis=';'.join(sorted(g.series_link_basis.unique())))

# ---- GRIT geometry: pairwise network distance between anchor points
lines, nodes = ac.load_grit()
net = ac.Network(lines, nodes)
pidx, snap_info = {}, {}
for u, x in units.items():
    s = gc.snap_all(lines, x['lon'], x['lat'])[0]
    snap_info[u] = (round(s[0], 3), lines[s[1]]['name_local'] or lines[s[1]]['name'] or 'unnamed')
    pidx[u] = net.add_point(s[1], s[2])
graph = net.matrix()
order = list(units)
dist = dijkstra(graph, directed=False, indices=[pidx[u] for u in order])
net_d = {(a, b): float(dist[i, pidx[b]]) for i, a in enumerate(order) for b in order}
pair_rows, bad_pairs = [], set()
for a, b in itertools.combinations(order, 2):
    chain = abs(units[a]['chainage_km'] - units[b]['chainage_km'])
    nd = net_d[(a, b)]
    ok = math.isfinite(nd) and abs(nd - chain) <= ROUTE_TOL_KM
    if not ok:
        bad_pairs.add(frozenset((a, b)))
    pair_rows.append(dict(anchor_a=a, anchor_b=b, chainage_diff_km=round(chain, 2), network_km_between=round(nd, 2) if math.isfinite(nd) else '',
                          route_consistent=ok, note='' if ok else f'network distance differs from chainage difference by >{ROUTE_TOL_KM} km: same label, not demonstrably the same route'))
pd.DataFrame(pair_rows).to_csv(R5 / 'sontien_anchor_pair_route_check.csv', index=False, encoding='utf-8')
for u, x in units.items():
    x['grit_snap_km'], x['grit_line_name'] = snap_info[u]
    x['pairs_inconsistent'] = sum(1 for p in bad_pairs if u in p)
    x['parallel_braid_flag'] = 'BRAID' in x['v5_route_condition'].upper() or 'PARALLEL' in x['v5_route_condition'].upper()
pd.DataFrame(units.values()).sort_values('chainage_km').to_csv(R5 / 'sontien_anchor_units.csv', index=False, encoding='utf-8')

# ---- days with >=5 anchors; LOSO case counting
day_rows, loso = [], []
for (grp, t), g in df.groupby(['group', 'observation_date']):
    a = g.groupby('unit').agg(chain=('support_km', 'median'), value=('value_native', 'mean'), n=('value_native', 'size')).reset_index().sort_values('chain')
    if len(a) < 5:
        continue
    ch = a.chain.values
    gaps = np.diff(ch)
    us = a.unit.tolist()
    inconsistent = any(frozenset((x, y)) in bad_pairs for x, y in itertools.combinations(us, 2))
    braid = [x for x in us if units[x]['parallel_braid_flag']]
    day_rows.append(dict(date=t, group=grp, n_anchors=len(a), anchors=';'.join(f'{x}@{c:.2f}km' for x, c in zip(us, ch)),
                         anchor_tiers=';'.join(units[x]['tier'] for x in us), chainage_min=round(ch.min(), 2), chainage_max=round(ch.max(), 2),
                         support_length_km=round(ch.max() - ch.min(), 2), max_gap_km=round(gaps.max(), 2), min_gap_km=round(gaps.min(), 2),
                         parameter_family=grp.split('|')[2], statistic=grp.split('|')[1], observation_class=grp.split('|')[0],
                         route_consistent_all_pairs=not inconsistent, anchors_on_braid_parallel_branch=';'.join(braid),
                         pending_or_approximate_coordinates=sum(1 for x in us if units[x]['coord_quality'] != 'VERIFIED'),
                         metadata_conflicts=';'.join(x for x in us if units[x]['branch_conflict_note'])))
    for i, held in enumerate(us):
        rest = [(x, c) for j, (x, c) in enumerate(zip(us, ch)) if j != i]
        left = [c for _, c in rest if c < ch[i]]
        right = [c for _, c in rest if c > ch[i]]
        interior = bool(left and right)
        gap = (min(right) - max(left)) if interior else None
        loso.append(dict(group=grp, date=t, held_out=held, remaining_anchors=len(rest), interior=interior, bracket_gap_km=gap,
                         route_consistent=not inconsistent))
days = pd.DataFrame(day_rows).sort_values(['group', 'date'])
days.to_csv(R5 / 'sontien_5plus_anchor_days.csv', index=False, encoding='utf-8')
lo = pd.DataFrame(loso)
summ = []
for grp, g in lo.groupby('group'):
    gi = g[g.interior]
    summ.append(dict(group=grp, days_ge5=g.date.nunique(), loso_cases=len(g), interior_cases=len(gi), extrapolation_cases=len(g) - len(gi),
                     interior_gap_le10km=int((gi.bracket_gap_km <= 10).sum()), interior_gap_le20km=int((gi.bracket_gap_km <= 20).sum()),
                     interior_gap_le10km_route_consistent=int(((gi.bracket_gap_km <= 10) & gi.route_consistent).sum()),
                     distinct_held_out_stations=g.held_out.nunique()))
s = pd.DataFrame(summ)
s.to_csv(R5 / 'sontien_loso_case_counts.csv', index=False, encoding='utf-8')
pd.set_option('display.width', 250)
print(pd.DataFrame(units.values())[['unit', 'tier', 'chainage_km', 'coord_quality', 'v5_link_status', 'v5_route_condition', 'grit_line_name', 'pairs_inconsistent', 'parallel_braid_flag']].sort_values('chainage_km').to_string(index=False))
print(s.to_string(index=False))
print('days rows', len(days), 'distinct dates', days.date.nunique(), 'route-consistent rows', int(days.route_consistent_all_pairs.sum()))
print(days.groupby('group').agg(n=('date', 'size'), mingap=('max_gap_km', 'min'), maxgap=('max_gap_km', 'max'), support=('support_length_km', 'median')).to_string())
