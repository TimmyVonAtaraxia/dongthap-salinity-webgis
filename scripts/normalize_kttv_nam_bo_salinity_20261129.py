"""Read the observed and predicted columns of archived Nam Bộ salinity bulletins."""

import csv
from datetime import date, datetime, time, timedelta, timezone
from hashlib import file_digest
import json
from pathlib import Path
import re
import unicodedata

ROOT = Path(__file__).resolve().parents[1]
FOLDER = ROOT / "data/raw/observations/nchmf_salinity_20261129"
SEARCH = "https://kttv-nb.org.vn/index.php/component/search/"
LOCAL = timezone(timedelta(hours=7))
STATIONS = ("Tuyên Nhơn", "Bến Trại", "Vàm Kênh", "Trà Kha", "Đại Ngãi", "Sông Đốc", "Gò Quao", "Rạch Giá")
NUMBER = r"\d+(?:[.,]\d+)?"
VALUE = rf"(?:{NUMBER}|\*|--|-)"
DAY = r"\d{2}/\d{2}"
END_OF_ROW = re.compile(rf"\s+(\d{{1,3}})\s+({VALUE})\s+({VALUE})\s+({DAY})\s*$")
DISPLACED_ROW = re.compile(rf"\s+(\d{{1,3}})\s+({VALUE})\s+({DAY})({NUMBER})?\s*$")
FIELDS = ("station_id", "station_name", "observation_time", "time_precision", "source_time_text", "available_at",
          "available_at_status", "aggregation_type", "parameter", "value", "unit", "depth_m", "data_type",
          "quality_flag", "source_id", "source_url", "bulletin_date", "source_row", "source_column", "raw_cell",
          "period_start", "period_end", "distance_to_mouth_km")


def station_code(name):
    return unicodedata.normalize("NFD", name.upper().replace("Đ", "D")).encode("ascii", "ignore").decode().replace(" ", "_")


def resolve_day(token, issued, future=False):
    day, month = map(int, token.split("/"))
    year = issued.year + (1 if future and month < issued.month else -1 if not future and month > issued.month else 0)
    return date(year, month, day)


def extract(text, issued, source_url):
    section = re.search(r"Smax thực đo từ(?P<table>.*?)(?:\n\s*3\.|\Z)", text, re.S | re.I)
    if not section:
        return [], [], ["No table headed Smax thực đo từ"]
    table = section["table"]
    window = re.search(rf"({DAY})\s*[–-]\s*({DAY})", table)
    if not window:
        return [], [], ["No observed period in table header"]
    start, end = (resolve_day(token, issued) for token in window.groups())
    if not start <= end <= issued:
        return [], [], ["Observed period extends beyond issue date"]
    observation, forecasts, issues = [], [], []
    first_table_line = text[:section.start()].count("\n") + 1
    for line_number, line in enumerate(table.splitlines(), first_table_line):
        station = next((name for name in STATIONS if name in line), None)
        if station is None:
            continue
        match = END_OF_ROW.search(line)
        if match:
            distance, measured, predicted, target = match.groups()
        else:
            match = DISPLACED_ROW.search(line)
            leading = line.split(station, 1)[0].strip()
            if not match or (not leading and not match[4]):
                issues.append(f"Line {line_number}: unrecognized {station} row")
                continue
            distance, predicted, target, trailing = match.groups()
            measured = trailing or leading
        target = resolve_day(target, issued, future=True)
        if target < issued or (target - issued).days > 45:
            issues.append(f"Line {line_number}: implausible target date for {station}")
            continue
        common = dict(station_id=station_code(station), station_name=station, time_precision="period_dates_only",
                      available_at=datetime.combine(issued, time(15, 30), LOCAL).isoformat(), available_at_status="known",
                      aggregation_type="period_max", parameter="salinity", unit="‰", depth_m="unknown",
                      source_id=FOLDER.name, source_url=source_url, bulletin_date=issued.isoformat(),
                      source_row=line_number, distance_to_mouth_km=int(distance))
        if re.fullmatch(NUMBER, measured):
            observation.append(dict(common, observation_time=end.isoformat(), value=measured.replace(",", "."),
                                    data_type="REPORTED_BULLETIN", quality_flag="SOURCE_REPORTED_PERIOD_MAX",
                                    source_column="Smax thực đo", raw_cell=measured, period_start=start.isoformat(),
                                    period_end=end.isoformat()))
        if re.fullmatch(NUMBER, predicted):
            forecasts.append(dict(common, observation_time=target.isoformat(), time_precision="date_only",
                                  value=predicted.replace(",", "."), data_type="FORECAST", quality_flag="SOURCE_FORECAST_PEAK",
                                  source_column="Smax dự báo", raw_cell=predicted))
    return observation, forecasts, issues


def evidence(path, url=None):
    with path.open("rb") as stream:
        return dict(file=path.relative_to(FOLDER).as_posix(), sha256=file_digest(stream, "sha256").hexdigest(),
                    bytes=path.stat().st_size, url=url)


def main():
    from pypdf import PdfReader

    FOLDER.mkdir(exist_ok=True)
    raw = FOLDER / "raw"
    raw.mkdir(exist_ok=True)
    index = FOLDER / "source_index.json"
    records = json.loads(index.read_text(encoding="utf-8"))
    collected, files, needs_ocr, notes = {"observed": [], "forecast": []}, [evidence(index, SEARCH)], [], []
    for item in records:
        if not item.get("id"):
            notes.append(dict(url=item["url"], note="Article not downloaded"))
            continue
        name = item["id"]
        link = item["references"][0]
        for suffix, url in ((".html", item["url"]), (".pdf", link)):
            path = raw / (name + suffix)
            files.append(evidence(path, url))
        stamp = re.search(r"_(20\d{6})_1530\.pdf$", link)[1]
        issued = datetime.strptime(stamp, "%Y%m%d").date()
        pages = [unicodedata.normalize("NFC", page.extract_text(extraction_mode="layout") or "") for page in PdfReader(path).pages]
        bare = [i for i, page in enumerate(pages, 1) if not page.strip()]
        if bare:
            needs_ocr.append(dict(file=path.relative_to(FOLDER).as_posix(), pages=bare))
        if not any(page.strip() for page in pages):
            continue
        observations, forecasts, issues = extract("\n".join(pages), issued, link)
        collected["observed"].extend(observations)
        collected["forecast"].extend(forecasts)
        for issue in issues:
            notes.append(dict(url=link, note=issue))
    for role, rows in collected.items():
        path = FOLDER / f"{role}_salinity.csv"
        with path.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=FIELDS, lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
        files.append(evidence(path))
    observed = collected["observed"]
    manifest = dict(source_id=FOLDER.name, source_url=SEARCH, retrieved_by="automated normalization script",
                    retrieved_at_utc=datetime.now(timezone.utc).isoformat(), license="Public bulletin; redistribution terms unknown",
                    time_zone="Asia/Ho_Chi_Minh", data_type="REPORTED_BULLETIN;FORECAST", qa_status="PARTIAL_COVERAGE",
                    coverage={"observed": {"first": min(r["period_start"] for r in observed),
                                           "last": max(r["period_end"] for r in observed)}},
                    normalized_rows=len(observed), forecast_rows=len(collected["forecast"]),
                    needs_ocr=needs_ocr, notes=notes, errors=[], files=files)
    (FOLDER / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(len(observed), len(collected["forecast"]), len(needs_ocr), len(notes))


if __name__ == "__main__":
    main()
