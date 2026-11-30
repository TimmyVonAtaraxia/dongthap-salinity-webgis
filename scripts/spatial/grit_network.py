"""GRIT v1.0 river network from the project GPKG, read with sqlite3 (no GIS libraries available).

Geometry: GeoPackage binary header + little/big-endian WKB, EPSG:4326 (checked in gpkg_geometry_columns).
Edge length: the GRIT `length` attribute in metres (default), or the geodesic length of the simplified
polyline (`length_mode="geodesic"`, sensitivity). Network distance is undirected shortest path in km.
"""
from __future__ import annotations

import math
import sqlite3
import struct
from collections import defaultdict
from pathlib import Path

from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components, dijkstra


def km(lon1, lat1, lon2, lat2):
    p1, p2, dl, dp = map(math.radians, (lat1, lat2, lon2 - lon1, lat2 - lat1))
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 6371.0088 * 2 * math.asin(min(1, math.sqrt(h)))


def wkb_points(blob: bytes):
    if blob[:2] != b"GP":
        raise ValueError("not a GeoPackage geometry")
    flags = blob[3]
    env = {0: 0, 1: 32, 2: 48, 3: 48, 4: 64}[(flags >> 1) & 7]
    wkb = blob[8 + env:]
    order = "<" if wkb[0] == 1 else ">"
    gtype = struct.unpack(order + "I", wkb[1:5])[0] % 1000
    if gtype == 1:
        return [struct.unpack(order + "dd", wkb[5:21])]
    if gtype == 2:
        n = struct.unpack(order + "I", wkb[5:9])[0]
        return [struct.unpack(order + "dd", wkb[9 + 16 * i:25 + 16 * i]) for i in range(n)]
    raise ValueError(f"unsupported geometry type {gtype}")


def geodesic_length(pts):
    return sum(km(*a, *b) for a, b in zip(pts, pts[1:]))


def load_grit(path: Path, length_mode: str = "attribute"):
    con = sqlite3.connect(f"file:{Path(path).as_posix()}?mode=ro", uri=True)
    srs = {r[0] for r in con.execute("select srs_id from gpkg_geometry_columns")}
    if srs != {4326}:
        raise ValueError(f"unexpected CRS {srs}")
    lines = []
    for gid, geom, up, down, name, length in con.execute(
            "select global_id, geom, upstream_node_id, downstream_node_id, name, length from lines order by global_id"):
        pts = wkb_points(geom)
        geo = geodesic_length(pts)
        lines.append(dict(gid=gid, pts=pts, up=up, down=down, name=name or "", geo_km=geo,
                          length_km=float(length) / 1000.0 if length_mode == "attribute" else geo))
    nodes = {gid: dict(type=t, pt=wkb_points(g)[0]) for gid, g, t in
             con.execute("select global_id, geom, node_type from nodes")}
    con.close()
    return lines, nodes


def snap(lines, lon, lat):
    """Nearest point on any line (local equirectangular). Returns (offset_km, line_index, along_km)."""
    sx, sy = 111.195 * math.cos(math.radians(lat)), 111.195
    best = None
    for li, ln in enumerate(lines):
        pts, acc, geo = ln["pts"], 0.0, ln["geo_km"] or 1e-9
        for a, b in zip(pts, pts[1:]):
            ax, ay = (a[0] - lon) * sx, (a[1] - lat) * sy
            dx, dy = (b[0] - a[0]) * sx, (b[1] - a[1]) * sy
            den = dx * dx + dy * dy
            t = 0.0 if den == 0 else max(0.0, min(1.0, -(ax * dx + ay * dy) / den))
            d = math.hypot(ax + t * dx, ay + t * dy)
            seg = km(*a, *b)
            if best is None or d < best[0]:
                best = (d, li, (acc + t * seg) / geo * ln["length_km"])
            acc += seg
    return best


class Network:
    def __init__(self, lines):
        self.lines = lines
        ids = sorted({ln["up"] for ln in lines} | {ln["down"] for ln in lines})
        self.idx = {n: i for i, n in enumerate(ids)}
        self.base_n = len(ids)
        self.extra = []

    def add_point(self, line_index, along_km):
        ln = self.lines[line_index]
        k = self.base_n + len(self.extra)
        self.extra.append((k, line_index, along_km))
        return k

    def matrix(self):
        best = {}

        def put(a, b, v):
            key = (min(a, b), max(a, b))
            best[key] = min(best.get(key, math.inf), max(v, 1e-6))
        for ln in self.lines:
            put(self.idx[ln["up"]], self.idx[ln["down"]], ln["length_km"])
        by_line = defaultdict(list)
        for k, li, along in self.extra:
            ln = self.lines[li]
            put(k, self.idx[ln["up"]], along)
            put(k, self.idx[ln["down"]], ln["length_km"] - along)
            by_line[li].append((k, along))
        for pts in by_line.values():
            for i, (k1, d1) in enumerate(pts):
                for k2, d2 in pts[i + 1:]:
                    put(k1, k2, abs(d1 - d2))
        rows, cols, vals = [], [], []
        for (a, b), v in best.items():
            rows += [a, b]; cols += [b, a]; vals += [v, v]
        n = self.base_n + len(self.extra)
        return coo_matrix((vals, (rows, cols)), shape=(n, n)).tocsr()


def station_network(lines, coords: dict[str, tuple[float, float]], snap_max_km: float):
    """Snap stations; return (snaps, dist(a,b), component dict). Stations beyond snap_max_km are excluded."""
    net = Network(lines)
    snaps, point = {}, {}
    for s, (lon, lat) in coords.items():
        off, li, along = snap(lines, lon, lat)
        snaps[s] = dict(offset_km=off, line=li, along_km=along, grit_name=lines[li]["name"], grit_id=lines[li]["gid"])
        if off <= snap_max_km:
            point[s] = net.add_point(li, along)
    g = net.matrix()
    _, labels = connected_components(g, directed=False)
    order = list(point)
    dist = dijkstra(g, directed=False, indices=[point[s] for s in order])
    table = {(a, b): float(dist[i, point[b]]) for i, a in enumerate(order) for b in order}
    comp = {s: int(labels[point[s]]) for s in order}
    return snaps, (lambda a, b: table[(a, b)]), comp
