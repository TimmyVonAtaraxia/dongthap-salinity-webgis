"""Collect 2021–2022 period maxima from Open Development Mekong."""
from __future__ import annotations

import csv
from datetime import date, datetime, timezone
import hashlib
import json
from pathlib import Path
from urllib.request import Request, urlopen

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data/external/odm_salinity_20261129"
SEARCH = "https://data.opendevelopmentmekong.net/api/3/action/package_search?q=saline%20intrusion"
PACKAGE = "saline-intrusion-in-the-southern-region-vietnam"


def fetch(url: str, path: Path) -> None:
    with urlopen(Request(url, headers={"User-Agent": "TLCN-academic-data-collection/1.0"}), timeout=30) as response:
        blob = response.read(1_000_001)
    if len(blob) > 1_000_000:
        raise ValueError("Unexpectedly large ODM response")
    path.write_bytes(blob)


def file_record(path: Path, url: str, rows: int | None = None) -> dict:
    record = {"file": path.name, "url": url, "bytes": path.stat().st_size,
              "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
    if rows is not None:
        record["rows"] = rows
    return record


def main() -> None:
    if OUT.exists():
        previous = OUT / "manifest.json"
        if not previous.exists() or json.loads(previous.read_text(encoding="utf-8")).get("qa_status") != "FAILED":
            raise FileExistsError(OUT)
    else:
        OUT.mkdir(parents=True)
    manifest = {"source_id": "odm_salinity", "source_url": SEARCH,
        "retrieved_at_utc": datetime.now(timezone.utc).isoformat(), "retrieved_by": "automated collection script",
        "data_type": "REPORTED_BULLETIN", "files": [], "errors": [], "qa_status": "PENDING",
        "available_at": "unknown", "time_zone": "date_only",
        "use_role": "reported period maxima; not instantaneous station measurements"}
    try:
        metadata_path = OUT / "package_search.json"
        fetch(SEARCH, metadata_path)
        manifest["files"].append(file_record(metadata_path, SEARCH))
        matches = [x for x in json.loads(metadata_path.read_text(encoding="utf-8"))["result"]["results"]
                   if x["name"] == PACKAGE]
        if len(matches) != 1:
            raise ValueError("ODM package not uniquely found")
        package = matches[0]
        manifest["license"] = package.get("license_title", "unknown")
        manifest["unit_evidence"] = package["MD_ScopeDescription_attributes"]["en"]
        if "(g/l)" not in manifest["unit_evidence"]:
            raise ValueError("Unit not confirmed by ODM metadata")
        resource = next(r for r in package["resources"] if r.get("url", "").endswith("_en.csv"))
        url = resource["url"]
        raw_path = OUT / "salinization_2021_2022_en.csv"
        fetch(url, raw_path)
        manifest["files"].append(file_record(raw_path, url))
        raw = pd.read_csv(raw_path, dtype=str).fillna("")
        fields = list(raw.columns)
        period_fields = fields[4:-1]
        if fields[:4] != ["Station", "River", "Province", "The distance between river and station (km)"]:
            raise ValueError("Unexpected ODM schema")
        rows = []
        for source_row, record in raw.iterrows():
            year_token = record["Year"].strip()
            year = int(year_token) if year_token else (2021 if source_row < 30 else 2022)
            year_flag = "YEAR_INFERRED_FROM_30_ROW_BLOCK" if not year_token else ""
            for period in period_fields:
                first, last = [x.strip() for x in period.split("-")]
                start_day, start_month = [int(x) for x in first.split("/")]
                end_day, end_month = [int(x) for x in last.split("/")]
                start = date(year, start_month, start_day).isoformat()
                end = date(year, end_month, end_day).isoformat()
                token = record[period].strip()
                try:
                    value = float(token)
                    flag = "SOURCE_REPORTED_MAX"
                except ValueError:
                    value = None
                    flag = "MISSING_SOURCE_CELL"
                if year_flag:
                    flag += ";" + year_flag
                rows.append({"station_id": "ODM_" + record["Station"].strip().upper().replace(" ", "_"),
                    "station_name": record["Station"].strip(), "river": record["River"].strip(),
                    "province": record["Province"].strip(), "river_distance_to_mouth_km": record[fields[3]].strip(),
                    "observation_time": end, "period_start": start, "period_end": end,
                    "time_precision": "period_dates_only", "available_at": "unknown",
                    "aggregation_type": "period_max", "parameter": "salinity", "value": value, "unit": "g/L",
                    "depth_m": "unknown", "data_type": "REPORTED_BULLETIN", "quality_flag": flag,
                    "source_id": "odm_salinity", "source_url": url,
                    "source_data_row": source_row + 2, "source_period_column": period})
        frame = pd.DataFrame(rows)
        dup = frame.duplicated(["station_id", "period_start", "period_end"], keep=False)
        frame.loc[dup, "quality_flag"] += ";DUPLICATE_PERIOD"
        normalized = OUT / "period_maxima.csv"
        frame.to_csv(normalized, index=False, encoding="utf-8-sig")
        manifest["files"].append(file_record(normalized, url, len(frame)))
        manifest["source_rows"] = len(raw)
        manifest["normalized_rows"] = len(frame)
        manifest["nonmissing_values"] = int(frame.value.notna().sum())
        manifest["duplicate_period_rows"] = int(dup.sum())
        manifest["year_inferred_source_rows"] = [int(i + 2) for i, r in raw.iterrows() if not r["Year"].strip()]
        manifest["year_inference_rule"] = "CSV has 30 ordered stations per year; blank Year cells in the first block are marked inferred 2021."
        manifest["source_example_rows"] = frame[frame.value.notna()].head(3).to_dict("records")
        manifest["coverage"] = {name: {"periods": len(part), "nonmissing": int(part.value.notna().sum()),
            "first": part.period_start.min(), "last": part.period_end.max()}
            for name, part in frame.groupby("station_id")}
        manifest["qa_status"] = "NORMALIZED_REPORTED_PERIOD_MAX"
    except Exception as exc:
        manifest["errors"].append(f"{type(exc).__name__}: {exc}")
        manifest["qa_status"] = "FAILED"
    finally:
        (OUT / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(OUT)


if __name__ == "__main__":
    main()
