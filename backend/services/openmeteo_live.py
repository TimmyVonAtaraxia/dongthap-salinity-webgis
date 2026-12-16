"""Live Open-Meteo weather fetcher (by station lat/lon) and local continuous archive loader.

Stdlib-only (no external `requests` dependency). Fails gracefully with short timeouts and caches
responses in memory so offline/sandboxed environments fall back immediately to PostgreSQL/CSV.
"""
from __future__ import annotations

import csv
from datetime import datetime
from functools import lru_cache
import json
import math
import os
from pathlib import Path
import time
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo

from backend.paths import DATA_ROOT

ROOT = DATA_ROOT
ARCHIVE_CSV = ROOT / 'data/external/openmeteo_stations_daily_20261207/daily.csv'
ONSHORE_AXIS_DEG = 115.0  # ESE estuary axis matching scripts/etl_meteo/transform.py
_FORECAST_URL = 'https://api.open-meteo.com/v1/forecast'
_TTL_OK_SEC = 900.0
_TTL_ERR_SEC = 60.0
_LIVE_CACHE: dict[tuple[float, float], tuple[float, dict | None]] = {}
_MAP_FORECAST_CACHE: dict[str, tuple[float, dict[str, list[dict]] | None]] = {}
_STATION_FORECAST_CACHE: dict[str, tuple[float, dict[str, dict[str, dict]] | None]] = {}
MAP_METEO_STATIONS: tuple[tuple[str, str, float, float, str, str], ...] = (
    ('TAN_CHAU', 'Tân Châu (MRC)', 10.80062008, 105.2480164, 'VERIFIED', 'UPSTREAM'),
    ('MY_THUAN', 'Mỹ Thuận (MRC)', 10.27532005, 105.9263229, 'VERIFIED', 'MIDSTREAM'),
    ('MY_THO', 'Mỹ Tho (MRC)', 10.35912163, 106.3529997, 'VERIFIED', 'MIDSTREAM'),
    ('CUA_TIEU_OFFSHORE', 'Biên biển Cửa Tiểu', 10.2635, 106.7504, 'REFERENCE_GRID', 'OFFSHORE'),
)
ALL_METEO_STATIONS: tuple[tuple[str, float, float, float], ...] = (
    ('TAN_CHAU', 10.80062008, 105.2480164, 115.0),
    ('MY_THUAN', 10.27532005, 105.9263229, 115.0),
    ('MY_THO', 10.35912163, 106.3529997, 115.0),
    ('HOA_BINH', 10.29712942, 106.5929704, 115.0),
    ('VAM_GIONG', 10.300887, 106.548484, 115.0),
    ('LONG_HAI', 10.280388, 106.654422, 115.0),
    ('RACH_MUONG', 10.254012, 106.663078, 115.0),
    ('VAM_KENH', 10.27429962, 106.7371368, 115.0),
    ('CUA_TIEU_OFFSHORE', 10.2635, 106.7504, 115.0),
)
_ONSHORE_MAP_RAD = math.radians(117.0)
_ALONG_MAP_RAD = math.radians(27.0)


def _finite(value) -> float | None:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def project_onshore(speed_ms: float | None, direction_deg: float | None,
                    axis_deg: float = ONSHORE_AXIS_DEG) -> float | None:
    """Compute onshore wind component (m/s): positive = blowing from sea toward estuary."""
    spd = _finite(speed_ms)
    deg = _finite(direction_deg)
    if spd is None or deg is None or spd < 0:
        return None
    return round(spd * math.cos(math.radians(deg - axis_deg)), 4)


def wind_uv_and_components(speed_ms: float | None, direction_deg: float | None) -> tuple[float | None, float | None, float | None, float | None]:
    """Compute (u, v, onshore_117, alongshore_27) from speed (m/s) and direction wind blows FROM (deg)."""
    spd = _finite(speed_ms)
    deg = _finite(direction_deg)
    if spd is None or deg is None or spd < 0:
        return None, None, None, None
    rad = math.radians(deg)
    u = round(-spd * math.sin(rad), 4)
    v = round(-spd * math.cos(rad), 4)
    onshore = round(-(u * math.sin(_ONSHORE_MAP_RAD) + v * math.cos(_ONSHORE_MAP_RAD)), 4)
    alongshore = round(u * math.sin(_ALONG_MAP_RAD) + v * math.cos(_ALONG_MAP_RAD), 4)
    return u, v, onshore, alongshore


