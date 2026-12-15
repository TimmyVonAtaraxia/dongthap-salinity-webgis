"""Daily 7-day forecast context for gate intake screening (Phần A)."""
import json
import math
import os
import time
from collections import OrderedDict
from functools import lru_cache
from pathlib import Path

from backend.services import map_drawer, spatial_simulation, station_research, trained_daily, workspace
from backend.services.workspace import ROOT, WorkspaceError

G_L_PER_MS_M = 0.0064
MAX_NEARBY_KM = 50.0
TREND_DELTA_G_L = 0.05
DAILY_P90_PATH = ROOT / 'data/models/gate_alert_reference_daily_20261210.json'
REGIONAL_FALLBACK_STATIONS = (
    'CUARACHBAODINH',
    'TAN_MY_CHANH',
    'CONG_VIEN_LAC_HONG_PHUONG_1_THANH_PHO_MY_THO',
    'HOADINH',
    'DONG_TAM',
)
TARGET_TYPE_LABELS = {
    'h07': 'Mặn 7h sáng',
    'peak2': 'Đỉnh mặn 2 kỳ triều',
    'morning': 'Đỉnh mặn buổi sáng',
}


def _haversine_km(lon1: float, lat1: float, lon2: float, lat2: float) -> float:
    rad = math.pi / 180.0
    dlat = (lat2 - lat1) * rad
    dlon = (lon2 - lon1) * rad
    a = math.sin(dlat / 2.0) ** 2 + math.cos(lat1 * rad) * math.cos(lat2 * rad) * math.sin(dlon / 2.0) ** 2
    return 6371.0 * 2.0 * math.asin(math.sqrt(min(1.0, max(0.0, a))))


def _valid_pair(coords) -> tuple[float, float] | None:
    if not isinstance(coords, (list, tuple)) or len(coords) != 2:
        return None
    lon, lat = coords
    if isinstance(lon, bool) or isinstance(lat, bool):
        return None
    if not isinstance(lon, (int, float)) or not isinstance(lat, (int, float)):
        return None
    if not (math.isfinite(lon) and math.isfinite(lat)):
        return None
    if not (104.0 <= lon <= 108.0 and 8.0 <= lat <= 12.0):
        return None
    return float(lon), float(lat)


@lru_cache(maxsize=2)
def _p90_by_station(path_str: str, mtime_ns: int) -> dict[str, dict]:
    path = Path(path_str)
    try:
        payload = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    out = {}
    for row in payload.get('stations') or []:
        sid = row.get('station_id')
        if not sid:
            continue
        out[sid] = {
            'rawP90MsM': row.get('p90_mS_m'),
            'appliedP90MsM': row.get('conservative_capped_p90_mS_m'),
            'cappedBySafetyLimit': bool(row.get('capped_by_safety_limit')),
        }
    return out


def _get_p90_map() -> dict[str, dict]:
    try:
        stat = DAILY_P90_PATH.stat()
    except OSError:
        return {}
    return _p90_by_station(str(DAILY_P90_PATH), stat.st_mtime_ns)


@lru_cache(maxsize=4)
def _forecast_station_catalog(run_key: str, internal: bool) -> tuple[dict, ...]:
    data = trained_daily.bundle()
    if not data:
        return ()
    records = data.get('future', {}).get('records') or []
    forecast_ids = sorted({r['station_id'] for r in records if r.get('family') == 'RF' and r.get('station_id')})
    if not forecast_ids:
        return ()
    catalog = station_research.catalog(internal=internal)
    by_id = {s.get('station_id'): s for s in catalog.get('stations') or [] if s.get('station_id')}
    entries = []
    for sid in forecast_ids:
        station = by_id.get(sid)
        if not station:
            continue
        loc = station.get('location') or {}
        pair = _valid_pair((loc.get('lon'), loc.get('lat')))
        entries.append({
            'stationId': sid,
            'name': station.get('name') or sid,
            'chainageKm': station.get('chainage_km'),
            'lat': pair[1] if pair else None,
            'lon': pair[0] if pair else None,
            'branch': loc.get('grit_name') or station.get('branch') or None,
        })
    return tuple(entries)


_SUMMARY_CACHE: OrderedDict[tuple[str, str, bool, str], tuple[float, dict | None]] = OrderedDict()
_SUMMARY_CACHE_MAX = 128
_SUMMARY_TTL_LIVE = 3600.0
_SUMMARY_TTL_FALLBACK = 60.0


def clear_cache() -> None:
    """Clear in-memory caches used by daily gate context."""
    _SUMMARY_CACHE.clear()
    _forecast_station_catalog.cache_clear()
    _p90_by_station.cache_clear()


