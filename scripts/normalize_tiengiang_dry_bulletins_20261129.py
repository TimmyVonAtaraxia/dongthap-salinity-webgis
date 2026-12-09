"""Extract reported salinity values from preserved Tiền Giang HTML tables.

The page's own date and time text is preserved. Tide-window dates are not
silently promoted to exact timestamps, especially for after-midnight peaks.
"""
from __future__ import annotations

import csv
from datetime import date
import hashlib
import json
from pathlib import Path
import re
import unicodedata

from bs4 import BeautifulSoup
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
FOLDERS = [ROOT / "data/external/tiengiang_dry_bulletins_20261129",
           ROOT / "data/raw/observations/tiengiang_dry_notices_20261129"]
VALUE_RE = re.compile(r"^\s*(\d+(?:[,.]\d+)?)\s*(?:\(([^)]*)\))?")
HEADER_RE = re.compile(r"(Sáng|Chiều)\s+(\d{1,2})/(\d{1,2})", re.IGNORECASE)
# Body statement of the measuring window, e.g. "Từ 12 giờ ngày 04/03/2025 đến 12 giờ ngày 05/03/2025".
_CLOCK = r"(\d{1,2})\s*(?:giờ|h)\s*(?:(\d{1,2})\s*(?:phút)?\s*)?"
_DAY = r"ngày\s*(\d{1,2})/(\d{1,2})/(\d{4})"
WINDOW_RE = re.compile(r"từ\s*" + _CLOCK + _DAY + r"\s*đến\s*" + _CLOCK + _DAY, re.IGNORECASE)
# Older notices only state the end, e.g. "Tình hình mặn ... đến sáng ngày 01/3/2024".
END_ONLY_RE = re.compile(r"tình hình mặn[^.]{0,80}?đến\s+sáng\s+" + _DAY, re.IGNORECASE)


def stated_window(text: str) -> dict:
    """Return the measuring window written in the bulletin body (not the title).

    kind: WINDOW_STATED (start and end), END_ONLY ("đến sáng ngày ..."), or NOT_STATED.
    end_date is the reporting day the values belong to.
    """
    text = re.sub(r"\s+", " ", text)
    match = WINDOW_RE.search(text)
    if match:
        h1, m1, d1, mo1, y1, h2, m2, d2, mo2, y2 = match.groups()
        start = date(int(y1), int(mo1), int(d1))
        end = date(int(y2), int(mo2), int(d2))
        return {"kind": "WINDOW_STATED", "start_date": start.isoformat(), "end_date": end.isoformat(),
                "start_clock": f"{int(h1):02}:{int(m1 or 0):02}", "end_clock": f"{int(h2):02}:{int(m2 or 0):02}",
                "text": match.group(0)}
    match = END_ONLY_RE.search(text)
    if match:
        d, mo, y = match.groups()
        end = date(int(y), int(mo), int(d))
        return {"kind": "END_ONLY", "start_date": "", "end_date": end.isoformat(), "start_clock": "",
                "end_clock": "sáng", "text": match.group(0)}
    return {"kind": "NOT_STATED", "start_date": "", "end_date": "", "start_clock": "", "end_clock": "", "text": ""}


def reporting_date(title_date: str, window: dict) -> tuple[str, str]:
    """Prefer the body's window end date over the title date; return (date, correction_flag)."""
    body = window.get("end_date") or ""
    if body and body != title_date:
        return body, "DATE_FROM_BODY_NOT_TITLE"
    return title_date, ""


def slug(name: str) -> str:
    basic = unicodedata.normalize("NFKD", name.replace("Đ", "D").replace("đ", "d"))
    basic = "".join(c for c in basic if not unicodedata.combining(c))
    basic = re.sub(r"[^A-Z0-9]+", "_", basic.upper()).strip("_")
    for phrase, canonical in (("VAM_KENH", "VAM_KENH"), ("RACH_MUONG", "RACH_MUONG"),
                              ("VAM_GIONG", "VAM_GIONG"), ("HOA_DINH", "HOA_DINH"),
                              ("XUAN_HOA", "XUAN_HOA"), ("TAN_MY_CHANH", "TAN_MY_CHANH"),
                              ("LONG_HAI", "LONG_HAI")):
        if phrase in basic:
            return "TG_" + canonical
    return "TG_" + basic


def number(cell: str) -> tuple[float | None, str]:
    match = VALUE_RE.match(cell)
    if not match:
        return None, ""
    return float(match.group(1).replace(",", ".")), match.group(2) or ""


def peak_date(report: date, day: int, month: int) -> str:
    year = report.year - 1 if report.month == 1 and month == 12 else report.year
    return date(year, month, day).isoformat()


def record(station: str, observed: str, aggregation: str, value: float, raw_cell: str,
           time_text: str, report: dict, source_row: int, source_column: int,
           quality: str) -> dict:
    return {"station_id": slug(station), "station_name": station, "observation_time": observed,
        "time_precision": "date_only; clock text separate", "source_time_text": time_text,
        "available_at": report["createdDate"], "available_at_status": "site_createdDate_timezone_unknown",
        "aggregation_type": aggregation, "parameter": "salinity", "value": value, "unit": "g/L",
        "depth_m": "unknown", "data_type": "REPORTED_BULLETIN", "quality_flag": quality,
        "source_id": "tiengiang_dry_bulletins", "source_url": report["url"],
        "bulletin_date": report["report_date"], "source_row": source_row,
        "source_column": source_column, "raw_cell": raw_cell}


