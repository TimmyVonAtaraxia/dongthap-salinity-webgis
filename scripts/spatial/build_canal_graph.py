"""Build the reviewed canal network the salinity estimate runs on (plan 16/12, việc 11).

OSM waterways, plus only the joins marked CONFIRMED in data/metadata/spatial/canal_link_review.csv. Distance to the sea is
measured over water on a 250 m grid where crossing land costs ten times as much.

    python scripts/spatial/build_canal_graph.py          # report only
    python scripts/spatial/build_canal_graph.py --write  # write data/derived/canal_graph_v1
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import sys
from pathlib import Path

import numpy as np
from matplotlib.path import Path as Polygon
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components, dijkstra
from scipy.spatial import cKDTree

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from backend.domain.canal_interpolation import KX, KY  # noqa: E402

SOURCE = ROOT / 'data/spatial/river_network/station_streaks_20261210/osm_waterways.json'
LINKS = ROOT / 'data/metadata/spatial/canal_link_review.csv'
PROVINCE = ROOT / 'data/spatial/boundaries/tien_giang_province_63.geojson'
TARGET = ROOT / 'data/derived/canal_graph_v1'
BBOX = (105.7, 107.0, 10.05, 10.7)                      # canals read from OSM
GRID = dict(lon0=105.80, lon1=106.95, lat0=10.10, lat1=10.62, cell_km=0.25)
NEAR_LAND_KM, CELL_REACH_KM, SEGMENT_KM = 1.0, 1.0, 0.5


def read_network():
    elements = json.loads(SOURCE.read_text(encoding='utf-8'))['elements']
    where, edges, lines = {}, set(), []
    for way in elements:
        geometry = way.get('geometry')
        if not geometry or len(way['nodes']) != len(geometry):
            continue
        lines.append([(p['lon'], p['lat']) for p in geometry])
        for node, p in zip(way['nodes'], geometry):
            if BBOX[0] < p['lon'] < BBOX[1] and BBOX[2] < p['lat'] < BBOX[3]:
                where[node] = (p['lon'], p['lat'])
        for a, b in zip(way['nodes'], way['nodes'][1:]):
            if a in where and b in where and a != b:
                edges.add((min(a, b), max(a, b)))
    index = {node: i for i, node in enumerate(sorted(where))}
    nodes = np.array([where[node] for node in sorted(where)])
    return nodes, {(index[a], index[b]) for a, b in edges}, lines


def add_links(nodes, edges):
    """Only confirmed joins; each end is the network node at the recorded coordinate."""
    tree = cKDTree(nodes * (KX, KY))
    added = []
    for row in csv.DictReader(LINKS.open(encoding='utf-8')):
        if row['decision'] != 'CONFIRMED':
            continue
        ends = []
        for side in ('from', 'to'):
            away, node = tree.query((float(row[f'{side}_lon']) * KX, float(row[f'{side}_lat']) * KY))
            if away > 0.02:
                raise SystemExit(f"{row['link_id']}: no canal node at the {side} coordinate")
            ends.append(int(node))
        edges.add((min(ends), max(ends)))
        added.append(row['link_id'])
    return added


def grid_shape():
    return (int((GRID['lat1'] - GRID['lat0']) * KY / GRID['cell_km']),
            int((GRID['lon1'] - GRID['lon0']) * KX / GRID['cell_km']))


def cell_of(points):
    i = ((points[:, 1] - GRID['lat0']) * KY / GRID['cell_km']).astype(int)
    j = ((points[:, 0] - GRID['lon0']) * KX / GRID['cell_km']).astype(int)
    ny, nx = grid_shape()
    return np.clip(i, 0, ny - 1), np.clip(j, 0, nx - 1)


def cell_centres():
    ny, nx = grid_shape()
    jj, ii = np.meshgrid(np.arange(nx), np.arange(ny))
    return np.c_[GRID['lon0'] + (jj.ravel() + .5) * GRID['cell_km'] / KX, GRID['lat0'] + (ii.ravel() + .5) * GRID['cell_km'] / KY]


def province_mask():
    features = json.loads(PROVINCE.read_text(encoding='utf-8'))['features']
    centres = cell_centres()
    land = np.zeros(len(centres), bool)
    for feature in features:
        shape = feature['geometry']
        for ring in ([p[0] for p in shape['coordinates']] if shape['type'] == 'MultiPolygon' else [shape['coordinates'][0]]):
            land |= Polygon(np.array(ring)[:, :2]).contains_points(centres)
    return land.reshape(grid_shape())


def sea_distance(land, lines):
    ny, nx = grid_shape()
    water = np.zeros((ny, nx), bool)
    for line in lines:
        for a, b in zip(line, line[1:]):
            steps = max(1, int(math.hypot((a[0] - b[0]) * KX, (a[1] - b[1]) * KY) / 0.06))
            t = np.linspace(0, 1, steps + 1)[:, None]
            points = np.array(a) + (np.array(b) - np.array(a)) * t
            inside = ((points[:, 0] >= GRID['lon0']) & (points[:, 0] < GRID['lon1'])
                      & (points[:, 1] >= GRID['lat0']) & (points[:, 1] < GRID['lat1']))
            water[cell_of(points[inside])] = True
    lon = cell_centres()[:, 0].reshape(ny, nx)
    sea = ~land & (lon > 106.76)
    water |= sea
    cost = np.where(water, 1.0, 10.0)
    index = np.arange(nx * ny).reshape(ny, nx)
    rows, cols, weights = [], [], []
    for di, dj in ((0, 1), (1, 0), (1, 1), (1, -1)):
        a = index[0:ny - di, max(0, -dj):nx - max(0, dj)]
        b = index[di:ny, max(0, dj):nx + min(0, dj)]
        rows.append(a.ravel())
        cols.append(b.ravel())
        weights.append((cost.ravel()[a] + cost.ravel()[b]).ravel() / 2 * math.hypot(di, dj) * GRID['cell_km'])
    graph = coo_matrix((np.concatenate(weights), (np.concatenate(rows), np.concatenate(cols))), shape=(nx * ny,) * 2).tocsr()
    sources = index[sea & (lon > 106.84)][::40]
    return dijkstra(graph, directed=False, indices=sources, min_only=True).reshape(ny, nx)


def chains(nodes, edges, shown):
    """Runs of shown nodes between junctions, cut at about SEGMENT_KM."""
    next_to = [[] for _ in nodes]
    for a, b in sorted(edges):
        if shown[a] and shown[b]:
            next_to[a].append(b)
            next_to[b].append(a)
    used, out = set(), []
    starts = [i for i in range(len(nodes)) if len(next_to[i]) not in (0, 2)] + [i for i in range(len(nodes)) if len(next_to[i]) == 2]
    for start in starts:
        for step in next_to[start]:
            if (min(start, step), max(start, step)) in used:
                continue
            chain, length, here, there = [start], 0.0, start, step
            while True:
                used.add((min(here, there), max(here, there)))
                chain.append(there)
                length += math.hypot((nodes[here][0] - nodes[there][0]) * KX, (nodes[here][1] - nodes[there][1]) * KY)
                onward = [n for n in next_to[there] if (min(there, n), max(there, n)) not in used]
                if len(next_to[there]) != 2 or not onward:
                    break
                if length >= SEGMENT_KM:
                    out.append(chain)
                    chain, length = [there], 0.0
                here, there = there, onward[0]
            out.append(chain)
    return out


def simplify(points, tolerance_km=0.02):
    """Douglas-Peucker, so the browser does not receive every OSM vertex."""
    if len(points) < 3:
        return points
    xy = np.array(points) * (KX, KY)
    a, b = xy[0], xy[-1]
    along = b - a
    norm = float(np.hypot(*along))
    offsets = (np.abs(along[0] * (xy[:, 1] - a[1]) - along[1] * (xy[:, 0] - a[0])) / norm) if norm else np.hypot(*(xy - a).T)
    far = int(offsets.argmax())
    if offsets[far] <= tolerance_km:
        return [points[0], points[-1]]
    return simplify(points[:far + 1], tolerance_km)[:-1] + simplify(points[far:], tolerance_km)


def build():
    nodes, edges, lines = read_network()
    links = add_links(nodes, edges)
    land = province_mask()
    sea = sea_distance(land, lines)
    node_sea = sea[cell_of(nodes)]
    edge_list = np.array(sorted(edges))
    lengths = np.maximum(np.hypot(*((nodes[edge_list[:, 0]] - nodes[edge_list[:, 1]]) * (KX, KY)).T), 1e-3)
    a_e, b_e = edge_list.T
    w_dist = coo_matrix((np.r_[lengths, lengths], (np.r_[a_e, b_e], np.r_[b_e, a_e])), shape=(len(nodes), len(nodes))).tocsr()
    comp = connected_components(w_dist, directed=False)[1]
    mc_mask = (comp == int(np.argmax(np.bincount(comp))))
    mouth_sr = np.flatnonzero(mc_mask & (nodes[:, 1] >= 10.36) & (node_sea <= 14.0))
    mouth_ct = np.flatnonzero(mc_mask & (nodes[:, 1] >= 10.22) & (nodes[:, 1] < 10.36) & (node_sea <= 14.0))
    mouth_cd = np.flatnonzero(mc_mask & (nodes[:, 1] < 10.22) & (node_sea <= 20.0))
    d_sr = dijkstra(w_dist, directed=False, indices=mouth_sr, min_only=True) if len(mouth_sr) else np.full(len(nodes), 999.0)
    d_ct = dijkstra(w_dist, directed=False, indices=mouth_ct, min_only=True) if len(mouth_ct) else np.full(len(nodes), 999.0)
    d_cd = dijkstra(w_dist, directed=False, indices=mouth_cd, min_only=True) if len(mouth_cd) else np.full(len(nodes), 999.0)
    mouth_distances = np.column_stack([
        np.where(np.isfinite(d_sr), d_sr, 999.0),
        np.where(np.isfinite(d_ct), d_ct, 999.0),
        np.where(np.isfinite(d_cd), d_cd, 999.0),
    ]).astype(np.float32)

    centres = cell_centres()
    land_tree = cKDTree(centres[land.ravel()] * (KX, KY))
    shown = land_tree.query(nodes * (KX, KY))[0] <= NEAR_LAND_KM
    segments = chains(nodes, edges, shown)
    node_segment = np.full(len(nodes), -1)
    for number, chain in enumerate(segments):
        node_segment[chain] = number

    listed = np.flatnonzero(node_segment >= 0)
    away, nearest = cKDTree(nodes[listed] * (KX, KY)).query(centres * (KX, KY))
    ny, nx = grid_shape()
    cells = [[int(k // nx), int(k % nx), int(node_segment[listed[nearest[k]]])]
             for k in np.flatnonzero(land.ravel() & (away <= CELL_REACH_KM))]
    geometry = [[[round(float(x), 5), round(float(y), 5)] for x, y in simplify([tuple(nodes[i]) for i in chain])]
                for chain in segments]
    arrays = dict(nodes=nodes.astype(np.float64), edges=edge_list.astype(np.int32), lengths_km=lengths.astype(np.float32),
                  sea_km=node_sea.astype(np.float32), mouth_distances_km=mouth_distances)
    display = dict(grid=dict(GRID, rows=ny, columns=nx, kx=KX, ky=KY), segments=geometry,
                   segment_nodes=[[int(i) for i in chain] for chain in segments], cells=cells)
    summary = dict(nodes=len(nodes), edges=len(edge_list), links=links, segments=len(segments), cells=len(cells),
                   nodes_without_sea_path=int((~np.isfinite(node_sea)).sum()),
                   mouth_seed_counts=dict(soai_rap=int(len(mouth_sr)), cua_tieu=int(len(mouth_ct)), cua_dai=int(len(mouth_cd))),
                   source_sha256={p.relative_to(ROOT).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                                  for p in (SOURCE, LINKS, PROVINCE)})
    return arrays, display, summary


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--write', action='store_true')
    args = parser.parse_args()
    arrays, display, summary = build()
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    if not args.write:
        return
    TARGET.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(TARGET / 'graph.npz', **arrays)
    (TARGET / 'display.json').write_text(json.dumps(display, separators=(',', ':')), encoding='utf-8')
    summary['files_sha256'] = {name: hashlib.sha256((TARGET / name).read_bytes()).hexdigest() for name in ('graph.npz', 'display.json')}
    (TARGET / 'manifest.json').write_text(json.dumps(summary, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    for name in ('graph.npz', 'display.json'):
        print(name, (TARGET / name).stat().st_size)


if __name__ == '__main__':
    main()