def _station_forecast_summary(run_key: str, today_iso: str, internal: bool, station_id: str) -> dict | None:
    key = (run_key, today_iso, internal, station_id)
    now = time.monotonic()
    cached = _SUMMARY_CACHE.get(key)
    if cached is not None:
        expires, payload = cached
        if now < expires:
            _SUMMARY_CACHE.move_to_end(key)
            return payload
        _SUMMARY_CACHE.pop(key, None)

    f7 = map_drawer.forecast7(station_id, internal=internal)
    raw_days = f7.get('days') or []
    days = []
    valid_days = []
    model_days = 0
    persistence_days = 0
    withheld_days = 0

    for item in raw_days:
        val = item.get('value')
        src = item.get('source')
        if src == 'WITHHELD':
            withheld_days += 1
        salinity = float(val) if val is not None and math.isfinite(val) else None
        ec = round(salinity / G_L_PER_MS_M, 2) if salinity is not None else None
        day_entry = {
            'date': item.get('date'),
            'salinityGL': salinity,
            'ecMsM': ec,
            'source': src,
        }
        days.append(day_entry)
        if salinity is not None:
            valid_days.append(day_entry)
            if src == 'PERSISTENCE':
                persistence_days += 1
            else:
                model_days += 1

    if not valid_days:
        _SUMMARY_CACHE[key] = (now + _SUMMARY_TTL_FALLBACK, None)
        while len(_SUMMARY_CACHE) > _SUMMARY_CACHE_MAX:
            _SUMMARY_CACHE.popitem(last=False)
        return None

    first_val = valid_days[0]['salinityGL']
    last_val = valid_days[-1]['salinityGL']
    delta = last_val - first_val
    if delta >= TREND_DELTA_G_L:
        trend = 'RISING'
    elif delta <= -TREND_DELTA_G_L:
        trend = 'FALLING'
    else:
        trend = 'STABLE'

    peak_day = max(valid_days, key=lambda d: d['salinityGL'])
    target_type = f7.get('kind')
    summary = {
        'originDate': f7.get('origin'),
        'targetType': target_type,
        'targetTypeLabel': TARGET_TYPE_LABELS.get(target_type, target_type or 'Dự báo ngày'),
        'days': days,
        'nextDay': valid_days[0],
        'peak': peak_day,
        'trend': trend,
        'modelDays': model_days,
        'persistenceDays': persistence_days,
        'withheldDays': withheld_days,
        'stationP90': _get_p90_map().get(station_id),
    }
    ttl = _SUMMARY_TTL_LIVE if (summary.get('originDate') or '') >= today_iso else _SUMMARY_TTL_FALLBACK
    _SUMMARY_CACHE[key] = (now + ttl, summary)
    while len(_SUMMARY_CACHE) > _SUMMARY_CACHE_MAX:
        _SUMMARY_CACHE.popitem(last=False)
    return summary


def _resolve_gate_coordinates(gate_code: str | None, lat: float | None, lon: float | None) -> tuple[float | None, float | None, str | None]:
    if lat is not None and lon is not None:
        return float(lon), float(lat), 'REQUEST_COORDINATES'
    if not gate_code:
        return None, None, None

    try:
        corridor = spatial_simulation.simulation_corridor()
        for gate in corridor.get('gates') or []:
            if gate.get('gate_code') != gate_code:
                continue
            pair = _valid_pair(gate.get('coordinates') or (gate.get('geometry') or {}).get('coordinates'))
            if pair:
                return pair[0], pair[1], 'CORRIDOR_CATALOG'
    except Exception:
        pass

    if os.getenv('WEBGIS_RESEARCH_MODE', 'snapshot').lower() == 'postgres':
        try:
            db_gates = workspace.database_gates()
            for row in db_gates.get('items') or []:
                if row.get('gate_code') != gate_code:
                    continue
                if row.get('map_coordinate_status') == 'PLACEHOLDER':
                    return None, None, None
                pair = _valid_pair((row.get('geometry') or {}).get('coordinates'))
                if pair:
                    return pair[0], pair[1], 'POSTGRES_GATE'
        except Exception:
            pass

    return None, None, None


def _station_option_view(station: dict) -> dict:
    return {
        'stationId': station['stationId'],
        'name': station['name'],
        'chainageKm': station['chainageKm'],
        'distanceKm': station['distanceKm'],
        'branch': station['branch'],
    }


