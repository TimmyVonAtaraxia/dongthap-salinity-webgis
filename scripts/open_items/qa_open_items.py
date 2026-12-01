"""Verify committed open-item evidence and summarize only available datasets."""
from __future__ import annotations

import csv
import hashlib
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MANIFEST_DIRS = {
    "bulletins": ROOT / "data/raw/observations/bulletins_2016_2020_20261129",
    "bathymetry_search": ROOT / "data/raw/terrain/riverbed_bathymetry_20261129",
    "unep_dhi": ROOT / "docs/research/open_items/source_verification_unep_dhi",
    "nchmf_ocr": ROOT / "data/raw/observations/nchmf_ocr_20261129",
}


def verify_manifest(directory: Path) -> dict:
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    errors = []
    for entry in manifest.get("files", []):
        path = (directory / entry["file"]).resolve()
        if not path.is_relative_to(directory.resolve()):
            errors.append(f"outside_manifest_directory:{entry['file']}")
            continue
        if not path.is_file():
            errors.append(f"missing:{entry['file']}")
            continue
        if path.stat().st_size != entry["bytes"]:
            errors.append(f"bytes:{entry['file']}")
        if hashlib.sha256(path.read_bytes()).hexdigest() != entry["sha256"]:
            errors.append(f"sha256:{entry['file']}")
    return {"files_checked": len(manifest.get("files", [])), "errors": errors}


def verify_git_blob(directory: Path, revision: str = "HEAD") -> list[str]:
    """Compare manifest hashes against repository blobs, not just working files."""
    root = ROOT.resolve()
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    errors = []
    for entry in manifest.get("files", []):
        rel = (directory / entry["file"]).resolve().relative_to(root).as_posix()
        try:
            blob = subprocess.check_output(["git", "show", f"{revision}:{rel}"], cwd=root)
        except subprocess.CalledProcessError:
            errors.append(f"git_missing:{rel}")
            continue
        if hashlib.sha256(blob).hexdigest() != entry["sha256"]:
            errors.append(f"git_sha256:{rel}")
    return errors


def verify_input_files(manifest: dict, directory: Path | None = None) -> list[str]:
    errors = []
    for entry in manifest.get("input_files", []):
        path = Path(entry["file"])
        if not path.is_absolute():
            path = (directory / path) if directory is not None else path
        if not path.is_file():
            errors.append(f"input_missing:{path}")
            continue
        if path.stat().st_size != entry["bytes"]:
            errors.append(f"input_bytes:{path}")
        if hashlib.sha256(path.read_bytes()).hexdigest() != entry["sha256"]:
            errors.append(f"input_sha256:{path}")
    return errors


def csv_summary(path: Path) -> dict:
    if not path.exists():
        return {"rows": 0, "stations": 0, "first": None, "last": None,
                "ambiguous": 0, "numeric_values": 0, "unique_station_date_value": 0}
    with path.open(encoding="utf-8-sig", newline="") as source:
        rows = list(csv.DictReader(source))
    dates = sorted(row["observation_time"] for row in rows if row.get("observation_time"))
    return {
        "rows": len(rows),
        "stations": len({row["station_id"] for row in rows if row.get("station_id")}),
        "first": dates[0] if dates else None,
        "last": dates[-1] if dates else None,
        "ambiguous": sum("OBSERVED_FORECAST_AMBIGUOUS" in row.get("quality_flag", "") for row in rows),
        "numeric_values": sum(bool(row.get("value")) for row in rows),
        "unique_station_date_value": len({(row.get("station_id", ""), row.get("observation_time", ""), row.get("value", "")) for row in rows}),
    }


def main() -> None:
    checked = {key: verify_manifest(path) for key, path in MANIFEST_DIRS.items()}
    committed = {key: verify_git_blob(path) for key, path in MANIFEST_DIRS.items()}
    bulletin = MANIFEST_DIRS["bulletins"]
    ocr = MANIFEST_DIRS["nchmf_ocr"]
    ocr_manifest = json.loads((ocr / "manifest.json").read_text(encoding="utf-8"))
    with (ocr / "disagreements.csv").open(encoding="utf-8-sig", newline="") as source:
        disagreement_count = len(list(csv.DictReader(source)))
    report = {
        "scope": "Tasks 1-4; no merge into main checkout",
        "manifests": checked,
        "git_blob_errors": committed,
        "source_pdf_errors": verify_input_files(ocr_manifest, directory=ocr),
        "observed": csv_summary(bulletin / "observed_salinity.csv"),
        "forecast": csv_summary(bulletin / "forecast_salinity.csv"),
        "ocr_observed": csv_summary(ocr / "observed_salinity.csv"),
        "ocr_forecast": csv_summary(ocr / "forecast_salinity.csv"),
        "needs_ocr": json.loads((bulletin / "manifest.json").read_text(encoding="utf-8")).get("needs_ocr", []),
        "ocr_disagreements": disagreement_count,
        "ocr_page_audit": ocr_manifest["page_audit"],
    }
    report["qa_status"] = "PASS" if (all(not result["errors"] for result in checked.values())
                                        and all(not errors for errors in committed.values())
                                        and not report["source_pdf_errors"]
                                        and disagreement_count == 0) else "FAIL"
    out = ROOT / "outputs/data_quality/open_items_20261129/qa.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False))
    if report["qa_status"] != "PASS":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
