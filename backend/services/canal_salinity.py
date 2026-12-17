"""Estimated salinity along the canals for one day, from the station values the map already shows to this caller."""
from __future__ import annotations

import io
import json
import math
from functools import lru_cache

import numpy as np
from PIL import Image

from backend.domain.canal_interpolation import CanalGraph, MAX_STATION_KM, MIN_STATIONS
from backend.paths import DATA_ROOT
from backend.services.workspace import WorkspaceError

GRAPH = DATA_ROOT / 'data/derived/canal_graph_v1'
G_PER_L = 0.0064
EXCLUDED_CANAL_STATIONS = frozenset({'SONDOC'})
NATURE = ('Ước tính từ số đo ở các trạm, lan theo mạng kênh 3 cửa biển đã rà. Không phải số đo tại chỗ, '
          'không phải độ mặn của đất; chưa tính việc đóng mở cống.')


@lru_cache(maxsize=1)
def _load(stamp):
    try:
        with np.load(GRAPH / 'graph.npz') as data:
            mouth_d = data['mouth_distances_km'] if 'mouth_distances_km' in data.files else None
            graph = CanalGraph(data['nodes'], data['edges'], data['lengths_km'], data['sea_km'], mouth_d)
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

    rows = [
        r for r in frame['daily_station_observations']
        if r.get('ec_mS_m') is not None and where(r)
        and r.get('station') not in EXCLUDED_CANAL_STATIONS
        and r.get('value_source') in ('OBSERVED', 'MODEL', 'PERSISTENCE')
        and r.get('gate_reason') not in ('SPATIAL_PROPAGATION', 'NO_RECENT_OWN_HISTORY')
    ]
    result = estimate((*where(r), r['ec_mS_m'] * G_PER_L) for r in rows)
    measured = sum(r['value_source'] == 'OBSERVED' for r in rows)
    return dict(result, date=day, basis='OBSERVED' if rows and measured == len(rows) else 'FORECAST' if not measured else 'MIXED',
                measured_stations=measured, nature=NATURE, max_station_km=MAX_STATION_KM)


_MERCATOR_R = 6378137.0
_CONTINUOUS_STOPS = (
    (0.0, (16, 185, 129)),
    (1.0, (250, 204, 21)),
    (4.0, (249, 115, 22)),
    (10.0, (220, 38, 38)),
    (20.0, (127, 29, 29)),
)


def _lonlat_to_3857(lon: float, lat: float) -> tuple[float, float]:
    x = _MERCATOR_R * math.radians(lon)
    clamped = max(-85.05112878, min(85.05112878, lat))
    y = _MERCATOR_R * math.log(math.tan(math.pi / 4.0 + math.radians(clamped) / 2.0))
    return round(x, 2), round(y, 2)


def grid_bbox(grid: dict) -> tuple[list[float], list[float]]:
    """Return (bbox_4326, bbox_3857) for the 250 m canal raster grid."""
    lon0 = float(grid['lon0'])
    lat0 = float(grid['lat0'])
    lon1 = lon0 + float(grid['columns']) * float(grid['cell_km']) / float(grid['kx'])
    lat1 = lat0 + float(grid['rows']) * float(grid['cell_km']) / float(grid['ky'])
    x0, y0 = _lonlat_to_3857(lon0, lat0)
    x1, y1 = _lonlat_to_3857(lon1, lat1)
    return [round(lon0, 6), round(lat0, 6), round(lon1, 6), round(lat1, 6)], [x0, y0, x1, y1]


def _salinity_rgba(value: float, open_below: float, close_above: float, mode: str) -> tuple[int, int, int, int]:
    if mode == 'threshold':
        if value < open_below:
            return (34, 197, 94, 210)
        if value < close_above:
            return (245, 158, 11, 215)
        return (239, 68, 68, 225)
    v = max(0.0, float(value))
    for i in range(len(_CONTINUOUS_STOPS) - 1):
        v0, c0 = _CONTINUOUS_STOPS[i]
        v1, c1 = _CONTINUOUS_STOPS[i + 1]
        if v <= v1:
            t = 0.0 if v1 <= v0 else (v - v0) / (v1 - v0)
            return (
                int(round(c0[0] + t * (c1[0] - c0[0]))),
                int(round(c0[1] + t * (c1[1] - c0[1]))),
                int(round(c0[2] + t * (c1[2] - c0[2]))),
                215,
            )
    last = _CONTINUOUS_STOPS[-1][1]
    return (last[0], last[1], last[2], 215)


def render_raster_png(
    day: str,
    internal: bool,
    open_below_g_l: float = 1.0,
    close_above_g_l: float = 4.0,
    mode: str = 'threshold',
) -> tuple[bytes, dict]:
    """Render the 250 m inland canal salinity raster as RGBA PNG bytes + bounding-box metadata."""
    display = geometry()
    grid = display['grid']
    rows_n = int(grid['rows'])
    cols_n = int(grid['columns'])
    shown = for_day(day, internal)
    values = shown['values_g_l']

    rgba = np.zeros((rows_n, cols_n, 4), dtype=np.uint8)
    for row_idx, col_idx, seg_idx in display['cells']:
        if not (0 <= row_idx < rows_n and 0 <= col_idx < cols_n):
            continue
        val = values[seg_idx]
        if val is None or not math.isfinite(val):
            continue
        rgba[rows_n - 1 - row_idx, col_idx] = _salinity_rgba(val, open_below_g_l, close_above_g_l, mode)

    buf = io.BytesIO()
    Image.fromarray(rgba, mode='RGBA').save(buf, format='PNG', compress_level=6)
    bbox_4326, bbox_3857 = grid_bbox(grid)
    meta = {
        'date': day,
        'basis': shown['basis'],
        'measured_stations': shown['measured_stations'],
        'stations': shown['stations'],
        'rows': rows_n,
        'columns': cols_n,
        'cell_km': grid['cell_km'],
        'bbox_4326': bbox_4326,
        'bbox_3857': bbox_3857,
        'mode': mode,
        'open_below_g_l': open_below_g_l,
        'close_above_g_l': close_above_g_l,
        'nature': NATURE,
    }
    return buf.getvalue(), meta
