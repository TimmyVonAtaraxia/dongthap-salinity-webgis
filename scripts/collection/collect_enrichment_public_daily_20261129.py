"""Collect Vàm Kênh gauge level or Cửa Tiểu daily wind from public APIs."""

import argparse
from datetime import datetime, timezone
from hashlib import file_digest
import json
from pathlib import Path

import pandas as pd
import requests

ROOT = Path(__file__).resolve().parents[2]
import sys  # noqa: E402
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from backend.paths import source_dir  # noqa: E402
BASE = ROOT / "data/external"
INVENTORY = source_dir("mrc_inventory_20261129") / "inventory.json"
MRC = "https://timeseries.api.mrcmekong.org/api/v1/ts/data/timeSeriesCorrectedData"
HFWQM = "https://data-services.mrcmekong.org/api/v1/hfwqm/export"
WEATHER = "https://archive-api.open-meteo.com/v1/archive"
WIND = ["wind_speed_10m_max", "wind_direction_10m_dominant", "wind_gusts_10m_max"]
FOLDERS = {"vamkenh": "mrc_vamkenh_wl_2024_2026_20261129", "wind": "openmeteo_cuatieu_daily_20261129"}
MAX_MRC_BYTES = 25_000_000


def save(original: Path, response: requests.Response, files: list, max_bytes: int) -> dict:
    response.raise_for_status()
    with original.with_suffix(".part").open("wb") as stream:
        written = 0
        for block in response.iter_content(65536):
            written += len(block)
            if written > max_bytes:
                raise ValueError("Response exceeds source budget")
            stream.write(block)
    data = json.loads(original.with_suffix(".part").read_bytes())
    original.with_suffix(".part").replace(original)
    record_file(original, files, response.url)
    return data


def record_file(path: Path, files: list, url: str | None = None) -> None:
    with path.open("rb") as stream:
        digest = file_digest(stream, "sha256").hexdigest()
    files.append({"file": path.name, "url": url, "bytes": path.stat().st_size, "sha256": digest})


def vamkenh(folder: Path, manifest: dict) -> tuple[pd.DataFrame, str, int]:
    inventory = json.loads(INVENTORY.read_text(encoding="utf-8"))
    sensor = next(row for row in inventory if row["stationCode"] == "985203"
                  and row["parameter"] == "Water Level" and row["label"] == "Telemetry")
    endpoint = f"{MRC}/{sensor['uniqueId']}"
    if sensor["unit"] != "m":
        raise ValueError("MRC inventory unit mismatch")
    all_points = []
    for year in range(2024, 2027):
        start = f"{year}-01-01T00:00:00+07:00"
        end = f"{year}-12-31T23:59:59+07:00" if year < 2026 else "2026-11-28T23:59:59+07:00"
        # The endpoint accepts ISO timestamps in UTC, while bounds describe
        # inclusive Vietnamese calendar days.
        available_end = min(datetime.fromisoformat(end), datetime.fromisoformat(sensor["correctedEndTime"]))
        params = {"sd": datetime.fromisoformat(start).astimezone(timezone.utc).isoformat(),
                  "ed": available_end.astimezone(timezone.utc).isoformat()}
        try:
            with requests.get(endpoint, params=params, timeout=(12, 60), stream=True) as response:
                document = save(folder / f"telemetry_{year}.json", response, manifest["files"], MAX_MRC_BYTES)
            if not isinstance(document.get("Points"), list) or document.get("Unit") not in (None, "m"):
                raise ValueError("MRC response does not match the inventory")
            for point in document.get("Points", []):
                all_points.append((point["Timestamp"], point.get("Value", {}).get("Numeric")))
        except (requests.RequestException, ValueError, KeyError, TypeError) as exc:
            manifest["errors"].append({"url": endpoint, "year": year, "error": str(exc)})
    if not any(item.get("scope") == "optional probe" for item in manifest["errors"]):
        try:
            with requests.get(HFWQM, timeout=30, stream=True) as response:
                manifest["hfwqm_probe_status"] = response.status_code
                response.raise_for_status()
        except requests.RequestException as exc:
            manifest["errors"].append({"url": HFWQM, "error": str(exc), "scope": "optional probe"})
    if not all_points:
        raise ValueError("No verified telemetry points available for 2024–2026")
    frame = pd.DataFrame(all_points, columns=["observation_time", "level_m"])
    frame["date_local"] = pd.to_datetime(frame.observation_time, format="mixed", utc=True).dt.tz_convert(
        "Asia/Ho_Chi_Minh").dt.date
    frame["level_m"] = pd.to_numeric(frame.level_m, errors="coerce")
    frame["duplicate_timestamp"] = frame.observation_time.duplicated(keep=False)
    normalized = folder / "telemetry.csv"
    frame.to_csv(normalized, index=False, lineterminator="\n")
    record_file(normalized, manifest["files"], endpoint)
    daily = frame.groupby("date_local").level_m.agg(
        n="count", level_mean_m="mean", level_min_m="min", level_max_m="max").reset_index()
    manifest.update(source_url=endpoint, unit_evidence="MRC inventory: Water Level, m",
                    license="MRC portal. Verify redistribution terms.")
    return daily, "water_level_daily.csv", len(frame)


