"""Collect and audit public source data for the 2026-11-29 enrichment plan.

Each command creates a new dated source directory. Nothing is loaded into the DB.
Requires pandas and (for FES only) numpy, netCDF4 and pyfes.
"""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
DAY = "20261129"
BASE = ROOT / "data" / "external"
MRC = "https://timeseries.api.mrcmekong.org/api/v1/"
TARGET_CODES = {"985203", "019827", "019805", "019804"}
NOAA = {
    "oni": ("https://psl.noaa.gov/data/correlation/oni.data", 99.9),
    "pdo": ("https://psl.noaa.gov/data/correlation/pdo.data", -9999.0),
}
DATA_TYPES = {"OBSERVED", "REPORTED_BULLETIN", "REANALYSIS", "FORECAST",
              "SIMULATED", "REMOTE_SENSING_PROXY", "INTERPOLATED"}


def sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def stamp() -> str:
    return datetime.now(timezone.utc).isoformat()


def write_json(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def new_bundle(name: str, data_type: str, source_url: str) -> tuple[Path, dict]:
    if data_type not in DATA_TYPES:
        raise ValueError(data_type)
    folder = BASE / f"{name}_{DAY}"
    folder.mkdir(parents=True, exist_ok=False)
    manifest = {"schema_version": 1, "source_id": name, "source_url": source_url,
                "retrieved_at_utc": stamp(), "retrieved_by": "automated collection script",
                "data_type": data_type, "use_role": "candidate; no new holdout frozen",
                "license": "unknown; verify before redistribution", "files": [],
                "time_policy": "Preserve source timestamps; available_at unknown unless published",
                "errors": [], "qa_status": "PENDING"}
    return folder, manifest


def register(folder: Path, manifest: dict, file: Path, kind: str, rows: int | None = None,
             url: str | None = None) -> None:
    item = {"file": str(file.relative_to(folder)), "kind": kind,
            "bytes": file.stat().st_size, "sha256": sha(file)}
    if rows is not None:
        item["rows"] = rows
    if url is not None:
        item["url"] = url
    manifest["files"].append(item)


def download(url: str, path: Path, limit: int = 25_000_000) -> None:
    request = Request(url, headers={"User-Agent": "TLCN-academic-data-collection/1.0"})
    with urlopen(request, timeout=30) as response:
        blob = response.read(limit + 1)
    if len(blob) > limit:
        raise ValueError(f"Response exceeds {limit} bytes: {url}")
    path.write_bytes(blob)


def coverage(frame: pd.DataFrame, time_col: str, key_col: str, value_col: str) -> dict:
    out = {}
    for key, part in frame.groupby(key_col, dropna=False):
        times = pd.to_datetime(part.loc[part[value_col].notna(), time_col], errors="coerce", utc=True).dropna().sort_values()
        days = times.dt.date.drop_duplicates()
        months = times.dt.tz_localize(None).dt.to_period("M").drop_duplicates()
        gaps = times.diff().dropna().dt.total_seconds().div(86400)
        out[str(key)] = {"rows": len(part), "nonmissing_values": int(part[value_col].notna().sum()),
                         "days": len(days), "months": len(months),
                         "first": times.iloc[0].isoformat() if len(times) else None,
                         "last": times.iloc[-1].isoformat() if len(times) else None,
                         "largest_gap_days": float(gaps.max()) if len(gaps) else None,
                         "duplicate_timestamps": int(times.duplicated(keep=False).sum())}
    return out


def collect_mrc() -> Path:
    folder, manifest = new_bundle("mrc_inventory", "OBSERVED", MRC + "ts/inventory/timeSeriesList")
    try:
        raw = folder / "inventory.json"
        download(manifest["source_url"], raw)
        register(folder, manifest, raw, "original", url=manifest["source_url"])
        inventory = json.loads(raw.read_text(encoding="utf-8"))
        if not isinstance(inventory, list):
            raise ValueError("Unexpected MRC inventory structure")
        selected = [r for r in inventory if str(r.get("stationCode")) in TARGET_CODES
                    or "Binh Dai" in str(r.get("stationName", ""))]
        manifest["inventory_rows"] = len(inventory)
        manifest["target_series"] = len(selected)
        with (folder / "target_inventory.csv").open("w", newline="", encoding="utf-8-sig") as stream:
            fields = ["uniqueId", "stationCode", "stationName", "parameter", "label", "unit",
                      "interval", "correctedStartTime", "correctedEndTime", "latitude", "longitude"]
            writer = csv.DictWriter(stream, fieldnames=fields)
            writer.writeheader()
            writer.writerows({k: row.get(k) for k in fields} for row in selected)
        register(folder, manifest, folder / "target_inventory.csv", "normalized", len(selected))
        wanted = [r for r in selected if r.get("parameter") in {"Conductivity", "Water Temperature"}]
        rows = []
        for series in wanted:
            uid = series["uniqueId"]
            start = max(pd.Timestamp(series["correctedStartTime"]), pd.Timestamp("2015-01-01T00:00:00Z"))
            end = pd.Timestamp(series["correctedEndTime"])
            if start > end:
                continue
            url = MRC + "ts/data/timeSeriesCorrectedData/" + uid + "?" + urlencode({
                "sd": start.isoformat(), "ed": end.isoformat()})
            original = folder / f"series_{uid}.json"
            try:
                download(url, original)
                register(folder, manifest, original, "original", url=url)
                payload = json.loads(original.read_text(encoding="utf-8"))
                if payload.get("UniqueId") != uid:
                    raise ValueError("Series UID mismatch")
                for index, point in enumerate(payload.get("Points", [])):
                    number = point.get("Value", {}).get("Numeric")
                    value = number if isinstance(number, (int, float)) and not isinstance(number, bool) and math.isfinite(number) else None
                    when = point.get("Timestamp")
                    flags = []
                    if value is None:
                        flags.append("MISSING_OR_NONFINITE")
                    elif value < 0 and series["parameter"] == "Conductivity":
                        flags.append("NEGATIVE_VALUE")
                    rows.append({"station_id": "MRC_" + series["stationCode"],
                                 "observation_time": when, "time_precision": "source_timestamp",
                                 "available_at": "unknown", "aggregation_type": "source_unspecified",
                                 "parameter": series["parameter"], "value": value, "unit": series["unit"],
                                 "depth_m": "unknown", "data_type": "OBSERVED", "quality_flag": ";".join(flags) or "UNVERIFIED",
                                 "source_id": "mrc_inventory", "source_url": url, "source_unique_id": uid,
                                 "source_point_index": index})
            except Exception as exc:
                manifest["errors"].append({"url": url, "error": f"{type(exc).__name__}: {exc}"})
        columns = ["station_id", "observation_time", "time_precision", "available_at", "aggregation_type",
                   "parameter", "value", "unit", "depth_m", "data_type", "quality_flag", "source_id",
                   "source_url", "source_unique_id", "source_point_index"]
        frame = pd.DataFrame(rows, columns=columns)
        if len(frame):
            dup = frame.duplicated(["source_unique_id", "observation_time"], keep=False)
            frame.loc[dup, "quality_flag"] += ";DUPLICATE_TIMESTAMP"
        normalized = folder / "observations.csv"
        frame.to_csv(normalized, index=False, encoding="utf-8-sig")
        register(folder, manifest, normalized, "normalized", len(frame))
        manifest["normalized_rows"] = len(frame)
        manifest["coverage"] = coverage(frame.assign(series=frame.source_unique_id), "observation_time", "series", "value") if len(frame) else {}
        manifest["source_example_rows"] = frame.head(3).to_dict("records")
        manifest["qa_status"] = "COLLECTED_WITH_SOURCE_QA_UNVERIFIED" if len(frame) else "INVENTORY_ONLY"
        manifest["inventory_findings"] = {code: sorted({r["parameter"] for r in selected if r.get("stationCode") == code})
                                          for code in sorted(TARGET_CODES)}
    except Exception as exc:
        manifest["errors"].append({"url": manifest["source_url"], "error": f"{type(exc).__name__}: {exc}"})
        manifest["qa_status"] = "FAILED"
    finally:
        write_json(folder / "manifest.json", manifest)
    return folder


def parse_psl(raw: str, missing: float, name: str) -> pd.DataFrame:
    rows = []
    for source_line, line in enumerate(raw.splitlines(), 1):
        parts = line.split()
        if len(parts) < 13:
            continue
        try:
            year = int(parts[0])
        except ValueError:
            continue
        if year < 1900 or year > 2100:
            continue
        for month, token in enumerate(parts[1:13], 1):
            try:
                number = float(token)
            except ValueError:
                number = float("nan")
            value = None if not math.isfinite(number) or abs(abs(number) - abs(missing)) < 0.001 else number
            rows.append({"station_id": "NOAA_PSL_GLOBAL", "observation_time": f"{year:04d}-{month:02d}-01",
                         "time_precision": "month_only", "available_at": "unknown", "aggregation_type": "monthly_index",
                         "parameter": name.upper(), "value": value, "unit": "index", "depth_m": "not_applicable",
                         "data_type": "OBSERVED", "quality_flag": "MISSING_SENTINEL" if value is None else "SOURCE_VALUE",
                         "source_id": "noaa_psl_indices", "source_line": source_line})
    return pd.DataFrame(rows)


def collect_noaa() -> Path:
    folder, manifest = new_bundle("noaa_psl_indices", "OBSERVED", "https://psl.noaa.gov/data/correlation/")
    frames = []
    try:
        for name, (url, missing) in NOAA.items():
            original = folder / f"{name}.data"
            try:
                download(url, original)
                register(folder, manifest, original, "original", url=url)
                frames.append(parse_psl(original.read_text(encoding="utf-8", errors="replace"), missing, name))
            except Exception as exc:
                manifest["errors"].append({"url": url, "error": f"{type(exc).__name__}: {exc}"})
        frame = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
        if len(frame):
            dup = frame.duplicated(["parameter", "observation_time"], keep=False)
            frame.loc[dup, "quality_flag"] += ";DUPLICATE_MONTH"
            output = folder / "indices.csv"
            frame.to_csv(output, index=False, encoding="utf-8-sig")
            register(folder, manifest, output, "normalized", len(frame))
            manifest["normalized_rows"] = len(frame)
            manifest["coverage"] = coverage(frame, "observation_time", "parameter", "value")
            manifest["source_example_rows"] = frame.head(3).to_dict("records")
            manifest["qa_status"] = "COLLECTED"
        else:
            manifest["qa_status"] = "FAILED"
        manifest["license"] = "NOAA PSL public data; reuse terms not stated in retrieved matrix"
    finally:
        write_json(folder / "manifest.json", manifest)
    return folder


def collect_fes() -> Path:
    import numpy as np
    import pyfes
    from scripts.experiment_fes_ec import ATLAS, CONFIG, MASK, choose_native_ocean_point
    outlet_path = ROOT / "outputs/grit_delta_network_20261029/audit.json"
    outlets = json.loads(outlet_path.read_text(encoding="utf-8"))["mouth_outlet_candidates"]
    names = ("cua_tieu", "cua_dai", "ham_luong")
    points = {}
    for name in names:
        points[name] = choose_native_ocean_point(mask_path=MASK,
            mouth=(outlets[name]["lon"], outlets[name]["lat"]), exclude=list(points.values()),
            minimum_separation_km=5.0)
    folder = BASE / f"fes2022b_mouths_{DAY}"
    if folder.exists():
        manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
        if manifest.get("source_id") != "fes2022b_mouths":
            raise ValueError("Refusing to overwrite unknown FES bundle")
        manifest["files"] = []
        manifest["errors"] = []
    else:
        folder, manifest = new_bundle("fes2022b_mouths", "SIMULATED", "https://www.aviso.altimetry.fr/en/data/products/auxiliary-products/tide-models/fes2022.html")
    manifest.update({"atlas_vintage": "FES2022b ocean_tide_extrapolated", "atlas_status_sha256": sha(ROOT / "data/raw/tide/fes2022b/collection_status.json"),
                     "grid_selection": points, "grid_anchor_source_sha256": sha(outlet_path),
                     "grid_selection_policy": "distinct four-native-node FES ocean cells separated by at least 5 km",
                     "unit": "cm", "timezone": "Asia/Ho_Chi_Minh",
                     "datum_policy": "astronomical offshore level; compare anomalies/ranges only",
                     "license": "FES atlas license; check local collection terms before redistribution"})
    os.environ["FES_DATA"] = str(ATLAS.resolve())
    xs = np.array([points[name]["lon"] for name in names])
    ys = np.array([points[name]["lat"] for name in names])
    config = pyfes.config.load(CONFIG, bbox=(float(xs.min() - .2), float(ys.min() - .2),
                                           float(xs.max() + .2), float(ys.max() + .2)))
    output = folder / "hourly_tide.csv"
    total = 0
    try:
        with output.open("w", newline="", encoding="utf-8-sig") as stream:
            writer = csv.writer(stream)
            writer.writerow(["station_id", "observation_time", "time_precision", "available_at", "aggregation_type",
                             "parameter", "value", "unit", "depth_m", "data_type", "quality_flag", "source_id",
                             "grid_lon", "grid_lat", "distance_to_grit_outlet_km"])
            for year in range(2015, 2028):
                hours = pd.date_range(f"{year}-01-01", f"{year+1}-01-01", freq="h", inclusive="left", tz="Asia/Ho_Chi_Minh")
                utc = hours.tz_convert("UTC").tz_localize(None).to_numpy(dtype="datetime64[s]")
                n = len(utc)
                tide, long_period, flags = pyfes.evaluate_tide(config.models["tide"], np.tile(utc, len(names)),
                    np.repeat(xs, n), np.repeat(ys, n), settings=config.settings)
                if not np.isfinite(tide).all() or not np.isfinite(long_period).all() or not np.all(flags == 4):
                    raise ValueError(f"Non-native/missing FES result in {year}")
                levels = tide + long_period
                for i, name in enumerate(names):
                    point = points[name]
                    for j, when in enumerate(hours):
                        writer.writerow([f"FES_{name.upper()}", when.isoformat(), "hour", "unknown",
                                         "instantaneous", "astronomical_tide", float(levels[i*n+j]), "cm", "not_applicable",
                                         "SIMULATED", "OFFSHORE_PROXY_UNVALIDATED", "fes2022b_mouths", point["lon"], point["lat"],
                                         point["distance_to_mouth_km"]])
                total += n * len(names)
                print("FES", year, flush=True)
        register(folder, manifest, output, "normalized", total)
        manifest["rows"] = total
        manifest["coverage"] = {f"FES_{name.upper()}": {"rows": total // len(names),
            "days": 4748, "months": 156, "first": "2015-01-01T00:00:00+07:00",
            "last": "2027-12-31T23:00:00+07:00", "largest_gap_hours": 1,
            "duplicate_timestamps": 0} for name in names}
        manifest["qa_status"] = "COLLECTED_OFFSHORE_PROXY_UNVALIDATED"
        manifest["source_example_rows"] = pd.read_csv(output, nrows=3).to_dict("records")
    except Exception as exc:
        manifest["errors"].append({"error": f"{type(exc).__name__}: {exc}"})
        manifest["qa_status"] = "FAILED"
    finally:
        if output.exists() and not any(f["file"] == output.name for f in manifest["files"]):
            register(folder, manifest, output, "partial_output", total)
        write_json(folder / "manifest.json", manifest)
    return folder


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", choices=["mrc", "noaa", "fes"])
    args = parser.parse_args()
    result = {"mrc": collect_mrc, "noaa": collect_noaa, "fes": collect_fes}[args.source]()
    print(result)


if __name__ == "__main__":
    main()