def extract_newer(table, report: dict) -> list[dict]:
    rows = table.find_all("tr")
    report_date = date.fromisoformat(report["report_date"])
    section = False
    headers = []
    extracted = []
    for index, row in enumerate(rows, 1):
        cells = [c.get_text(" ", strip=True) for c in row.find_all(["td", "th"], recursive=False)]
        joined = " ".join(cells).upper()
        if "ĐỘ MẶN TRÊN SÔNG" in joined:
            section = True
            continue
        if section and ("III." in joined or "MỰC NƯỚC ĐỒNG" in joined):
            break
        if not section:
            continue
        found = HEADER_RE.findall(" ".join(cells))
        if len(found) >= 2:
            headers = []
            for phase, day, month in found:
                try:
                    headers.append((phase.lower(), peak_date(report_date, int(day), int(month))))
                except ValueError:
                    headers.append((phase.lower(), None))
            continue
        if len(cells) < 5 or not cells[0] or "điểm đo" in cells[0].lower():
            continue
        station = cells[0].strip(" -")
        for column in range(1, min(5, len(cells))):
            value, clock = number(cells[column])
            if value is None:
                continue
            observed = headers[column - 1][1] if len(headers) >= column else None
            phase = headers[column - 1][0] if len(headers) >= column else "unknown"
            flag = "SOURCE_REPORTED_PEAK" if observed else "TIDE_DATE_UNCERTAIN"
            extracted.append(record(station, observed, "tidal_peak_" + phase, value, cells[column],
                                    clock, report, index, column + 1, flag))
        if len(cells) >= 8:
            value, clock = number(cells[7])
            if value is not None:
                extracted.append(record(station, report["report_date"], "spot_07h", value,
                                        cells[7], clock or "07h00 (header)", report, index, 8,
                                        "SOURCE_REPORTED_SPOT"))
    return extracted


def extract_older(table, report: dict, window: dict | None = None) -> list[dict]:
    window = window or stated_window("")
    observed, correction = reporting_date(report["report_date"], window)
    extracted = []
    for index, row in enumerate(table.find_all("tr"), 1):
        cells = [c.get_text(" ", strip=True) for c in row.find_all(["td", "th"], recursive=False)]
        if len(cells) < 3 or not cells[0].strip().isdigit():
            continue
        value, clock = number(cells[2])
        if value is None:
            continue
        station = cells[1].strip()
        flag = "SOURCE_REPORTED_MAX" + (";" + correction if correction else "")
        row = record(station, observed, "reported_max_to_morning", value,
                     cells[2], clock, report, index, 3, flag)
        row.update(window_kind=window["kind"], window_start=" ".join(x for x in (window["start_clock"], window["start_date"]) if x),
                   window_end=" ".join(x for x in (window["end_clock"], window["end_date"]) if x),
                   title_report_date=report["report_date"])
        extracted.append(row)
    return extracted


def normalize(folder: Path) -> None:
    manifest_path = folder / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    with (folder / "article_inventory.csv").open("r", newline="", encoding="utf-8-sig") as stream:
        reports = list(csv.DictReader(stream))
    output = folder / "observed_salinity.csv"
    rows = []
    no_table = []
    no_values = []
    for report in reports:
        html_path = folder / "raw_html" / (report["id"] + ".html")
        if not html_path.exists():
            no_table.append(report["id"] + ":missing_html")
            continue
        soup = BeautifulSoup(html_path.read_bytes(), "html.parser")
        tables = soup.find_all("table")
        if not tables:
            no_table.append(report["id"])
            continue
        is_older = "notice" in folder.name
        if is_older:
            records = extract_older(tables[0], report, stated_window(soup.get_text(" ", strip=True)))
        else:
            records = extract_newer(tables[0], report)
        if not records:
            no_values.append(report["id"])
        rows.extend(records)
    frame = pd.DataFrame(rows)
    if not len(frame):
        raise ValueError(f"No values extracted from {folder}")
    duplicates = frame.duplicated(["source_url", "source_row", "source_column"], keep=False)
    frame.loc[duplicates, "quality_flag"] += ";DUPLICATE_SOURCE_CELL"
    frame.to_csv(output, index=False, encoding="utf-8-sig")
    manifest["files"] = [item for item in manifest["files"] if item["file"] != output.name]
    manifest["files"].append({"file": output.name, "kind": "normalized", "rows": len(frame),
        "bytes": output.stat().st_size, "sha256": hashlib.sha256(output.read_bytes()).hexdigest()})
    manifest["normalized_rows"] = len(frame)
    manifest["reports_without_table"] = no_table
    manifest["reports_with_table_but_no_extracted_values"] = no_values
    manifest["duplicate_source_cells"] = int(duplicates.sum())
    manifest["source_example_rows"] = frame.head(3).to_dict("records")
    dates = pd.to_datetime(frame.observation_time, errors="coerce")
    frame = frame.assign(_date=dates)
    manifest["coverage"] = {station: {"rows": len(part), "days": int(part._date.dt.date.nunique()),
        "months": int(part._date.dt.to_period("M").nunique()),
        "first": part.observation_time.min(), "last": part.observation_time.max(),
        "largest_gap_days": int(part._date.drop_duplicates().sort_values().diff().dt.days.max())
            if part._date.nunique() > 1 else None}
        for station, part in frame.groupby("station_id")}
    manifest["qa_status"] = "NORMALIZED_REPORTED_VALUES_WITH_GAPS" if no_table or no_values else "NORMALIZED_REPORTED_VALUES"
    manifest["forecast_rows"] = 0
    manifest["time_policy"] = "Tide-window dates come from table headers; after-midnight clock text retained separately. Site createdDate has no timezone declaration."
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(folder, len(frame), "values", len(no_table), "no table", len(no_values), "no values")


if __name__ == "__main__":
    for folder in FOLDERS:
        normalize(folder)