def wind(folder: Path, manifest: dict) -> tuple[pd.DataFrame, str, int]:
    params = {
        "latitude": 10.2635, "longitude": 106.7504, "start_date": "2015-01-01", "end_date": "2026-11-27",
        "daily": ",".join(WIND + ["pressure_msl_mean"]), "timezone": "Asia/Ho_Chi_Minh", "wind_speed_unit": "ms",
    }
    doc = None
    with requests.get(WEATHER, params=params, timeout=(12, 30), stream=True) as response:
        if response.status_code == 400 and "pressure_msl_mean" in response.text:
            error_path = folder / "unsupported_pressure_response.json"
            error_path.write_bytes(response.content)
            record_file(error_path, manifest["files"], response.url)
            manifest["errors"].append({"variable": "pressure_msl_mean", "error": "Daily API rejected variable"})
            params["daily"] = ",".join(WIND)
        else:
            doc = save(folder / "weather.json", response, manifest["files"], 4_000_000)
    if doc is None:
        with requests.get(WEATHER, params=params, timeout=(12, 30), stream=True) as response:
            doc = save(folder / "weather.json", response, manifest["files"], 4_000_000)
    daily = pd.DataFrame(doc["daily"]).rename(columns={"time": "date_local"})
    if daily.date_local.duplicated().any():
        raise ValueError("Duplicate dates from Open-Meteo")
    manifest.update(source_url=WEATHER, unit_evidence=doc["daily_units"], license="CC BY 4.0 with attribution",
                    grid_point={"lat": doc["latitude"], "lon": doc["longitude"]})
    return daily, "daily.csv", len(daily)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", choices=FOLDERS)
    parser.add_argument("--retry-failed", action="store_true")
    args = parser.parse_args()
    source = args.source
    folder = source_dir(FOLDERS[source])
    previous = {}
    if args.retry_failed:
        manifest_path = folder / "manifest.json"
        previous = json.loads(manifest_path.read_text(encoding="utf-8"))
        if previous.get("qa_status") != "FAILED" or any(folder.glob("telemetry*")):
            raise ValueError("Retry requires a failed run without saved telemetry")
        manifest_path.rename(folder / "first_attempt.json")
    else:
        folder.mkdir(parents=True, exist_ok=False)
    manifest = {"source_id": FOLDERS[source], "source_url": MRC if source == "vamkenh" else WEATHER,
                "retrieved_at_utc": datetime.now(timezone.utc).isoformat(), "retrieved_by": "automated collection script",
                "files": [], "errors": [], "available_at": "unknown", "time_zone": "Asia/Ho_Chi_Minh",
                "license": "unknown", "unit_evidence": None, "source_rows": 0, "normalized_rows": 0,
                "source_example_rows": [], "coverage": {}}
    if previous:
        record_file(folder / "first_attempt.json", manifest["files"])
        manifest["errors"].extend(item for item in previous["errors"] if item.get("scope") == "optional probe")
    try:
        data, filename, source_rows = (vamkenh if source == "vamkenh" else wind)(folder, manifest)
        output = folder / filename
        data.to_csv(output, index=False, lineterminator="\n")
        record_file(output, manifest["files"], manifest["source_url"])
        manifest.update(source_rows=source_rows, normalized_rows=len(data),
                        source_example_rows=data.head(3).astype(str).to_dict("records"),
                        qa_status="PARTIAL" if manifest["errors"] else "NORMALIZED")
        manifest["coverage"][source] = {"first": str(data.date_local.min()), "last": str(data.date_local.max()),
                                        "rows": len(data), "missing_by_column": data.isna().sum().to_dict()}
    except (requests.RequestException, ValueError, OSError, KeyError) as exc:
        manifest["errors"].append({"error": str(exc)})
        manifest["qa_status"] = "FAILED"
    finally:
        (folder / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
                                              encoding="utf-8")
    print(f"{source}: {manifest['qa_status']} ({manifest['normalized_rows']} daily rows)")
    if manifest["qa_status"] == "FAILED":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
