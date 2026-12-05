"""Bronze extraction layer: fetch Open-Meteo Forecast & ERA5 Archive with SHA-256 manifests."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import hashlib
import json
from pathlib import Path
import time
from typing import Sequence

import httpx

from scripts.etl_meteo.config import (
    ARCHIVE_URL,
    ERA5_LAG_DAYS,
    FORECAST_URL,
    HOURLY_VARS,
    RAW_DIR,
    TZ_VN,
    MeteoStation,
)

REQUEST_INTERVAL_SEC = 0.4
MAX_RETRIES = 3
RETRY_STATUSES = {429, 500, 502, 503, 504}


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso_utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def parse_server_utc(response: httpx.Response, fallback_utc: datetime) -> datetime:
    date_hdr = response.headers.get("Date")
    if not date_hdr:
        return fallback_utc
    try:
        parsed = parsedate_to_datetime(date_hdr)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except (TypeError, ValueError):
        return fallback_utc


def _make_client() -> httpx.Client:
    return httpx.Client(
        timeout=httpx.Timeout(connect=15.0, read=60.0, write=15.0, pool=15.0),
        follow_redirects=True,
        headers={"User-Agent": "DongThap-Saltwater-MeteoETL/1.0"},
    )


def _get_with_retry(client: httpx.Client, url: str, params: dict) -> httpx.Response:
    last_exc: Exception | None = None
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            resp = client.get(url, params=params)
            if resp.status_code in RETRY_STATUSES and attempt < MAX_RETRIES:
                time.sleep(0.8 * (2 ** (attempt - 1)))
                continue
            resp.raise_for_status()
            return resp
        except (httpx.TimeoutException, httpx.TransportError, httpx.HTTPStatusError) as exc:
            last_exc = exc
            is_retryable_status = isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code in RETRY_STATUSES
            is_transport = isinstance(exc, (httpx.TimeoutException, httpx.TransportError))
            if attempt < MAX_RETRIES and (is_retryable_status or is_retryable_status or is_transport):
                time.sleep(0.8 * (2 ** (attempt - 1)))
                continue
            raise
    assert last_exc is not None
    raise last_exc


def probe_server_today_vn(client: httpx.Client | None = None) -> date:
    """Ask Open-Meteo HTTP Date header for real-world VN date so local clock skew cannot break archive bounds."""
    own = client is None
    cli = _make_client() if own else client
    try:
        resp = _get_with_retry(
            cli,
            FORECAST_URL,
            {"latitude": 10.27, "longitude": 106.73, "timezone": "Asia/Ho_Chi_Minh", "forecast_days": 1},
        )
        srv_utc = parse_server_utc(resp, utc_now())
        return srv_utc.astimezone(TZ_VN).date()
    finally:
        if own:
            cli.close()


def _run_dir(source_code: str, run_id: str, now_vn_date: date) -> Path:
    path = RAW_DIR / source_code / now_vn_date.isoformat() / run_id
    path.mkdir(parents=True, exist_ok=True)
    return path


def _save_station_json(
    run_dir: Path,
    station: MeteoStation,
    resp: httpx.Response,
    retrieved_at: datetime,
) -> tuple[Path, dict, dict]:
    raw_bytes = resp.content
    payload = json.loads(raw_bytes.decode("utf-8"))
    if "hourly" not in payload or "time" not in payload["hourly"]:
        raise ValueError(f"Missing hourly payload for {station.station_code}")

    file_path = run_dir / f"{station.station_code}.json"
    file_path.write_bytes(raw_bytes)
    sha = hashlib.sha256(raw_bytes).hexdigest()
    srv_utc = parse_server_utc(resp, retrieved_at)

    record = {
        "station_code": station.station_code,
        "file": file_path.name,
        "url": str(resp.url),
        "http_status": resp.status_code,
        "bytes": len(raw_bytes),
        "sha256": sha,
        "retrieved_at_utc": iso_utc(retrieved_at),
        "server_date_utc": iso_utc(srv_utc),
        "server_today_vn": srv_utc.astimezone(TZ_VN).date().isoformat(),
        "hourly_count": len(payload["hourly"]["time"]),
    }
    return file_path, payload, record


def _write_manifest(run_dir: Path, manifest: dict) -> tuple[Path, str]:
    manifest_path = run_dir / "manifest.json"
    raw = (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    manifest_path.write_bytes(raw)
    return manifest_path, hashlib.sha256(raw).hexdigest()


def extract_forecast(
    stations: Sequence[MeteoStation],
    run_id: str,
    *,
    past_days: int = 3,
    forecast_days: int = 10,
) -> dict:
    """Fetch Open-Meteo forecast (+ past_days) for all stations into Bronze storage."""
    started_at = utc_now()
    run_dir: Path | None = None
    records: list[dict] = []
    payloads: list[dict] = []
    errors: list[dict] = []

    with _make_client() as client:
        for idx, st in enumerate(stations):
            if idx > 0:
                time.sleep(REQUEST_INTERVAL_SEC)
            params = {
                "latitude": st.lat,
                "longitude": st.lon,
                "hourly": ",".join(HOURLY_VARS),
                "timezone": "Asia/Ho_Chi_Minh",
                "wind_speed_unit": "ms",
                "precipitation_unit": "mm",
                "temperature_unit": "celsius",
                "past_days": past_days,
                "forecast_days": forecast_days,
            }
            try:
                resp = _get_with_retry(client, FORECAST_URL, params)
                now_dt = utc_now()
                srv_utc = parse_server_utc(resp, now_dt)
                if run_dir is None:
                    run_dir = _run_dir("OPENMETEO_FORECAST", run_id, srv_utc.astimezone(TZ_VN).date())
                file_path, payload, rec = _save_station_json(run_dir, st, resp, now_dt)
                records.append(rec)
                payloads.append(
                    {
                        "station": st,
                        "payload": payload,
                        "file_path": file_path,
                        "retrieved_at_utc": now_dt,
                        "server_today_vn": srv_utc.astimezone(TZ_VN).date(),
                    }
                )
            except Exception as exc:
                errors.append({"station_code": st.station_code, "error": f"{type(exc).__name__}: {exc}"})

    if run_dir is None:
        run_dir = _run_dir("OPENMETEO_FORECAST", run_id, started_at.astimezone(TZ_VN).date())

    manifest = {
        "run_id": run_id,
        "source_code": "OPENMETEO_FORECAST",
        "started_at_utc": iso_utc(started_at),
        "completed_at_utc": iso_utc(utc_now()),
        "parameters": {"past_days": past_days, "forecast_days": forecast_days, "hourly": list(HOURLY_VARS)},
        "stations_requested": len(stations),
        "stations_succeeded": len(records),
        "files": records,
        "errors": errors,
    }
    manifest_path, manifest_sha = _write_manifest(run_dir, manifest)
    return {
        "run_dir": run_dir,
        "manifest_path": manifest_path,
        "manifest_sha256": manifest_sha,
        "manifest": manifest,
        "items": payloads,
        "errors": errors,
    }


def extract_era5_archive(
    stations: Sequence[MeteoStation],
    run_id: str,
    *,
    start_date: date,
    end_date: date | None = None,
) -> dict:
    """Fetch Open-Meteo ERA5 reanalysis archive for all stations into Bronze storage."""
    started_at = utc_now()
    records: list[dict] = []
    payloads: list[dict] = []
    errors: list[dict] = []

    with _make_client() as client:
        server_today_vn = probe_server_today_vn(client)
        effective_end = end_date if end_date is not None else (server_today_vn - timedelta(days=ERA5_LAG_DAYS))
        max_safe_end = server_today_vn - timedelta(days=1)
        if effective_end > max_safe_end:
            effective_end = max_safe_end
        if start_date > effective_end:
            raise ValueError(f"start_date {start_date} is after effective end_date {effective_end}")

        run_dir = _run_dir("OPENMETEO_ERA5", run_id, server_today_vn)

        for idx, st in enumerate(stations):
            if idx > 0:
                time.sleep(REQUEST_INTERVAL_SEC)
            params = {
                "latitude": st.lat,
                "longitude": st.lon,
                "start_date": start_date.isoformat(),
                "end_date": effective_end.isoformat(),
                "models": "era5",
                "hourly": ",".join(HOURLY_VARS),
                "timezone": "Asia/Ho_Chi_Minh",
                "wind_speed_unit": "ms",
                "precipitation_unit": "mm",
                "temperature_unit": "celsius",
            }
            try:
                resp = _get_with_retry(client, ARCHIVE_URL, params)
                now_dt = utc_now()
                srv_utc = parse_server_utc(resp, now_dt)
                file_path, payload, rec = _save_station_json(run_dir, st, resp, now_dt)
                records.append(rec)
                payloads.append(
                    {
                        "station": st,
                        "payload": payload,
                        "file_path": file_path,
                        "retrieved_at_utc": now_dt,
                        "server_today_vn": srv_utc.astimezone(TZ_VN).date(),
                    }
                )
            except Exception as exc:
                errors.append({"station_code": st.station_code, "error": f"{type(exc).__name__}: {exc}"})

    manifest = {
        "run_id": run_id,
        "source_code": "OPENMETEO_ERA5",
        "started_at_utc": iso_utc(started_at),
        "completed_at_utc": iso_utc(utc_now()),
        "parameters": {
            "models": "era5",
            "start_date": start_date.isoformat(),
            "end_date": effective_end.isoformat(),
            "hourly": list(HOURLY_VARS),
        },
        "stations_requested": len(stations),
        "stations_succeeded": len(records),
        "files": records,
        "errors": errors,
    }
    manifest_path, manifest_sha = _write_manifest(run_dir, manifest)
    return {
        "run_dir": run_dir,
        "manifest_path": manifest_path,
        "manifest_sha256": manifest_sha,
        "manifest": manifest,
        "start_date": start_date,
        "end_date": effective_end,
        "items": payloads,
        "errors": errors,
    }
