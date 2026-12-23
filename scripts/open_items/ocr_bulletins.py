"""Compare independent page transcriptions and export only agreed numeric cells."""
from __future__ import annotations

import csv
import json
import re
from pathlib import Path

from scripts.open_items.collect_bulletins_2016_2020 import normalize_station_id

ROOT = Path(__file__).resolve().parents[2]
MAIN = Path(__file__).resolve().parents[2] / "data" / "raw" / "observations" / "nchmf_salinity_20261129"
OUT = ROOT / "data/raw/observations/nchmf_ocr_20261129"
TRANSCRIPTION_COLUMNS = ("file", "page", "row", "column", "raw_cell", "station_name", "period_or_date", "kind", "peak_date", "distance_to_mouth_km")
KEY_COLUMNS = ("file", "page", "row", "column")
BULLETIN_DATES = {"22905.pdf": "2025-03-10", "22844.pdf": "2025-02-28", "19054.pdf": "2024-03-10"}


def read_pass(path: Path) -> list[dict]:
    with path.open(encoding="utf-8-sig", newline="") as source:
        return list(csv.DictReader(source))


def compare_passes(first: list[dict], second: list[dict]) -> tuple[list[dict], list[dict]]:
    left = {tuple(str(row.get(k, "")) for k in KEY_COLUMNS): row for row in first}
    right = {tuple(str(row.get(k, "")) for k in KEY_COLUMNS): row for row in second}
    agreed, differences = [], []
    for key in sorted(set(left) | set(right)):
        a, b = left.get(key), right.get(key)
        if a is not None and b is not None and all(str(a.get(k, "")) == str(b.get(k, "")) for k in TRANSCRIPTION_COLUMNS):
            agreed.append(a)
        else:
            differences.append({**dict(zip(KEY_COLUMNS, key)), "pass1": json.dumps(a, ensure_ascii=False),
                                "pass2": json.dumps(b, ensure_ascii=False), "resolution": "unresolved"})
    return agreed, differences


def _source_url(file: str) -> str:
    manifest = json.loads((MAIN / "manifest.json").read_text(encoding="utf-8"))
    for entry in manifest["files"]:
        if entry["file"] == f"raw/{file}":
            return entry["url"]
    return ""


def _normalize(row: dict, headers: list[str]) -> dict | None:
    raw = row["raw_cell"].strip()
    if not re.fullmatch(r"\d+(?:[,.]\d+)?", raw):
        return None
    bdate = BULLETIN_DATES.get(row["file"], "")
    period = row["period_or_date"].strip()
    if "/" in period:
        start, end = period.split("/", 1)
    else:
        start = end = period
    result = {key: "" for key in headers}
    result.update({
        "station_id": normalize_station_id(row["station_name"]),
        "station_name": row["station_name"],
        "observation_time": row.get("peak_date", "") if row["kind"] == "forecast" and row.get("peak_date") else end,
        "time_precision": "date_only" if row["kind"] == "forecast" and row.get("peak_date") else "period_dates_only" if start != end else "date_only",
        "source_time_text": row.get("peak_date", "") if row["kind"] == "forecast" else "",
        "available_at": bdate + "T15:30:00+07:00" if bdate else "",
        "available_at_status": "bulletin_issue_datetime" if bdate else "unknown",
        "aggregation_type": "period_max" if row["kind"] == "observed" else "forecast_period_max",
        "parameter": "salinity", "value": raw.replace(",", "."), "unit": "‰",
        "depth_m": "unknown", "data_type": "REPORTED_BULLETIN" if row["kind"] == "observed" else "FORECAST",
        "quality_flag": "MANUAL_TRANSCRIPTION_2PASS", "source_id": "nchmf_ocr_20261129",
        "source_url": _source_url(row["file"]), "bulletin_date": bdate,
        "source_row": f"p{row['page']}:r{row['row']}", "source_column": row["column"],
        "raw_cell": raw, "period_start": start, "period_end": end,
        "distance_to_mouth_km": row.get("distance_to_mouth_km", ""),
    })
    return result


def export_agreed_cells(first: list[dict], second: list[dict], out_dir: Path = OUT) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    agreed, differences = compare_passes(first, second)
    with (MAIN / "observed_salinity.csv").open(encoding="utf-8-sig", newline="") as source:
        headers = next(csv.reader(source))
    buckets = {"observed": [], "forecast": []}
    for row in agreed:
        normalized = _normalize(row, headers)
        if normalized is None or row["kind"] not in buckets:
            differences.append({**{k: row.get(k, "") for k in KEY_COLUMNS},
                                "pass1": json.dumps(row, ensure_ascii=False),
                                "pass2": json.dumps(row, ensure_ascii=False),
                                "resolution": "non_numeric_or_unknown_kind"})
            continue
        buckets[row["kind"]].append(normalized)
    for kind, rows in buckets.items():
        with (out_dir / f"{kind}_salinity.csv").open("w", encoding="utf-8-sig", newline="") as target:
            writer = csv.DictWriter(target, fieldnames=headers)
            writer.writeheader()
            writer.writerows(rows)
    with (out_dir / "disagreements.csv").open("w", encoding="utf-8-sig", newline="") as target:
        writer = csv.DictWriter(target, fieldnames=(*KEY_COLUMNS, "pass1", "pass2", "resolution"))
        writer.writeheader()
        writer.writerows(differences)
    return {"agreed": len(agreed), "observed": len(buckets["observed"]),
            "forecast": len(buckets["forecast"]), "disagreements": len(differences)}
