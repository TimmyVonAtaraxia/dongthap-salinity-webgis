"""Preserve 2020 and 2024 dry-season 'Thông báo mặn' HTML."""
from __future__ import annotations

import csv
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts import collect_tiengiang_dry_bulletins_20261129 as base

OUT = ROOT / "data/external/tiengiang_dry_notices_20261129"
DATE_RE = re.compile(r"ngày\s+(\d{1,2})/(\d{1,2})/{1,2}(20\d{2})", re.IGNORECASE)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=False)
    (OUT / "raw_html").mkdir()
    base.OUT = OUT
    source = ROOT / "data/external/tiengiang_dry_bulletins_20261129/search_mặn.json"
    items = json.loads(source.read_text(encoding="utf-8"))["data"]
    selected = []
    for item in items:
        title = item.get("name", "").lower()
        if not title.startswith(("thông báo mặn", "thõng báo mặn")):
            continue
        match = DATE_RE.search(title)
        if not match:
            continue
        day, month, year = map(int, match.groups())
        if year in {2020, 2024} and month in {12, 1, 2, 3, 4, 5}:
            selected.append({**item, "report_date": datetime(year, month, day).date().isoformat()})
    manifest = {"source_id": "tiengiang_dry_notices", "source_url": base.SEARCH,
        "retrieved_at_utc": datetime.now(timezone.utc).isoformat(), "retrieved_by": "automated collection script",
        "data_type": "REPORTED_BULLETIN", "license": "public site; redistribution terms unknown",
        "use_role": "candidate daily labels; holdout not frozen", "files": [], "errors": [],
        "selected_reports": len(selected), "qa_status": "PENDING",
        "search_inventory_source": str(source.relative_to(ROOT)).replace("\\", "/"),
        "search_inventory_sha256": hashlib.sha256(source.read_bytes()).hexdigest()}
    with (OUT / "article_inventory.csv").open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.DictWriter(stream, fieldnames=["id", "name", "createdDate", "report_date", "url"])
        writer.writeheader()
        writer.writerows({"id": x["id"], "name": x["name"], "createdDate": x.get("createdDate"),
                          "report_date": x["report_date"], "url": base.ARTICLE.format(x["id"])} for x in selected)
    path = OUT / "article_inventory.csv"
    manifest["files"].append({"file": path.name, "kind": "normalized", "rows": len(selected),
        "bytes": path.stat().st_size, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()})
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(base.fetch, item) for item in selected]
        for index, future in enumerate(as_completed(futures), 1):
            result = future.result()
            if result["status"] == "downloaded":
                manifest["files"].append({k: v for k, v in result.items() if k != "status"})
            else:
                manifest["errors"].append(result)
            if index % 50 == 0:
                print(f"HTML {index}/{len(selected)}", flush=True)
    manifest["qa_status"] = "RAW_COLLECTED_NEEDS_EXTRACTION" if not manifest["errors"] else "PARTIAL_RAW"
    (OUT / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(OUT)


if __name__ == "__main__":
    main()
