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
    def __init__(self, nodes, edges, lengths_km, sea_km, mouth_distances_km=None):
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
        if mouth_distances_km is not None:
            d3 = np.asarray(mouth_distances_km, float)
            if d3.shape == (n, 3):
                self.mouth_distances_km = np.where(np.isfinite(d3), np.maximum(d3, 0.0), 999.0)
                self._mouth_weights = _mouth_affinity(self.mouth_distances_km)
            else:
                self.mouth_distances_km = None
                self._mouth_weights = None
        else:
            self.mouth_distances_km = None
            self._mouth_weights = None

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

    def base_trend(self, at, salinity, ridge_lambda: float = 1.0) -> np.ndarray:
        at_arr = np.asarray(list(at), int)
        sal = np.asarray(salinity, float)
        a, b = self.trend(at_arr, sal)
        base = a + b * self.sea_km
        if self._mouth_weights is not None and len(at_arr) >= 6:
            root = np.sqrt(np.maximum(0.0, sal))
            res = root - base[at_arr]
            s_norm = (self.sea_km - 30.0) / 20.0
            phi = np.hstack([self._mouth_weights, self._mouth_weights * s_norm[:, None]])
            x = phi[at_arr]
            beta = np.linalg.solve(x.T @ x + ridge_lambda * np.eye(phi.shape[1]), x.T @ res)
            base = base + phi @ beta
        return base

    def estimate(self, stations: dict[int, float], max_km: float = MAX_STATION_KM,
                 min_stations: int = MIN_STATIONS) -> np.ndarray:
        """g/L per node, NaN where the stations cannot support a value. `stations` maps node to measured g/L."""
        out = np.full(len(self.nodes), np.nan)
        if len(stations) < min_stations:
            return out
        at = np.array(sorted(stations))
        salinity = np.array([max(0.0, stations[i]) for i in at])
        base = self.base_trend(at, salinity)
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

    def schur_operator(self, terminal_nodes) -> dict:
        """Exact Kron/Schur reduction of the main-component Laplacian onto `terminal_nodes`."""
        main_comp = int(np.argmax(np.bincount(self.component)))
        t_list = sorted({int(n) for n in terminal_nodes if self.component[int(n)] == main_comp})
        t_arr = np.array(t_list, dtype=int)
        intr = np.flatnonzero((self.component == main_comp) & ~np.isin(np.arange(len(self.nodes)), t_arr))
        if len(intr) > 0:
            l_ii = self.laplacian[intr][:, intr].tocsc()
            l_it = self.laplacian[intr][:, t_arr].toarray()
            l_tt = self.laplacian[t_arr][:, t_arr].toarray()
            k_mat = l_tt - l_it.T @ splu(l_ii).solve(l_it)
        else:
            k_mat = self.laplacian[t_arr][:, t_arr].toarray()
        dist_mat = dijkstra(self.distance, directed=False, indices=t_arr)[:, t_arr] if len(t_arr) else np.zeros((0, 0))
        return {
            'nodes': t_arr,
            'node_to_ti': {int(n): i for i, n in enumerate(t_arr)},
            'K': k_mat,
            'sea_km': self.sea_km[t_arr],
            'mouth_distances_km': self.mouth_distances_km[t_arr] if self.mouth_distances_km is not None else None,
            'mouth_weights': self._mouth_weights[t_arr] if self._mouth_weights is not None else None,
            'dist_mat': dist_mat,
        }


def _mouth_affinity(mouth_distances_km: np.ndarray, scale_km: float = 8.0) -> np.ndarray:
    d = np.where(np.isfinite(mouth_distances_km), np.maximum(mouth_distances_km, 0.0), 999.0)
    w = np.exp(-(d - d.min(axis=1, keepdims=True)) / scale_km)
    s = w.sum(axis=1, keepdims=True)
    return np.where(s > 0.0, w / s, 1.0 / d.shape[1])


def solve_schur(
    op: dict,
    obs_node_val: dict[int, float],
    min_stations: int = 3,
    ridge_lambda: float = 1.0,
) -> dict[int, float]:
    """Solve the exact 3-mouth Ridge Laplacian at every terminal node in `op`."""
    node_to_ti = op['node_to_ti']
    ti_buckets: dict[int, list[float]] = {}
    for node, val in obs_node_val.items():
        if node in node_to_ti and val is not None and math.isfinite(float(val)):
            ti_buckets.setdefault(node_to_ti[node], []).append(max(0.0, float(val)))
    if len(ti_buckets) < min_stations:
        return {}
    fixed = np.array(sorted(ti_buckets), dtype=int)
    sal = np.array([float(np.mean(ti_buckets[i])) for i in fixed], dtype=float)
    z = np.sqrt(sal)
    sea = op['sea_km']
    sk = sea[fixed]
    if len(z) < 5 or sk.var() < 1e-9:
        a, b = float(z.mean()), 0.0
    else:
        b = min(0.0, float(np.cov(sk, z, bias=True)[0, 1] / sk.var()))
        a = float(z.mean() - b * sk.mean())
    base = a + b * sea
    mw = op.get('mouth_weights')
    if mw is not None and len(fixed) >= 6:
        res = z - base[fixed]
        s_norm = (sea - 30.0) / 20.0
        phi = np.hstack([mw, mw * s_norm[:, None]])
        x = phi[fixed]
        beta = np.linalg.solve(x.T @ x + ridge_lambda * np.eye(phi.shape[1]), x.T @ res)
        base = base + phi @ beta
    kept = z - base[fixed]
    k_mat = op['K']
    n_t = len(op['nodes'])
    fixed_set = set(fixed.tolist())
    free = np.array([i for i in range(n_t) if i not in fixed_set], dtype=int)
    out_z = base.copy()
    out_z[fixed] = z
    if len(free):
        sol = np.linalg.solve(k_mat[np.ix_(free, free)], -(k_mat[np.ix_(free, fixed)] @ kept))
        out_z[free] = base[free] + sol
    sal_out = np.minimum(np.maximum(out_z, 0.0) ** 2, MAX_SALINITY)
    return {int(op['nodes'][i]): float(sal_out[i]) for i in range(n_t)}


def solve_schur_loo(
    op: dict,
    obs_node_val: dict[int, float],
    target_node: int,
    min_stations: int = 3,
    ridge_lambda: float = 1.0,
) -> float:
    """Solve `solve_schur` holding out `target_node` cleanly; returns NaN if unsupported."""
    if target_node not in op['node_to_ti']:
        return math.nan
    sub = {n: v for n, v in obs_node_val.items() if n != target_node}
    solved = solve_schur(op, sub, min_stations=min_stations, ridge_lambda=ridge_lambda)
    return float(solved[target_node]) if target_node in solved else math.nan
