"""Estimated salinity along the canals for one day, from the station values the map already shows to this caller."""
from __future__ import annotations

import json
from functools import lru_cache

import numpy as np

from backend.domain.canal_interpolation import CanalGraph, MAX_STATION_KM, MIN_STATIONS
from backend.paths import DATA_ROOT
from backend.services.workspace import WorkspaceError

GRAPH = DATA_ROOT / 'data/derived/canal_graph_v1'
G_PER_L = 0.0064
NATURE = ('Ước tính từ số đo ở các trạm, lan theo mạng kênh đã rà. Không phải số đo tại chỗ, không phải độ mặn của đất; '
          'chưa tính việc đóng mở cống.')


@lru_cache(maxsize=1)
def _load(stamp):
    try:
        with np.load(GRAPH / 'graph.npz') as data:
            graph = CanalGraph(data['nodes'], data['edges'], data['lengths_km'], data['sea_km'])
        display = json.loads((GRAPH / 'display.json').read_text(encoding='utf-8'))
    except (OSError, ValueError, KeyError) as exc:
        raise WorkspaceError(503, 'Chưa đọc được mạng kênh đã rà.') from exc
    members = [np.array(chain) for chain in display.pop('segment_nodes')]
    return graph, display, members


def _current():
    path = GRAPH / 'graph.npz'
    if not path.is_file():
        raise WorkspaceError(503, 'Chưa có mạng kênh đã rà.')
    return _load(path.stat().st_mtime_ns)


def load_graph() -> CanalGraph:
    return _current()[0]


def geometry() -> dict:
    """Segment lines and the 250 m cells that take each segment's value; the same for every day."""
    return _current()[1]


def estimate(readings) -> dict:
    """readings: (lon, lat, g/L) of stations. One value per segment, None where the stations cannot support it."""
    graph, _, members = _current()
    at: dict[int, list[float]] = {}
    for lon, lat, value in readings:
        node = graph.snap(lon, lat)
        if node is not None:
            at.setdefault(node, []).append(value)
    stations = {node: float(np.mean(values)) for node, values in at.items()}
    value = graph.estimate(stations)
    reach = np.full(len(graph.nodes), np.inf)
    if len(stations) >= MIN_STATIONS:
        from scipy.sparse.csgraph import dijkstra
        reach = dijkstra(graph.distance, directed=False, indices=list(stations), min_only=True, limit=MAX_STATION_KM)
    values, away = [], []
    for chain in members:
        known = value[chain][np.isfinite(value[chain])]
        values.append(round(float(np.median(known)), 2) if len(known) else None)
        near = reach[chain].min()
        away.append(round(float(near), 1) if np.isfinite(near) else None)
    return dict(values_g_l=values, station_km=away, stations=len(stations))


def for_day(day: str, internal: bool) -> dict:
    from backend.services import station_research

    frame = station_research.map_frame(day, 'at_07h', 'delivery', internal=internal)
    # The frame has no coordinate for stations placed by the owner-approved candidates of 10/12; the canal network
    # does use them (plan 16/12). Coordinates stay on the server.
    catalogue = station_research.snapshot()['stations']

    def where(row):
        place = (catalogue.get(row.get('station')) or {}).get('location')
        return row.get('coordinate') or (place and [place['lon'], place['lat']])

    rows = [r for r in frame['daily_station_observations'] if r.get('ec_mS_m') is not None and where(r)
            and (r.get('value_source') in ('OBSERVED', 'MODEL', 'PERSISTENCE'))]
    result = estimate((*where(r), r['ec_mS_m'] * G_PER_L) for r in rows)
    measured = sum(r['value_source'] == 'OBSERVED' for r in rows)
    return dict(result, date=day, basis='OBSERVED' if rows and measured == len(rows) else 'FORECAST' if not measured else 'MIXED',
                measured_stations=measured, nature=NATURE, max_station_km=MAX_STATION_KM)
