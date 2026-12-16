"""Salinity on the canal network: a sea-distance trend plus a Laplacian spread of what the trend misses.

sqrt(S) = a + b * D, D the distance to the sea over water, b <= 0. At every station the remaining difference is kept;
every other node takes the average of its neighbours, shorter edges weighing more. Two canals only affect each other
through a shared node. Nodes with no station on their part of the network, or too far from one, have no value.
"""
from __future__ import annotations

import math

import numpy as np
from scipy.sparse import coo_matrix, diags
from scipy.sparse.csgraph import connected_components, dijkstra
from scipy.sparse.linalg import splu

MAX_SALINITY = 30.0
MAX_STATION_KM = 20.0
MIN_STATIONS = 4
SNAP_KM = 2.0
KX, KY = 111.320 * math.cos(math.radians(10.36)), 110.6   # km per degree around Tiền Giang


class CanalGraph:
    def __init__(self, nodes, edges, lengths_km, sea_km):
        self.nodes = np.asarray(nodes, float)
        self.sea_km = np.asarray(sea_km, float)
        n = len(self.nodes)
        a, b = np.asarray(edges, int).T
        lengths = np.maximum(np.asarray(lengths_km, float), 1e-3)
        rows, cols = np.r_[a, b], np.r_[b, a]
        self.distance = coo_matrix((np.r_[lengths, lengths], (rows, cols)), shape=(n, n)).tocsr()
        weight = coo_matrix((np.r_[1 / lengths, 1 / lengths], (rows, cols)), shape=(n, n)).tocsr()
        self.laplacian = (diags(np.asarray(weight.sum(1)).ravel()) - weight).tocsr()
        self.component = connected_components(self.distance, directed=False)[1]

    def snap(self, lon: float, lat: float, max_km: float = SNAP_KM) -> int | None:
        away = np.hypot((self.nodes[:, 0] - lon) * KX, (self.nodes[:, 1] - lat) * KY)
        node = int(away.argmin())
        return node if away[node] <= max_km else None

    def trend(self, at, salinity) -> tuple[float, float]:
        root, sea = np.sqrt(np.asarray(salinity, float)), self.sea_km[list(at)]
        if len(root) < 5 or sea.var() < 1e-9:
            return float(root.mean()), 0.0
        slope = min(0.0, float(np.cov(sea, root, bias=True)[0, 1] / sea.var()))
        return float(root.mean() - slope * sea.mean()), slope

    def estimate(self, stations: dict[int, float], max_km: float = MAX_STATION_KM,
                 min_stations: int = MIN_STATIONS) -> np.ndarray:
        """g/L per node, NaN where the stations cannot support a value. `stations` maps node to measured g/L."""
        out = np.full(len(self.nodes), np.nan)
        if len(stations) < min_stations:
            return out
        at = np.array(sorted(stations))
        salinity = np.array([max(0.0, stations[i]) for i in at])
        a, b = self.trend(at, salinity)
        base = a + b * self.sea_km
        kept = np.sqrt(salinity) - base[at]
        reached = np.isin(self.component, self.component[at])
        free = np.flatnonzero(reached & ~np.isin(np.arange(len(out)), at))
        offset = np.full(len(out), np.nan)
        offset[at] = kept
        if len(free):
            matrix = self.laplacian[free]
            offset[free] = splu(matrix[:, free].tocsc()).solve(-(matrix[:, at] @ kept))
        value = np.minimum(np.maximum(base + offset, 0.0) ** 2, MAX_SALINITY)
        near = dijkstra(self.distance, directed=False, indices=at, min_only=True, limit=max_km)
        out[np.isfinite(near)] = value[np.isfinite(near)]
        return out