def clear_live_cache() -> None:
    _LIVE_CACHE.clear()
    _MAP_FORECAST_CACHE.clear()
    _STATION_FORECAST_CACHE.clear()


def fetch_live_weather(lat: float | None, lon: float | None, timeout: float = 3.0) -> dict | None:
    """Pull current weather & today's daily ET0/summary from Open-Meteo Forecast API by (lat, lon)."""
    if os.getenv('WEBGIS_OPENMETEO_LIVE', '1').lower() in ('0', 'false', 'no'):
        return None
    lat_f = _finite(lat)
    lon_f = _finite(lon)
    if lat_f is None or lon_f is None:
        return None
    key = (round(lat_f, 4), round(lon_f, 4))
    now = time.monotonic()
    cached = _LIVE_CACHE.get(key)
    if cached is not None:
        expires_at, payload = cached
        if now < expires_at:
            return payload

    params = urllib.parse.urlencode({
        'latitude': f'{lat_f:.5f}',
        'longitude': f'{lon_f:.5f}',
        'timezone': 'Asia/Ho_Chi_Minh',
        'forecast_days': '2',
        'wind_speed_unit': 'ms',
        'current': 'temperature_2m,relative_humidity_2m,precipitation,pressure_msl,wind_speed_10m,wind_direction_10m',
        'daily': (
            'precipitation_sum,temperature_2m_mean,relative_humidity_2m_mean,'
            'wind_speed_10m_mean,wind_speed_10m_max,wind_direction_10m_dominant,et0_fao_evapotranspiration'
        ),
    })
    url = f'{_FORECAST_URL}?{params}'
    req = urllib.request.Request(url, headers={'User-Agent': 'webgis-dongthap/1.0'})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = json.loads(resp.read().decode('utf-8'))
    except (OSError, ValueError, KeyError):
        _LIVE_CACHE[key] = (now + _TTL_ERR_SEC, None)
        return None

    cur = raw.get('current') or {}
    daily = raw.get('daily') or {}
    daily_times = daily.get('time') or []
    idx = 0

    def _d(col):
        vals = daily.get(col)
        if isinstance(vals, list) and len(vals) > idx:
            return _finite(vals[idx])
        return None

    wind_spd = _finite(cur.get('wind_speed_10m'))
    if wind_spd is None:
        wind_spd = _d('wind_speed_10m_mean')
    wind_dir = _finite(cur.get('wind_direction_10m'))
    if wind_dir is None:
        wind_dir = _d('wind_direction_10m_dominant')

    temp_c = _finite(cur.get('temperature_2m'))
    if temp_c is None:
        temp_c = _d('temperature_2m_mean')
    rh_pct = _finite(cur.get('relative_humidity_2m'))
    if rh_pct is None:
        rh_pct = _d('relative_humidity_2m_mean')

    precip_today = _d('precipitation_sum')
    if precip_today is None:
        precip_today = _finite(cur.get('precipitation'))

    result = {
        'retrieved_at_utc': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
        'current_time': cur.get('time') or (daily_times[idx] if daily_times else None),
        'today_date': daily_times[idx] if daily_times else (cur.get('time', '')[:10] or None),
        'lat': lat_f,
        'lon': lon_f,
        'temp_c': temp_c,
        'rh_pct': rh_pct,
        'precip_mm': precip_today,
        'pressure_hpa': _finite(cur.get('pressure_msl')),
        'wind_speed_ms': wind_spd,
        'wind_dir_deg': wind_dir,
        'onshore_wind_ms': project_onshore(wind_spd, wind_dir),
        'et0_mm': _d('et0_fao_evapotranspiration'),
        'source': 'Open-Meteo Forecast API (tọa độ trạm)',
        'availability': 'LIVE',
    }
    _LIVE_CACHE[key] = (now + _TTL_OK_SEC, result)
    return result


