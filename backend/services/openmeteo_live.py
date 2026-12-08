"""Live Open-Meteo weather fetcher (by station lat/lon) and local continuous archive loader.

Stdlib-only (no external `requests` dependency). Fails gracefully with short timeouts and caches
responses in memory so offline/sandboxed environments fall back immediately to PostgreSQL/CSV.
"""
from __future__ import annotations

import csv
from functools import lru_cache
import json
import math
import os
from pathlib import Path
import time
import urllib.parse
import urllib.request

ROOT = Path(__file__).resolve().parents[2]
ARCHIVE_CSV = ROOT / 'data/external/openmeteo_stations_daily_20261207/daily.csv'
ONSHORE_AXIS_DEG = 115.0  # ESE estuary axis matching scripts/etl_meteo/transform.py
_FORECAST_URL = 'https://api.open-meteo.com/v1/forecast'
_TTL_OK_SEC = 900.0
_TTL_ERR_SEC = 60.0
_LIVE_CACHE: dict[tuple[float, float], tuple[float, dict | None]] = {}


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


def clear_live_cache() -> None:
    _LIVE_CACHE.clear()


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
