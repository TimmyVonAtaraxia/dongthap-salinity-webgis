"""Fetch 2020/2024 notices whose titles use hyphen-separated dates."""
from __future__ import annotations

import csv
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts import collect_tiengiang_dry_bulletins_20261129 as base

OUT = ROOT / "data/external/tiengiang_dry_notices_20261129"
DATE_RE = re.compile(r"ngày\s+(\d{1,2})[-/](\d{1,2})[-/]+(20\d{2})", re.IGNORECASE)


def main() -> None:
    base.OUT = OUT
    manifest_path = OUT / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    source = ROOT / "data/external/tiengiang_dry_bulletins_20261129/search_mặn.json"
    items = json.loads(source.read_text(encoding="utf-8"))["data"]
    inventory_path = OUT / "article_inventory.csv"
    with inventory_path.open("r", newline="", encoding="utf-8-sig") as stream:
        existing = list(csv.DictReader(stream))
    ids = {x["id"] for x in existing}
    targets = []
    for item in items:
        title = item.get("name", "").lower()
        if not title.startswith(("thông báo mặn", "thõng báo mặn")) or item["id"] in ids:
            continue
        match = DATE_RE.search(title)
        if not match:
            continue
        day, month, year = map(int, match.groups())
        if year in {2020, 2024} and month in {12, 1, 2, 3, 4, 5}:
            targets.append({**item, "report_date": datetime(year, month, day).date().isoformat()})
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(base.fetch, item) for item in targets]
        for future in as_completed(futures):
            result = future.result()
            if result["status"] == "downloaded":
                manifest["files"].append({k: v for k, v in result.items() if k != "status"})
            else:
                manifest["errors"].append(result)
    existing.extend({"id": x["id"], "name": x["name"], "createdDate": x.get("createdDate"),
                     "report_date": x["report_date"], "url": base.ARTICLE.format(x["id"])} for x in targets)
    with inventory_path.open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.DictWriter(stream, fieldnames=["id", "name", "createdDate", "report_date", "url"])
        writer.writeheader()
        writer.writerows(existing)
    entry = next(x for x in manifest["files"] if x["file"] == inventory_path.name)
    entry.update({"rows": len(existing), "bytes": inventory_path.stat().st_size,
                  "sha256": hashlib.sha256(inventory_path.read_bytes()).hexdigest()})
    manifest["selected_reports"] = len(existing)
    manifest["qa_status"] = "RAW_COLLECTED_NEEDS_EXTRACTION" if not manifest["errors"] else "PARTIAL_RAW"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(len(targets), "additional notices")


if __name__ == "__main__":
    main()
