"""Fetch and freeze Open-Meteo Historical Forecast daily data (2022-01-01..today VN) for the 9 canonical stations."""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from scripts.etl_meteo.config import DEFAULT_STATIONS, TZ_VN

HISTORICAL_FORECAST_URL = 'https://historical-forecast-api.open-meteo.com/v1/forecast'
OUT_DIR = ROOT / 'data/external/openmeteo_historical_forecast_20261211'
RAW_DIR = OUT_DIR / 'raw'
DAILY_VARS = (
    'precipitation_sum',
    'temperature_2m_mean',
    'pressure_msl_mean',
    'wind_speed_10m_max',
    'wind_speed_10m_mean',
    'wind_direction_10m_dominant',
    'et0_fao_evapotranspiration',
)
CSV_COLUMNS = (
    'station_code',
    'date',
    'source',
    *DAILY_VARS[:6],
    'onshore_wind_mean_ms',
    'et0_fao_evapotranspiration',
)
ONSHORE_AXIS_DEG = 115.0
REQUEST_DELAY_SEC = 1.5
MAX_RETRIES = 5
RETRY_CODES = {429, 500, 502, 503, 504}


def _finite(val) -> float | None:
    if val is None or val == '':
        return None
    try:
        out = float(val)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def project_onshore(speed_ms: float | None, direction_deg: float | None, axis_deg: float = ONSHORE_AXIS_DEG) -> float | None:
    spd = _finite(speed_ms)
    deg = _finite(direction_deg)
    if spd is None or deg is None or spd < 0:
        return None
    return round(spd * math.cos(math.radians(deg - axis_deg)), 4)


def _sha256_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _fetch_json(url: str) -> bytes:
    last_exc: Exception | None = None
    for attempt in range(1, MAX_RETRIES + 1):
        req = urllib.request.Request(url, headers={'User-Agent': 'DongThap-Saltwater-MeteoETL/1.0'})
        try:
            with urllib.request.urlopen(req, timeout=30.0) as resp:
                return resp.read()
        except urllib.error.HTTPError as exc:
            last_exc = exc
            if exc.code in RETRY_CODES and attempt < MAX_RETRIES:
                retry_hdr = exc.headers.get('Retry-After') if exc.headers else None
                try:
                    wait = float(retry_hdr) if retry_hdr else (10.0 * attempt if exc.code == 429 else 1.5 * (2 ** (attempt - 1)))
                except ValueError:
                    wait = 10.0 * attempt
                time.sleep(min(wait, 65.0))
                continue
            raise
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_exc = exc
            if attempt < MAX_RETRIES:
                time.sleep(0.8 * (2 ** (attempt - 1)))
                continue
            raise
    assert last_exc is not None
    raise last_exc


def fetch_and_freeze(start_date: str = '2022-01-01', end_date: str | None = None, *, force: bool = False) -> dict:
    today_vn = datetime.now(timezone.utc).astimezone(TZ_VN).date().isoformat()
    end_day = end_date or today_vn
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    RAW_DIR.mkdir(parents=True, exist_ok=True)

    rows: list[dict[str, str | float]] = []
    files: list[dict] = []
    missing_counts = {col: 0 for col in (*DAILY_VARS, 'onshore_wind_mean_ms')}
    retrieved_at = datetime.now(timezone.utc).isoformat()
    fetched_any = False

    for st in DEFAULT_STATIONS:
        params = urllib.parse.urlencode({
            'latitude': f'{st.lat:.6f}',
            'longitude': f'{st.lon:.6f}',
            'start_date': start_date,
            'end_date': end_day,
            'daily': ','.join(DAILY_VARS),
            'timezone': 'Asia/Ho_Chi_Minh',
            'wind_speed_unit': 'ms',
        })
        url = f'{HISTORICAL_FORECAST_URL}?{params}'
        raw_path = RAW_DIR / f'{st.station_code}_historical_forecast.json'
        if raw_path.is_file() and not force:
            raw_bytes = raw_path.read_bytes()
        else:
            if fetched_any:
                time.sleep(REQUEST_DELAY_SEC)
            raw_bytes = _fetch_json(url)
            raw_path.write_bytes(raw_bytes)
            fetched_any = True
        payload = json.loads(raw_bytes.decode('utf-8'))
        daily = payload.get('daily') or {}
        times = daily.get('time') or []
        if not times:
            raise ValueError(f'Empty historical forecast response for {st.station_code}')

        files.append({
            'station_code': st.station_code,
            'file': f'raw/{raw_path.name}',
            'url': url,
            'bytes': len(raw_bytes),
            'sha256': _sha256_bytes(raw_bytes),
            'rows': len(times),
            'first_date': times[0],
            'last_date': times[-1],
        })

        for row_i, day_str in enumerate(times):
            rec: dict[str, object] = {
                'station_code': st.station_code,
                'date': day_str,
                'source': 'historical_forecast',
            }
            for col in DAILY_VARS:
                arr = daily.get(col) or []
                val = _finite(arr[row_i]) if row_i < len(arr) else None
                if val is None:
                    missing_counts[col] += 1
                    rec[col] = ''
                else:
                    rec[col] = val
            onshore = project_onshore(
                _finite(rec.get('wind_speed_10m_mean')),
                _finite(rec.get('wind_direction_10m_dominant')),
                axis_deg=st.onshore_axis_deg,
            )
            if onshore is None:
                missing_counts['onshore_wind_mean_ms'] += 1
                rec['onshore_wind_mean_ms'] = ''
            else:
                rec['onshore_wind_mean_ms'] = onshore
            rows.append(rec)

    rows.sort(key=lambda r: (str(r['station_code']), str(r['date'])))
    csv_path = OUT_DIR / 'daily.csv'
    with csv_path.open('w', encoding='utf-8', newline='\n') as stream:
        writer = csv.DictWriter(stream, fieldnames=CSV_COLUMNS, lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)

    csv_bytes = csv_path.read_bytes()
    manifest = {
        'source_id': 'openmeteo_historical_forecast_20261211',
        'endpoint': HISTORICAL_FORECAST_URL,
        'license': 'Open-Meteo (CC BY 4.0, non-commercial free tier)',
        'retrieved_at_utc': retrieved_at,
        'start_date': start_date,
        'end_date': end_day,
        'stations': [st.station_code for st in DEFAULT_STATIONS],
        'total_rows': len(rows),
        'missing_counts': missing_counts,
        'daily_csv': {
            'file': 'daily.csv',
            'bytes': len(csv_bytes),
            'sha256': _sha256_bytes(csv_bytes),
        },
        'files': files,
    }
    manifest_path = OUT_DIR / 'manifest.json'
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument('--start-date', default='2022-01-01')
    parser.add_argument('--end-date', default='2026-12-11')
    parser.add_argument('--force', action='store_true')
    args = parser.parse_args()
    manifest = fetch_and_freeze(start_date=args.start_date, end_date=args.end_date, force=args.force)
    print(json.dumps({
        'source_id': manifest['source_id'],
        'start_date': manifest['start_date'],
        'end_date': manifest['end_date'],
        'stations': len(manifest['stations']),
        'total_rows': manifest['total_rows'],
        'missing_counts': manifest['missing_counts'],
        'daily_csv_sha256': manifest['daily_csv']['sha256'],
    }, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
