"""Preserve dry-season operator bulletin HTML from the site's public search.

Only report titles with a dated 2020, 2024, 2025 or 2026 dry season are fetched.
The search response and every failure are retained. No values are parsed here.
"""
from __future__ import annotations

import csv
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import time

import requests

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data/external/tiengiang_dry_bulletins_20261129"
SEARCH = ("http://thuyloitiengiang.vn/tim-kiem?p_p_id=IPORTALSEARCHWEB_INSTANCE_yvfi"
          "&p_p_lifecycle=2&p_p_state=normal&p_p_mode=view&p_p_resource_id=searchArticle"
          "&p_p_cacheability=cacheLevelPage")
ARTICLE = "http://thuyloitiengiang.vn/web/thuyloitiengiang/chi-tiet-tin-tuc?id={}"
DATE_RE = re.compile(r"ngày\s+(\d{1,2})/(\d{1,2})/(20\d{2})", re.IGNORECASE)


def selected(item: dict) -> tuple[bool, str]:
    title = item.get("name", "")
    if "Báo cáo tình hình mặn" not in title:
        return False, ""
    match = DATE_RE.search(title)
    if not match:
        return False, ""
    day, month, year = map(int, match.groups())
    try:
        date = datetime(year, month, day).date()
    except ValueError:
        return False, ""
    return year in {2020, 2024, 2025, 2026} and month in {12, 1, 2, 3, 4, 5}, date.isoformat()


def fetch(item: dict) -> dict:
    url = ARTICLE.format(item["id"])
    for attempt in range(2):
        try:
            response = requests.get(url, timeout=25, headers={"User-Agent": "TLCN-academic-data-collection/1.0"})
            response.raise_for_status()
            page_text = response.content.decode("utf-8", errors="replace")
            if not any(title in page_text for title in ("Báo cáo tình hình mặn", "Thông báo mặn", "Thõng báo mặn")):
                raise ValueError("Report title not found in returned HTML")
            path = OUT / "raw_html" / (str(item["id"]) + ".html")
            path.write_bytes(response.content)
            return {"id": item["id"], "url": url, "file": str(path.relative_to(OUT)),
                    "bytes": len(response.content), "sha256": hashlib.sha256(response.content).hexdigest(),
                    "rows": 1, "status": "downloaded"}
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
            if attempt == 0:
                time.sleep(1.0)
    return {"id": item["id"], "url": url, "status": "failed", "error": error}


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=False)
    (OUT / "raw_html").mkdir()
    started = datetime.now(timezone.utc).isoformat()
    manifest = {"source_id": "tiengiang_dry_bulletins", "source_url": SEARCH,
        "retrieved_at_utc": started, "retrieved_by": "automated collection script",
        "data_type": "REPORTED_BULLETIN", "license": "public site; redistribution terms unknown",
        "use_role": "candidate daily labels; freeze holdout before model evaluation",
        "files": [], "errors": [], "qa_status": "PENDING"}
    try:
        response = requests.post(SEARCH, data={"keyword": "mặn", "dirs": ""}, timeout=35,
                                 headers={"User-Agent": "TLCN-academic-data-collection/1.0"})
        response.raise_for_status()
        path = OUT / "search_mặn.json"
        path.write_bytes(response.content)
        manifest["files"].append({"file": path.name, "kind": "original", "url": SEARCH,
            "bytes": len(response.content), "sha256": hashlib.sha256(response.content).hexdigest(), "rows": 1})
        results = response.json()["data"]
        targets = []
        for item in results:
            include, date = selected(item)
            if include:
                targets.append({**item, "report_date": date})
        with (OUT / "article_inventory.csv").open("w", newline="", encoding="utf-8-sig") as stream:
            writer = csv.DictWriter(stream, fieldnames=["id", "name", "createdDate", "report_date", "url"])
            writer.writeheader()
            writer.writerows({"id": x["id"], "name": x["name"], "createdDate": x.get("createdDate"),
                              "report_date": x["report_date"], "url": ARTICLE.format(x["id"])} for x in targets)
        inventory_path = OUT / "article_inventory.csv"
        manifest["files"].append({"file": inventory_path.name, "kind": "normalized", "rows": len(targets),
            "bytes": inventory_path.stat().st_size, "sha256": hashlib.sha256(inventory_path.read_bytes()).hexdigest()})
        manifest["search_results"] = len(results)
        manifest["selected_reports"] = len(targets)
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = {pool.submit(fetch, item): item for item in targets}
            for index, future in enumerate(as_completed(futures), 1):
                result = future.result()
                if result["status"] == "downloaded":
                    manifest["files"].append({k: v for k, v in result.items() if k != "status"})
                else:
                    manifest["errors"].append(result)
                if index % 50 == 0:
                    print(f"HTML {index}/{len(targets)}", flush=True)
        manifest["qa_status"] = "RAW_COLLECTED_NEEDS_EXTRACTION" if not manifest["errors"] else "PARTIAL_RAW"
    except Exception as exc:
        manifest["errors"].append({"error": f"{type(exc).__name__}: {exc}"})
        manifest["qa_status"] = "FAILED"
    finally:
        (OUT / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(OUT)


if __name__ == "__main__":
    main()
