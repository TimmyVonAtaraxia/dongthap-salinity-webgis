"""Geometry-only check of every location candidate against the existing GRIT subset (read-only).

Independent of any observation series and of the interpolation benchmark: distance to river centre line, snapped
branch, network km to the nearest coastal outlet, parallel-branch snap risk, and network distance to the entity
representative and to the nearest owner-approved MRC anchor.

Writes outputs/data_acquisition_20261203/round5/location_candidate_geometry.csv
"""
import csv
import math
import sys
from pathlib import Path

import numpy as np
from scipy.sparse.csgraph import dijkstra

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / 'outputs/spatial/spatial_audit_20261201'))
import audit_coverage as ac  # noqa: E402  (GPKG reader / Network from the 01/12/2026 spatial audit; read-only use)

import build_station_entities as be  # noqa: E402
import station_entity_model as model  # noqa: E402

ac.GPKG = ROOT / 'outputs/spatial/grit_delta_network_20261029/grit_lower_mekong_subset.gpkg'
OUT = model.R5 / 'location_candidate_geometry.csv'
PARALLEL_RISK_KM = 1.0


def snap_all(lines, lon, lat):
    """Per-line nearest point; returns list of (offset_km, line_index, along_km) sorted by offset."""
    sx, sy = 111.195 * math.cos(math.radians(lat)), 111.195
    res = []
    for li, ln in enumerate(lines):
        pts, acc, best = ln['pts'], 0.0, None
        geo_len = sum(ac.km(*a, *b) for a, b in zip(pts, pts[1:])) or 1e-9
        for a, b in zip(pts, pts[1:]):
            ax, ay = (a[0] - lon) * sx, (a[1] - lat) * sy
            dx, dy = (b[0] - a[0]) * sx, (b[1] - a[1]) * sy
            den = dx * dx + dy * dy
            t = 0.0 if den == 0 else max(0.0, min(1.0, -(ax * dx + ay * dy) / den))
            d = math.hypot(ax + t * dx, ay + t * dy)
            seg = ac.km(*a, *b)
            if best is None or d < best[0]:
                best = (d, li, (acc + t * seg) / geo_len * ln['length_km'])
            acc += seg
        if best:
            res.append(best)
    res.sort()
    return res


