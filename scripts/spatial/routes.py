"""River routes on the GRIT subset: the shortest network path from a coastal outlet node to an upstream terminus.

A route is the ordered set of GRIT lines on that path. A point (station or gate snapped to a line) is ON a route
when its line is on the path; its route chainage is the network distance from the outlet node along the path.
Two points are on the same route when both are on it. This is a geometric definition used to stop interpolation
across distributaries; it does not prove hydraulic connectivity.

Outlet node ids come from outputs/grit_delta_network_20261029/audit.json (status PROVISIONAL_NEAREST_GRIT_COASTAL_OUTLET).
Terminus: the upstream node of the GRIT line on which My Thuan (MRC 019804, 10.27532005 N, 105.9263229 E) snaps.
"""
from __future__ import annotations

import math

import numpy as np
from scipy.sparse.csgraph import dijkstra

from scripts.spatial import grit_network as gn

ROUTES = {"CUA_TIEU": 330013181, "CUA_DAI": 330069160}
TERMINUS_POINT = (105.9263229, 10.27532005)


def build_routes(lines, routes=ROUTES, terminus_point=TERMINUS_POINT):
    """Return {route_id: {"lines": {line_index: (km_from_outlet_at_up_node, km_from_outlet_at_down_node)},
    "outlet": node_id, "terminus": node_id, "length_km": float}}."""
    net = gn.Network(lines)
    g = net.matrix()
    _, li_t, _ = gn.snap(lines, *terminus_point)
    terminus = lines[li_t]["up"]
    inv = {i: n for n, i in net.idx.items()}
    edge = {}
    for li, ln in enumerate(lines):
        key = (min(net.idx[ln["up"]], net.idx[ln["down"]]), max(net.idx[ln["up"]], net.idx[ln["down"]]))
        if key not in edge or ln["length_km"] < lines[edge[key]]["length_km"]:
            edge[key] = li
    out = {}
    for rid, outlet in routes.items():
        dist, pred = dijkstra(g, directed=False, indices=net.idx[outlet], return_predecessors=True)
        t = net.idx[terminus]
        if not math.isfinite(dist[t]):
            raise ValueError(f"route {rid}: terminus unreachable")
        path, k = [t], t
        while k != net.idx[outlet]:
            k = int(pred[k]); path.append(k)
        path.reverse()
        rl = {}
        for a, b in zip(path, path[1:]):
            li = edge[(min(a, b), max(a, b))]
            ln = lines[li]
            # chainage at each end of the line, measured from the outlet
            ka, kb = float(dist[a]), float(dist[b])
            up_km, down_km = (ka, kb) if net.idx[ln["up"]] == a else (kb, ka)
            rl[li] = (up_km, down_km)
        out[rid] = dict(lines=rl, outlet=outlet, terminus=inv[t], length_km=float(dist[t]))
    return out


def route_position(route, line_index, along_km):
    """Chainage (km from outlet) of a point on line `line_index` at `along_km` from the line's up node, or None."""
    if line_index not in route["lines"]:
        return None
    up_km, down_km = route["lines"][line_index]
    return up_km + (along_km if down_km >= up_km else -along_km)


def positions(routes, snaps):
    """{route_id: {name: chainage_km}} for every snapped point that lies on the route."""
    return {rid: {name: route_position(r, s["line"], s["along_km"]) for name, s in snaps.items()
                  if route_position(r, s["line"], s["along_km"]) is not None}
            for rid, r in routes.items()}


def loglin(v_a, v_b, x_a, x_b, x, c=1.0):
    """Linear interpolation of log1p(EC/c) along chainage; EC in mS/m; c = 1 mS/m."""
    if v_a < 0 or v_b < 0:
        raise ValueError("negative EC")
    ya, yb = np.log1p(v_a / c), np.log1p(v_b / c)
    y = ya + (yb - ya) * (x - x_a) / (x_b - x_a)
    return float(c * np.expm1(y))
