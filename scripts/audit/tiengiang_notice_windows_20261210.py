"""Measuring window per Tiền Giang dry-season notice, title-year corrections, and ec_unified cross-check.

Read-only on the preserved HTML, the normalized CSV and ec_unified. Writes:
  data/derived/tiengiang_notice_windows_20261210/notice_windows.csv   (one row per notice; used by the WebGIS tooltip)
  data/derived/tiengiang_notice_windows_20261210/year_corrections.csv (rows whose title date differs from the body date)
  data/derived/tiengiang_notice_windows_20261210/manifest.json        (counts, hashes, reconciliation with ec_unified)
The raw folder and ec_unified are not modified.
"""
from __future__ import annotations

import csv
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sys

from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from scripts.normalize_tiengiang_dry_bulletins_20261129 import reporting_date, stated_window  # noqa: E402

RAW = ROOT / "data/raw/observations/tiengiang_dry_notices_20261129"
UNIFIED = ROOT / "data/derived/ec_unified_20261129/ec_unified.csv"
TIME_AUDIT = ROOT / "outputs/data_quality/enrichment_time_audit_20261129/time_audit.csv"
SOURCE_ID = "tiengiang_dry_notices_20261129"
OUT = ROOT / "data/derived/tiengiang_notice_windows_20261210"
ID_RE = re.compile(r"id=(\d+)")


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path: Path) -> list[dict]:
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def write(path: Path, rows: list[dict], fields: list[str]) -> None:
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    inventory = {r["id"]: r for r in read(RAW / "article_inventory.csv")}
    observed = read(RAW / "observed_salinity.csv")
    rows_per_article: dict[str, int] = {}
    for row in observed:
        art = ID_RE.search(row["source_url"]).group(1)
        rows_per_article[art] = rows_per_article.get(art, 0) + 1

    windows = []
    by_article = {}
    for art in sorted(rows_per_article):
        report = inventory[art]
        soup = BeautifulSoup((RAW / "raw_html" / f"{art}.html").read_bytes(), "html.parser")
        win = stated_window(soup.get_text(" ", strip=True))
        day, flag = reporting_date(report["report_date"], win)
        item = {"article_id": art, "title": report["name"], "title_report_date": report["report_date"],
                "reporting_date": day, "correction": flag, "window_kind": win["kind"],
                "window_start_date": win["start_date"], "window_start_clock": win["start_clock"],
                "window_end_date": win["end_date"], "window_end_clock": win["end_clock"],
                "window_text": win["text"], "site_created": report["createdDate"], "url": report["url"],
                "rows": rows_per_article[art]}
        windows.append(item)
        by_article[art] = item

    unified = {int(r["source_row"]): r for r in read(UNIFIED) if r["source_id"] == SOURCE_ID}
    audit = {int(r["source_row"]): r for r in read(TIME_AUDIT) if r["input_dataset"] == SOURCE_ID}
    corrections, mismatches = [], []
    for line, row in enumerate(observed, 2):
        art = ID_RE.search(row["source_url"]).group(1)
        expected = by_article[art]["reporting_date"]
        got = unified.get(line, {}).get("observation_date")
        if by_article[art]["correction"]:
            corrections.append({"source_row": line, "article_id": art, "station_id": row["station_id"],
                                "value_g_l": row["value"], "title_date": row["observation_time"],
                                "corrected_date": expected, "ec_unified_date": got or "",
                                "time_audit_flag": audit.get(line, {}).get("audit_flag", ""),
                                "evidence": by_article[art]["window_text"]})
        if got is not None and got != expected:
            mismatches.append({"source_row": line, "expected": expected, "ec_unified": got})

    window_fields = list(windows[0])
    write(OUT / "notice_windows.csv", windows, window_fields)
    corr_fields = ["source_row", "article_id", "station_id", "value_g_l", "title_date", "corrected_date",
                   "ec_unified_date", "time_audit_flag", "evidence"]
    write(OUT / "year_corrections.csv", corrections, corr_fields)

    kinds: dict[str, dict[str, int]] = {}
    for w in windows:
        k = kinds.setdefault(w["window_kind"], {"notices": 0, "rows": 0})
        k["notices"] += 1
        k["rows"] += w["rows"]
    manifest = {
        "created_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "script": "scripts/audit/tiengiang_notice_windows_20261210.py",
        "inputs": {str(p.relative_to(ROOT)).replace("\\", "/"): sha(p)
                   for p in (RAW / "article_inventory.csv", RAW / "observed_salinity.csv", UNIFIED, TIME_AUDIT)},
        "notices_with_rows": len(windows),
        "window_kinds": kinds,
        "title_date_corrections": {"notices": sorted({c["article_id"] for c in corrections}), "rows": len(corrections)},
        "ec_unified_reconciliation": {"source_rows": len(observed), "matched_in_ec_unified": len(unified),
                                      "date_mismatches": len(mismatches), "mismatch_examples": mismatches[:10]},
        "rule": "Reporting date = end date of the window stated in the notice body when present; title date otherwise.",
        "use_role": "Tooltip provenance in the WebGIS (internal). Does not change ec_unified or model inputs.",
        "files": {name: sha(OUT / name) for name in ("notice_windows.csv", "year_corrections.csv")},
    }
    (OUT / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: manifest[k] for k in ("notices_with_rows", "window_kinds", "title_date_corrections",
                                                 "ec_unified_reconciliation")}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