def fetch_map_forecast_daily(timeout: float = 3.0) -> dict[str, list[dict]] | None:
    """Pull 13-day (past_days=3 + forecast_days=10) daily weather for the 4 map points in one request."""
    if os.getenv('WEBGIS_OPENMETEO_LIVE', '1').lower() in ('0', 'false', 'no'):
        return None
    today_iso = datetime.now(ZoneInfo('Asia/Ho_Chi_Minh')).date().isoformat()
    now = time.monotonic()
    cached = _MAP_FORECAST_CACHE.get(today_iso)
    if cached is not None and now < cached[0]:
        return cached[1]

    params = urllib.parse.urlencode({
        'latitude': ','.join(f'{lat:.6f}' for _, _, lat, _, _, _ in MAP_METEO_STATIONS),
        'longitude': ','.join(f'{lon:.6f}' for _, _, _, lon, _, _ in MAP_METEO_STATIONS),
        'timezone': 'Asia/Ho_Chi_Minh',
        'past_days': '3',
        'forecast_days': '10',
        'wind_speed_unit': 'ms',
        'daily': (
            'temperature_2m_mean,temperature_2m_max,precipitation_sum,'
            'pressure_msl_mean,wind_speed_10m_mean,wind_speed_10m_max,wind_direction_10m_dominant'
        ),
    })
    req = urllib.request.Request(f'{_FORECAST_URL}?{params}', headers={'User-Agent': 'webgis-dongthap/1.0'})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = json.loads(resp.read().decode('utf-8'))
    except (OSError, ValueError, KeyError):
        _MAP_FORECAST_CACHE[today_iso] = (now + _TTL_ERR_SEC, None)
        return None

    items = raw if isinstance(raw, list) else [raw]
    if len(items) != len(MAP_METEO_STATIONS):
        _MAP_FORECAST_CACHE[today_iso] = (now + _TTL_ERR_SEC, None)
        return None

    def _d(daily, col, idx):
        vals = daily.get(col)
        return _finite(vals[idx]) if isinstance(vals, list) and idx < len(vals) else None

    by_day: dict[str, list[dict]] = {}
    for (code, name, lat, lon, quality, role), entry in zip(MAP_METEO_STATIONS, items):
        daily = (entry or {}).get('daily') or {}
        for idx, day_str in enumerate(daily.get('time') or []):
            w_mean = _d(daily, 'wind_speed_10m_mean', idx)
            w_dir = _d(daily, 'wind_direction_10m_dominant', idx)
            u, v, onshore, alongshore = wind_uv_and_components(w_mean, w_dir)
            by_day.setdefault(day_str, []).append({
                'station_code': code,
                'station_name': name,
                'lat': lat,
                'lon': lon,
                'axis_role': role,
                'coordinate_quality': quality,
                'source_code': 'OPENMETEO_FORECAST_LIVE',
                'issue_date': today_iso,
                'source_label': 'Open-Meteo Forecast (trực tiếp)',
                'temp_mean_c': _d(daily, 'temperature_2m_mean', idx),
                'temp_max_c': _d(daily, 'temperature_2m_max', idx),
                'precip_sum_mm': _d(daily, 'precipitation_sum', idx),
                'msl_pressure_mean_hpa': _d(daily, 'pressure_msl_mean', idx),
                'wind_speed_mean_ms': w_mean,
                'wind_speed_max_ms': _d(daily, 'wind_speed_10m_max', idx),
                'wind_dir_dominant_deg': w_dir,
                'wind_u_ms': u,
                'wind_v_ms': v,
                'onshore_ms': onshore,
                'alongshore_ms': alongshore,
            })

    _MAP_FORECAST_CACHE[today_iso] = (now + _TTL_OK_SEC, by_day)
    return by_day


