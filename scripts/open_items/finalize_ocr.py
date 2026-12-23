"""Write the OCR/manual transcription manifest from saved files and source PDFs."""
from __future__ import annotations

import csv
import hashlib
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image, ImageChops

from scripts.open_items.ocr_bulletins import MAIN, OUT
from scripts.open_items.render_pdf_pages import PAGE_SPECS


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> None:
    parent = json.loads((MAIN / "manifest.json").read_text(encoding="utf-8"))
    source_files = []
    source_copy_dir = OUT / "source_pdf"
    source_copy_dir.mkdir(parents=True, exist_ok=True)
    for stem in ("22905", "22844", "19054"):
        name = f"raw/{stem}.pdf"
        entry = next(f for f in parent["files"] if f["file"] == name)
        copy = source_copy_dir / f"{stem}.pdf"
        shutil.copyfile(MAIN / name, copy)
        source_files.append({"file": copy.relative_to(OUT).as_posix(), "url": entry["url"],
                             "bytes": copy.stat().st_size, "sha256": sha(copy)})
    page_audit = []
    files = list(source_files)
    for stem, page in PAGE_SPECS:
        path = OUT / "pages" / f"{stem}_p{page}.png"
        with Image.open(path) as image:
            blank = ImageChops.difference(image.convert("RGB"),
                                         Image.new("RGB", image.size, "white")).getbbox() is None
        classification = "BLANK" if blank else "STATION_TABLE" if stem == "19054" and page == 1 else "MAP_ONLY"
        page_audit.append({"source_file": f"{stem}.pdf", "page": page, "classification": classification})
        files.append({"file": path.relative_to(OUT).as_posix(), "url": "rendered from source PDF",
                      "bytes": path.stat().st_size, "sha256": sha(path)})
    for name in ("transcription_pass1.csv", "transcription_pass2.csv", "observed_salinity.csv",
                 "forecast_salinity.csv", "disagreements.csv"):
        path = OUT / name
        files.append({"file": name, "url": "derived from 19054.pdf page 1",
                      "bytes": path.stat().st_size, "sha256": sha(path)})
    with (OUT / "observed_salinity.csv").open(encoding="utf-8-sig", newline="") as stream:
        observed = list(csv.DictReader(stream))
    with (OUT / "forecast_salinity.csv").open(encoding="utf-8-sig", newline="") as stream:
        forecast = list(csv.DictReader(stream))
    manifest = {
        "source_id": "nchmf_ocr_20261129",
        "source_url": source_files[-1]["url"],
        "retrieved_at_utc": parent.get("retrieved_at_utc", "unknown"),
        "processed_at_utc": datetime.now(timezone.utc).isoformat(),
        "retrieved_by": "source PDFs from original NCHMF collector; two manual verification readings",
        "files": files,
        "input_files": source_files,
        "errors": [],
        "qa_status": "TWO_SEQUENTIAL_READINGS_AGREED_14_OF_14_SAME_OPERATOR",
        "available_at": "2024-03-10T15:30:00+07:00 from bulletin header",
        "time_zone": "Asia/Ho_Chi_Minh",
        "license": "Public agency bulletin; redistribution terms not stated",
        "unit_evidence": "19054.pdf page 1 table labels Smax (‰)",
        "source_rows": 7,
        "normalized_rows": len(observed) + len(forecast),
        "observed_rows": len(observed),
        "forecast_rows": len(forecast),
        "source_example_rows": observed[:2] + forecast[:1],
        "coverage": {"stations": sorted({r["station_id"] for r in observed}),
                     "observed_period": ["2024-03-01", "2024-03-10"],
                     "forecast_period": ["2024-03-11", "2024-03-20"]},
        "page_audit": page_audit,
        "disagreements": 0,
        "transcription_limitation": "Two sequential visual readings by the same operator, not independent reviewers",
    }
    (OUT / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"observed": len(observed), "forecast": len(forecast), "page_audit": page_audit}, ensure_ascii=False))


if __name__ == "__main__":
    main()
