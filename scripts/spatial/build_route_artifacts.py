"""Build committed GRIT route artifacts for the strict daily map (offline tool, never run per request).

Reads the GRIT v1.0 lower-Mekong subset GPKG with sqlite3 (no GIS libraries), builds the routes defined in
D:\\Study\\TLCN-spatial\\scripts\\spatial\\routes.py (shortest undirected GRIT path from a coastal outlet node to
the upstream node of the line on which My Thuan snaps), and writes:

  data/spatial/river_network/routes_v1/network_lines.geojson  every GRIT line of the subset (needed to snap a point to its
                                                 nearest line exactly as B0 did) with route membership and the
                                                 route chainage (km from the outlet) of both line end nodes
  data/spatial/river_network/routes_v1/routes.geojson          one LineString per route, ordered outlet -> terminus, with the
                                                 route chainage of every vertex
  data/spatial/river_network/routes_v1/manifest.json           input SHA-256, outlets, terminus, counts and output SHA-256

The reader, snap and network code is copied from TLCN-spatial scripts/spatial/grit_network.py and routes.py so
that the result is reproducible from this repository alone. The route is a geometric definition used to stop
interpolation across distributaries; it does not prove hydraulic connectivity.

Usage:
  python -I scripts/spatial/build_route_artifacts.py --gpkg <path> [--out data/spatial/river_network/routes_v1]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sqlite3
import struct
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components, dijkstra

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_GPKG = Path(r'D:\Study\TLCN\outputs\spatial\grit_delta_network_20261029\grit_lower_mekong_subset.gpkg')
DEFAULT_OUT = ROOT / 'data/spatial/river_network/routes_v1'
VERSION = 'GRIT_ROUTES_V1_20261201'
ROUTES = {'CUA_TIEU': 330013181, 'CUA_DAI': 330069160}
ROUTE_LABELS = {'CUA_TIEU': 'Cửa Tiểu – Mỹ Tho – Mỹ Thuận', 'CUA_DAI': 'Cửa Đại – Mỹ Tho – Mỹ Thuận'}
TERMINUS_POINT = (105.9263229, 10.27532005)  # My Thuan, MRC 019804


# ---- copied from TLCN-spatial scripts/spatial/grit_network.py (unchanged logic) ----
def km(lon1, lat1, lon2, lat2):
    p1, p2, dl, dp = map(math.radians, (lat1, lat2, lon2 - lon1, lat2 - lat1))
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 6371.0088 * 2 * math.asin(min(1, math.sqrt(h)))


def wkb_points(blob: bytes):
    if blob[:2] != b'GP':
        raise ValueError('not a GeoPackage geometry')
    flags = blob[3]
    env = {0: 0, 1: 32, 2: 48, 3: 48, 4: 64}[(flags >> 1) & 7]
    wkb = blob[8 + env:]
    order = '<' if wkb[0] == 1 else '>'
    gtype = struct.unpack(order + 'I', wkb[1:5])[0] % 1000
    if gtype == 1:
        return [struct.unpack(order + 'dd', wkb[5:21])]
    if gtype == 2:
        n = struct.unpack(order + 'I', wkb[5:9])[0]
        return [struct.unpack(order + 'dd', wkb[9 + 16 * i:25 + 16 * i]) for i in range(n)]
    raise ValueError(f'unsupported geometry type {gtype}')


def geodesic_length(pts):
    return sum(km(*a, *b) for a, b in zip(pts, pts[1:]))


def load_grit(path: Path):
    con = sqlite3.connect(f'file:{Path(path).as_posix()}?mode=ro', uri=True)
    srs = {r[0] for r in con.execute('select srs_id from gpkg_geometry_columns')}
    if srs != {4326}:
        raise ValueError(f'unexpected CRS {srs}')
    lines = []
    for gid, geom, up, down, name, length in con.execute(
            'select global_id, geom, upstream_node_id, downstream_node_id, name, length from lines order by global_id'):
        pts = wkb_points(geom)
        lines.append(dict(gid=gid, pts=pts, up=up, down=down, name=name or '', geo_km=geodesic_length(pts),
                          length_km=float(length) / 1000.0))
    con.close()
    return lines


def snap(lines, lon, lat):
    """Nearest point on any line (local equirectangular). Returns (offset_km, line_index, along_km)."""
    sx, sy = 111.195 * math.cos(math.radians(lat)), 111.195
    best = None
    for li, ln in enumerate(lines):
        pts, acc, geo = ln['pts'], 0.0, ln['geo_km'] or 1e-9
        for a, b in zip(pts, pts[1:]):
            ax, ay = (a[0] - lon) * sx, (a[1] - lat) * sy
            dx, dy = (b[0] - a[0]) * sx, (b[1] - a[1]) * sy
            den = dx * dx + dy * dy
            t = 0.0 if den == 0 else max(0.0, min(1.0, -(ax * dx + ay * dy) / den))
            d = math.hypot(ax + t * dx, ay + t * dy)
            seg = km(*a, *b)
            if best is None or d < best[0]:
                best = (d, li, (acc + t * seg) / geo * ln['length_km'])
            acc += seg
    return best


class Network:
    def __init__(self, lines):
        self.lines = lines
        ids = sorted({ln['up'] for ln in lines} | {ln['down'] for ln in lines})
        self.idx = {n: i for i, n in enumerate(ids)}

    def matrix(self):
        best = {}
        for ln in self.lines:
            a, b = self.idx[ln['up']], self.idx[ln['down']]
            key = (min(a, b), max(a, b))
            best[key] = min(best.get(key, math.inf), max(ln['length_km'], 1e-6))
        rows, cols, vals = [], [], []
        for (a, b), v in best.items():
            rows += [a, b]
            cols += [b, a]
            vals += [v, v]
        n = len(self.idx)
        return coo_matrix((vals, (rows, cols)), shape=(n, n)).tocsr()


# ---- copied from TLCN-spatial scripts/spatial/routes.py (unchanged logic) ----
def build_routes(lines, routes=ROUTES, terminus_point=TERMINUS_POINT):
    net = Network(lines)
    g = net.matrix()
    _, li_t, _ = snap(lines, *terminus_point)
    terminus = lines[li_t]['up']
    inv = {i: n for n, i in net.idx.items()}
    edge = {}
    for li, ln in enumerate(lines):
        key = (min(net.idx[ln['up']], net.idx[ln['down']]), max(net.idx[ln['up']], net.idx[ln['down']]))
        if key not in edge or ln['length_km'] < lines[edge[key]]['length_km']:
            edge[key] = li
    out = {}
    for rid, outlet in routes.items():
        dist, pred = dijkstra(g, directed=False, indices=net.idx[outlet], return_predecessors=True)
        t = net.idx[terminus]
        if not math.isfinite(dist[t]):
            raise ValueError(f'route {rid}: terminus unreachable')
        path, k = [t], t
        while k != net.idx[outlet]:
            k = int(pred[k])
            path.append(k)
        path.reverse()
        rl = {}
        order = []
        for a, b in zip(path, path[1:]):
            li = edge[(min(a, b), max(a, b))]
            ln = lines[li]
            ka, kb = float(dist[a]), float(dist[b])
            up_km, down_km = (ka, kb) if net.idx[ln['up']] == a else (kb, ka)
            rl[li] = (up_km, down_km)
            order.append(li)
        out[rid] = dict(lines=rl, order=order, outlet=outlet, terminus=inv[t], length_km=float(dist[t]))
    return out, net, g


# ---- artifact writers ----
def vertex_along_km(line):
    """Distance of each vertex from pts[0], on the GRIT `length` scale used by snap()."""
    acc, geo, out = 0.0, line['geo_km'] or 1e-9, [0.0]
    for a, b in zip(line['pts'], line['pts'][1:]):
        acc += km(*a, *b)
        out.append(acc / geo * line['length_km'])
    return out


def route_vertex_chainage(up_km, down_km, along):
    return up_km + (along if down_km >= up_km else -along)


def sha256(path: Path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b''):
            digest.update(chunk)
    return digest.hexdigest()


def build(gpkg: Path, out: Path):
    lines = load_grit(gpkg)
    routes, net, g = build_routes(lines)
    _, labels = connected_components(g, directed=False)
    membership = defaultdict(dict)
    for rid, route in routes.items():
        for li, ends in route['lines'].items():
            membership[li][rid] = [round(ends[0], 9), round(ends[1], 9)]
    features = []
    for li, ln in enumerate(lines):
        features.append(dict(type='Feature', id=int(ln['gid']), geometry=dict(
            type='LineString', coordinates=[[float(x), float(y)] for x, y in ln['pts']]),
            properties=dict(line_index=li, grit_gid=int(ln['gid']), name=ln['name'], up_node=int(ln['up']),
                            down_node=int(ln['down']), length_km=ln['length_km'], geo_km=ln['geo_km'],
                            component=int(labels[net.idx[ln['up']]]),
                            routes=membership.get(li, {}))))
    route_features = []
    for rid, route in routes.items():
        coords, chain, line_gids = [], [], []
        for li in route['order']:
            ln = lines[li]
            up_km, down_km = route['lines'][li]
            along = vertex_along_km(ln)
            pts = list(zip(ln['pts'], along))
            # Walk every line from the outlet side towards the terminus.
            if route_vertex_chainage(up_km, down_km, along[-1]) < up_km:
                pts.reverse()
            for (pt, a) in pts:
                ch = route_vertex_chainage(up_km, down_km, a)
                if coords and abs(chain[-1] - ch) < 1e-9 and coords[-1] == [float(pt[0]), float(pt[1])]:
                    continue
                coords.append([float(pt[0]), float(pt[1])])
                chain.append(round(ch, 9))
            line_gids.append(int(ln['gid']))
        if any(b < a - 1e-6 for a, b in zip(chain, chain[1:])):
            raise ValueError(f'route {rid}: chainage is not monotonic')
        route_features.append(dict(type='Feature', id=rid, geometry=dict(type='LineString', coordinates=coords),
                                   properties=dict(route_id=rid, label=ROUTE_LABELS[rid], outlet_node=route['outlet'],
                                                   terminus_node=int(route['terminus']),
                                                   length_km=route['length_km'], chainage_km=chain,
                                                   chainage_origin='COASTAL_OUTLET_NODE',
                                                   line_gids_from_outlet=line_gids)))
    out.mkdir(parents=True, exist_ok=True)
    network_path, routes_path = out / 'network_lines.geojson', out / 'routes.geojson'
    network_path.write_text(json.dumps(dict(type='FeatureCollection', features=features),
                                       ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    routes_path.write_text(json.dumps(dict(type='FeatureCollection', features=route_features),
                                      ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    manifest = dict(
        version=VERSION, created_at_utc=datetime.now(timezone.utc).isoformat(timespec='seconds'),
        builder='scripts/spatial/build_route_artifacts.py',
        source=dict(path=str(gpkg), sha256=sha256(gpkg), crs='EPSG:4326', grit_version='GRIT v1.0 (Zenodo 17435232)',
                    line_count=len(lines)),
        definition=('Route = shortest undirected GRIT path (edge weight = GRIT length attribute) from a coastal outlet '
                    'node to the upstream node of the line on which My Thuan snaps. A point is on a route when the '
                    'GRIT line it snaps to is on the path; chainage = km along the path from the outlet. '
                    'Geometric definition only; not proof of hydraulic connectivity.'),
        outlets={rid: dict(node=node, status='PROVISIONAL_NEAREST_GRIT_COASTAL_OUTLET') for rid, node in ROUTES.items()},
        terminus=dict(point_lon_lat=list(TERMINUS_POINT), node=int(next(iter(routes.values()))['terminus'])),
        routes={rid: dict(length_km=r['length_km'], line_count=len(r['lines']), label=ROUTE_LABELS[rid])
                for rid, r in routes.items()},
        along_scale='vertex distance = geodesic distance along the polyline scaled to the GRIT length attribute',
        outputs={p.name: sha256(p) for p in (network_path, routes_path)},
    )
    (out / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    return manifest


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--gpkg', type=Path, default=DEFAULT_GPKG)
    parser.add_argument('--out', type=Path, default=DEFAULT_OUT)
    args = parser.parse_args(argv)
    manifest = build(args.gpkg, args.out)
    print(json.dumps(manifest['routes'], ensure_ascii=True, indent=2))
    return 0


if __name__ == '__main__':
    sys.exit(main())