def fetch_station_forecast_daily(cell: str, timeout: float = 3.0) -> dict[str, dict]:
    """Pull 13-day daily Open-Meteo forecast for all 9 station cells in one request and return {day: row} for cell."""
    if os.getenv('WEBGIS_OPENMETEO_LIVE', '1').lower() in ('0', 'false', 'no'):
        return {}
    today_iso = datetime.now(ZoneInfo('Asia/Ho_Chi_Minh')).date().isoformat()
    now = time.monotonic()
    cached = _STATION_FORECAST_CACHE.get(today_iso)
    if cached is not None and now < cached[0]:
        return (cached[1] or {}).get(cell, {})

    params = urllib.parse.urlencode({
        'latitude': ','.join(f'{lat:.6f}' for _, lat, _, _ in ALL_METEO_STATIONS),
        'longitude': ','.join(f'{lon:.6f}' for _, _, lon, _ in ALL_METEO_STATIONS),
        'timezone': 'Asia/Ho_Chi_Minh',
        'past_days': '3',
        'forecast_days': '10',
        'wind_speed_unit': 'ms',
        'daily': (
            'temperature_2m_mean,temperature_2m_max,relative_humidity_2m_mean,precipitation_sum,'
            'pressure_msl_mean,wind_speed_10m_mean,wind_speed_10m_max,wind_direction_10m_dominant,'
            'et0_fao_evapotranspiration'
        ),
    })
    req = urllib.request.Request(f'{_FORECAST_URL}?{params}', headers={'User-Agent': 'webgis-dongthap/1.0'})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = json.loads(resp.read().decode('utf-8'))
    except (OSError, ValueError, KeyError):
        _STATION_FORECAST_CACHE[today_iso] = (now + _TTL_ERR_SEC, None)
        return {}

    items = raw if isinstance(raw, list) else [raw]
    if len(items) != len(ALL_METEO_STATIONS):
        _STATION_FORECAST_CACHE[today_iso] = (now + _TTL_ERR_SEC, None)
        return {}

    def _d(daily, col, idx):
        vals = daily.get(col)
        return _finite(vals[idx]) if isinstance(vals, list) and idx < len(vals) else None

    by_station: dict[str, dict[str, dict]] = {}
    for (code, _, _, axis), entry in zip(ALL_METEO_STATIONS, items):
        daily = (entry or {}).get('daily') or {}
        st_rows = by_station.setdefault(code, {})
        for idx, day_str in enumerate(daily.get('time') or []):
            w_mean = _d(daily, 'wind_speed_10m_mean', idx)
            w_dir = _d(daily, 'wind_direction_10m_dominant', idx)
            st_rows[day_str] = {
                'day': day_str,
                'source_code': 'OPENMETEO_FORECAST_LIVE',
                'precip_sum_mm': _d(daily, 'precipitation_sum', idx),
                'temp_mean_c': _d(daily, 'temperature_2m_mean', idx),
                'temp_max_c': _d(daily, 'temperature_2m_max', idx),
                'rh_mean_pct': _d(daily, 'relative_humidity_2m_mean', idx),
                'msl_pressure_mean_hpa': _d(daily, 'pressure_msl_mean', idx),
                'et0_sum_mm': _d(daily, 'et0_fao_evapotranspiration', idx),
                'wind_speed_mean_ms': w_mean,
                'wind_speed_max_ms': _d(daily, 'wind_speed_10m_max', idx),
                'wind_dir_dominant_deg': w_dir,
                'onshore_wind_mean_ms': project_onshore(w_mean, w_dir, axis_deg=axis),
            }

    _STATION_FORECAST_CACHE[today_iso] = (now + _TTL_OK_SEC, by_station)
    return by_station.get(cell, {})


@lru_cache(maxsize=2)
def load_archive_daily() -> dict[str, dict[str, dict]]:
    """Load 9-station continuous daily Open-Meteo archive + recent CSV (2020-01-01..2026-12-06)."""
    out: dict[str, dict[str, dict]] = {}
    if not ARCHIVE_CSV.exists():
        return out
    with ARCHIVE_CSV.open('r', encoding='utf-8-sig', newline='') as stream:
        for row in csv.DictReader(stream):
            code = (row.get('station_code') or '').strip()
            day = (row.get('date') or '').strip()
            if not code or not day:
                continue
            wind_mean = _finite(row.get('wind_speed_10m_mean'))
            wind_dir = _finite(row.get('wind_direction_10m_dominant'))
            src = (row.get('source') or 'archive').strip().lower()
            source_code = 'OPENMETEO_FORECAST_RECENT_CSV' if 'forecast' in src else 'OPENMETEO_ARCHIVE_CSV'
            out.setdefault(code, {})[day] = {
                'day': day,
                'source_code': source_code,
                'precip_sum_mm': _finite(row.get('precipitation_sum')),
                'temp_mean_c': _finite(row.get('temperature_2m_mean')),
                'temp_max_c': _finite(row.get('temperature_2m_max')),
                'temp_min_c': _finite(row.get('temperature_2m_min')),
                'rh_mean_pct': _finite(row.get('relative_humidity_2m_mean')),
                'msl_pressure_mean_hpa': _finite(row.get('pressure_msl_mean')),
                'et0_sum_mm': _finite(row.get('et0_fao_evapotranspiration')),
                'wind_speed_mean_ms': wind_mean,
                'wind_speed_max_ms': _finite(row.get('wind_speed_10m_max')),
                'wind_dir_dominant_deg': wind_dir,
                'onshore_wind_mean_ms': project_onshore(wind_mean, wind_dir),
            }
    return out