def daily_context(
    gate_code: str | None = None,
    station_id: str | None = None,
    lat: float | None = None,
    lon: float | None = None,
    internal: bool = False,
) -> dict:
    """Return 7-day daily forecast context for gate screening Phần A."""
    bundle = trained_daily.bundle()
    if not bundle:
        return {
            'available': False,
            'reason': 'NO_TRAINED_DAILY_BUNDLE',
            'message': 'Chưa có gói dự báo ngày 7 ngày đang phục vụ.',
            'gateCode': gate_code,
            'gateHasCoordinates': False,
            'coordinateSource': None,
            'selectionBasis': None,
            'hydraulicLinkVerified': False,
            'selectedStation': None,
            'nearbyStations': [],
            'availableStations': [],
            'forecastContext': None,
        }

    run_key = str(bundle.get('manifest', {}).get('version') or bundle.get('run') or 'current')
    today_iso = trained_daily.today().isoformat()
    catalog = _forecast_station_catalog(run_key, internal)

    gate_lon, gate_lat, coord_source = _resolve_gate_coordinates(gate_code, lat, lon)
    gate_has_coords = gate_lon is not None and gate_lat is not None

    stations = []
    for entry in catalog:
        dist = None
        if gate_has_coords and entry['lon'] is not None and entry['lat'] is not None:
            dist = round(_haversine_km(gate_lon, gate_lat, entry['lon'], entry['lat']), 2)
        stations.append({**entry, 'distanceKm': dist})

    if gate_has_coords:
        ordered = sorted(
            stations,
            key=lambda s: (s['distanceKm'] is None, s['distanceKm'] if s['distanceKm'] is not None else float('inf'), s['name']),
        )
    else:
        ordered = sorted(
            stations,
            key=lambda s: (0 if s['chainageKm'] is not None else 1, s['chainageKm'] if s['chainageKm'] is not None else float('inf'), s['name']),
        )

    nearby = [s for s in ordered if s['distanceKm'] is not None and s['distanceKm'] <= MAX_NEARBY_KM][:5]
    available_views = [_station_option_view(s) for s in ordered]
    nearby_views = [_station_option_view(s) for s in nearby]

    selected = None
    summary = None
    selection_basis = None

    if station_id:
        match = next((s for s in ordered if s['stationId'] == station_id), None)
        if match is None:
            raise WorkspaceError(404, 'Không có trạm dự báo ngày này trong danh mục phục vụ.')
        summary = _station_forecast_summary(run_key, today_iso, internal, station_id)
        if summary is None:
            return {
                'available': False,
                'reason': 'FORECAST_WITHHELD_OR_EMPTY',
                'message': f'Trạm {match["name"]} hiện chưa có giá trị dự báo 7 ngày công khai.',
                'gateCode': gate_code,
                'gateHasCoordinates': gate_has_coords,
                'coordinateSource': coord_source,
                'selectionBasis': 'MANUAL_STATION',
                'hydraulicLinkVerified': False,
                'selectedStation': _station_option_view(match),
                'nearbyStations': nearby_views,
                'availableStations': available_views,
                'forecastContext': None,
            }
        selected = match
        selection_basis = 'MANUAL_STATION'
    else:
        for candidate in nearby:
            cand_summary = _station_forecast_summary(run_key, today_iso, internal, candidate['stationId'])
            if cand_summary is not None:
                selected = candidate
                summary = cand_summary
                selection_basis = 'NEAREST_FORECAST_STATION'
                break

        if selected is None:
            by_id = {s['stationId']: s for s in ordered}
            fallback_pool = [by_id[sid] for sid in REGIONAL_FALLBACK_STATIONS if sid in by_id]
            seen_ids = {s['stationId'] for s in fallback_pool}
            for item in ordered:
                if item['stationId'] not in seen_ids:
                    fallback_pool.append(item)
            for candidate in fallback_pool:
                cand_summary = _station_forecast_summary(run_key, today_iso, internal, candidate['stationId'])
                if cand_summary is not None:
                    selected = candidate
                    summary = cand_summary
                    selection_basis = 'REGIONAL_FALLBACK_NO_GATE_COORDS' if not gate_has_coords else 'REGIONAL_FALLBACK_OUT_OF_RANGE'
                    break

    if selected is None or summary is None:
        return {
            'available': False,
            'reason': 'FORECAST_WITHHELD_OR_EMPTY',
            'message': 'Hiện chưa có trạm nào có dữ liệu dự báo 7 ngày khả dụng.',
            'gateCode': gate_code,
            'gateHasCoordinates': gate_has_coords,
            'coordinateSource': coord_source,
            'selectionBasis': None,
            'hydraulicLinkVerified': False,
            'selectedStation': None,
            'nearbyStations': nearby_views,
            'availableStations': available_views,
            'forecastContext': None,
        }

    forecast_context = {
        'contextKind': 'DAILY_7D_FORECAST',
        'sourceModel': 'DAILY_RF_7D',
        'stationId': selected['stationId'],
        'stationName': selected['name'],
        'selectionBasis': selection_basis,
        'distanceKm': selected['distanceKm'],
        'originDate': summary['originDate'],
        'targetType': summary['targetType'],
        'peakDate': summary['peak']['date'],
        'peakSalinityGL': summary['peak']['salinityGL'],
        'nextDayDate': summary['nextDay']['date'],
        'nextDaySalinityGL': summary['nextDay']['salinityGL'],
        'trend': summary['trend'],
        'referenceStationEc': summary['peak']['ecMsM'],
        'projectedGateEc': None,
    }

    return {
        'available': True,
        'gateCode': gate_code,
        'gateHasCoordinates': gate_has_coords,
        'coordinateSource': coord_source,
        'selectionBasis': selection_basis,
        'hydraulicLinkVerified': False,
        'selectedStation': {
            **_station_option_view(selected),
            **summary,
        },
        'nearbyStations': nearby_views,
        'availableStations': available_views,
        'forecastContext': forecast_context,
        'note': (
            'Trạm tham chiếu chọn theo khoảng cách đường chim bay hoặc trạm đại diện vùng; '
            'chưa xác lập liên thông thủy lực tới cống. Dự báo chỉ điều chỉnh thời hạn mẫu đo, không thay thế số đo thực địa.'
        ),
    }
