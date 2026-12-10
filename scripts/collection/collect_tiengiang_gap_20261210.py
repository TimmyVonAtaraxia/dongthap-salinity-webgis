"""Fetch Tiền Giang operator salinity reports that earlier collections skipped.

Selection comes from the frozen site search inventory of 29/11/2026 (hashed in each
manifest), minus every report id already held in the 2026-11-29 notice/bulletin archives
or the 2026-12-08 HTTP supplement. Older "Thông báo mặn" notices (2020-12, 2021, 2022,
2025, 2026) go to one folder and the newer "Báo cáo tình hình mặn" reports, mostly the
wet-season months never collected, to another. Values are parsed by the unchanged
normalizer of 29/11/2026. Nothing here writes outside the two new folders.
"""
from __future__ import annotations

import csv
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from scripts import collect_tiengiang_dry_bulletins_20261129 as base  # noqa: E402
from scripts import normalize_tiengiang_dry_bulletins_20261129 as normalizer  # noqa: E402

SEARCH = ROOT / "data/external/tiengiang_dry_bulletins_20261129/search_mặn.json"
HELD = [ROOT / "data/external/tiengiang_dry_bulletins_20261129/article_inventory.csv",
        ROOT / "data/raw/observations/tiengiang_dry_notices_20261129/article_inventory.csv"]
HTTP_RAW = ROOT / "data/staging/public_supplement_20261208_http/raw"
NOTICES = ROOT / "data/external/tiengiang_gap_notices_20261210"
REPORTS = ROOT / "data/external/tiengiang_gap_bulletins_20261210"
DATE_RE = re.compile(r"ngày\s+(\d{1,2})\s*[-/.]\s*(\d{1,2})\s*[-/.]+\s*(20\d{2})", re.IGNORECASE)


def held_ids() -> set[str]:
    ids = set()
    for path in HELD:
        with path.open(encoding="utf-8-sig", newline="") as stream:
            ids |= {row["id"] for row in csv.DictReader(stream)}
    ids |= {m.group(1) for p in HTTP_RAW.glob("*.html") if (m := re.search(r"id(\d+)", p.name))}
    return ids


def targets() -> dict[Path, list[dict]]:
    items = json.loads(SEARCH.read_text(encoding="utf-8"))["data"]
    held = held_ids()
    chosen = {NOTICES: [], REPORTS: []}
    for item in items:
        if str(item["id"]) in held:
            continue
        title = item.get("name", "").strip().lower()
        folder = NOTICES if title.startswith(("thông báo mặn", "thõng báo mặn")) else \
            REPORTS if title.startswith("báo cáo tình hình mặn") else None
        match = DATE_RE.search(title)
        if folder is None or not match:
            continue
        day, month, year = map(int, match.groups())
        try:
            report = datetime(year, month, day).date().isoformat()
        except ValueError:
            continue
        chosen[folder].append({**item, "report_date": report})
    return chosen


def collect(folder: Path, items: list[dict]) -> None:
    folder.mkdir(parents=True, exist_ok=False)
    (folder / "raw_html").mkdir()
    base.OUT = folder
    search_bytes = SEARCH.read_bytes()
    manifest = {"source_id": folder.name, "source_url": base.SEARCH,
                "selection_inventory": str(SEARCH.relative_to(ROOT)).replace("\\", "/"),
                "selection_inventory_sha256": hashlib.sha256(search_bytes).hexdigest(),
                "selection_rule": "report ids in the frozen 2026-11-29 search, not held by earlier archives",
                "retrieved_at_utc": datetime.now(timezone.utc).isoformat(),
                "retrieved_by": "Claude Code, at user's request (10/12/2026)",
                "data_type": "REPORTED_BULLETIN", "license": "public site; redistribution terms unknown",
                "use_role": "candidate labels; not used to choose or tune the serving models",
                "files": [], "errors": [], "selected_reports": len(items)}
    inventory = folder / "article_inventory.csv"
    with inventory.open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.DictWriter(stream, fieldnames=["id", "name", "createdDate", "report_date", "url"])
        writer.writeheader()
        writer.writerows({"id": x["id"], "name": x["name"], "createdDate": x.get("createdDate"),
                          "report_date": x["report_date"], "url": base.ARTICLE.format(x["id"])}
                         for x in sorted(items, key=lambda x: x["report_date"]))
    manifest["files"].append({"file": inventory.name, "kind": "normalized", "rows": len(items),
                              "bytes": inventory.stat().st_size,
                              "sha256": hashlib.sha256(inventory.read_bytes()).hexdigest()})
    for index, item in enumerate(items, 1):
        result = base.fetch(item)
        if result["status"] == "downloaded":
            manifest["files"].append({k: v for k, v in result.items() if k != "status"})
        else:
            manifest["errors"].append(result)
        if index % 50 == 0:
            print(folder.name, index, "/", len(items), flush=True)
        time.sleep(0.5)
    manifest["qa_status"] = "RAW_COLLECTED_NEEDS_EXTRACTION" if not manifest["errors"] else "PARTIAL_RAW"
    (folder / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def normalize(folder: Path) -> None:
    """Run the frozen 29/11 normalizer; if its coverage summary trips on undated peaks
    (tide header unreadable), finish the manifest here with those rows counted apart."""
    try:
        normalizer.normalize(folder)
        return
    except TypeError:
        pass
    import pandas as pd
    output = folder / "observed_salinity.csv"
    frame = pd.read_csv(output, dtype=str, encoding="utf-8-sig")
    manifest_path = folder / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["files"] = [item for item in manifest["files"] if item["file"] != output.name]
    manifest["files"].append({"file": output.name, "kind": "normalized", "rows": len(frame),
                              "bytes": output.stat().st_size, "sha256": hashlib.sha256(output.read_bytes()).hexdigest()})
    undated = frame.observation_time.isna()
    manifest["normalized_rows"] = len(frame)
    manifest["rows_without_observation_date"] = int(undated.sum())
    manifest["undated_reports"] = sorted(frame.loc[undated, "source_url"].unique().tolist())
    dated = frame[~undated].assign(_date=lambda f: pd.to_datetime(f.observation_time, errors="coerce"))
    manifest["coverage"] = {station: {"rows": len(part), "days": int(part._date.dt.date.nunique()),
                                      "first": part.observation_time.min(), "last": part.observation_time.max()}
                            for station, part in dated.groupby("station_id")}
    manifest["qa_status"] = "NORMALIZED_REPORTED_VALUES_WITH_GAPS"
    manifest["forecast_rows"] = 0
    manifest["time_policy"] = ("Tide-window dates come from table headers; peaks whose header has no readable "
                               "date stay undated and are not used. Site createdDate has no timezone declaration.")
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(folder, len(frame), "values,", int(undated.sum()), "undated")


def main() -> None:
    if "--normalize-only" in sys.argv:
        for folder in (NOTICES, REPORTS):
            normalize(folder)
        return
    chosen = targets()
    for folder, items in chosen.items():
        print(folder.name, len(items), "reports", flush=True)
        if "--dry-run" in sys.argv:
            months = sorted({x["report_date"][:7] for x in items})
            print(" ", months)
            continue
        collect(folder, items)
        normalize(folder)


if __name__ == "__main__":
    main()