def main():
    cfg = be.load_config()
    pool = model.load_pool()
    ids = []
    for e in cfg.ENTITIES:
        for cid in ([e['rep']] if e['rep'] else []) + list(e['members']):
            if cid not in ids:
                ids.append(cid)
    APPROVED_ANCHORS = [cid for cid, c in pool.items() if c.review_state == 'OWNER_APPROVED']
    for a in APPROVED_ANCHORS:
        if a not in ids:
            ids.append(a)
    missing = [i for i in ids if i not in pool]
    if missing:
        raise SystemExit(f'candidate ids missing from pool: {missing}')

    lines, nodes = ac.load_grit()
    net = ac.Network(lines, nodes)
    outlets = {n: v for n, v in nodes.items() if v['type'] == 'coastal_outlet' and n in net.idx}
    outlet_list = list(outlets)

    def outlet_label(n):
        names = sorted({ln['name_local'] or ln['name'] for ln in lines if n in (ln['up'], ln['down'])} - {''})
        pt = nodes[n]['pt']
        return f"{'/'.join(names) or 'unnamed'} @({pt[0]:.3f},{pt[1]:.3f})"

    rows, pidx = {}, {}
    for cid in ids:
        c = pool[cid]
        s = snap_all(lines, c.lon, c.lat)
        best = s[0]
        ln = lines[best[1]]
        # alternative snaps: other GRIT lines within PARALLEL_RISK_KM of the best one. Whether that is a REAL
        # parallel-branch risk is decided after network distances exist (different outlet or chainage shift > 3 km).
        alts = [(off, li, al) for off, li, al in s[1:8] if off - best[0] <= PARALLEL_RISK_KM and li != best[1]][:3]
        rows[cid] = dict(candidate_id=cid, lat=c.lat, lon=c.lon, snap_km=round(best[0], 3),
                         grit_line=ln['gid'], grit_name=(ln['name_local'] or ln['name'] or ''),
                         parallel_branch_snap_risk=False, parallel_with='', _alts=alts)
        if best[0] <= 3.0:
            pidx[cid] = net.add_point(best[1], best[2])
            rows[cid]['_alt_idx'] = [(off, lines[li], net.add_point(li, al)) for off, li, al in alts]

    graph = net.matrix()
    onodes = [net.idx[n] for n in outlet_list]
    keys = list(pidx)
    dist = dijkstra(graph, directed=False, indices=[pidx[k] for k in keys])
    for j, cid in enumerate(keys):
        dv = dist[j, onodes]
        k = int(np.argmin(dv))
        if math.isfinite(dv[k]):
            rows[cid]['network_km_to_outlet'] = round(float(dv[k]), 2)
            rows[cid]['nearest_outlet'] = outlet_label(outlet_list[k])
            rows[cid]['_outlet_node'] = outlet_list[k]
    pos = {cid: j for j, cid in enumerate(keys)}
    alt_points = [(cid, a) for cid in keys for a in rows[cid].get('_alt_idx', [])]
    print(f'alternative snaps evaluated: {len(alt_points)}')
    if alt_points:
        adist = dijkstra(graph, directed=False, indices=[a[2] for _, a in alt_points])
        for j, (cid, (off, aln, _pi)) in enumerate(alt_points):
            dv = adist[j, onodes]
            k = int(np.argmin(dv))
            base = rows[cid].get('network_km_to_outlet')
            if math.isfinite(dv[k]) and base is not None:
                shift = float(dv[k]) - base
                if outlet_list[k] != rows[cid]['_outlet_node'] or abs(shift) > 3.0:
                    rows[cid]['parallel_branch_snap_risk'] = True
                    rows[cid]['parallel_with'] = (f"{aln['name_local'] or aln['name'] or 'unnamed'} @{off:.2f} km: "
                                                  f"chainage {dv[k]:.1f} km ({shift:+.1f}), outlet {outlet_label(outlet_list[k])}")

    def net_between(a, b):
        if a in pos and b in pos:
            v = dist[pos[a], pidx[b]]
            return round(float(v), 2) if math.isfinite(v) else None
        return None

    for e in cfg.ENTITIES:
        rep = e['rep']
        for cid in ([rep] if rep else []) + list(e['members']):
            r = rows[cid]
            r['entity_id'] = e['entity_id']
            if rep:
                c, rc = pool[cid], pool[rep]
                r['euclid_km_to_rep'] = round(model.haversine_km(c.lat, c.lon, rc.lat, rc.lon), 4)
                r['network_km_to_rep'] = net_between(cid, rep)
            near = [(net_between(cid, a), a) for a in APPROVED_ANCHORS if net_between(cid, a) is not None]
            near = [x for x in near if x[1] != cid]
            if near:
                v, a = min(near)
                r['nearest_approved_anchor'] = a
                r['network_km_to_nearest_approved_anchor'] = v

    fields = ['entity_id', 'candidate_id', 'lat', 'lon', 'snap_km', 'grit_line', 'grit_name', 'network_km_to_outlet',
              'nearest_outlet', 'parallel_branch_snap_risk', 'parallel_with', 'euclid_km_to_rep', 'network_km_to_rep',
              'nearest_approved_anchor', 'network_km_to_nearest_approved_anchor']
    with open(OUT, 'w', encoding='utf-8', newline='') as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction='ignore')
        w.writeheader()
        for e in cfg.ENTITIES:
            for cid in ([e['rep']] if e['rep'] else []) + list(e['members']):
                w.writerow(rows[cid])
    print(f'wrote {OUT} ({len(ids)} candidates)')


if __name__ == '__main__':
    main()
