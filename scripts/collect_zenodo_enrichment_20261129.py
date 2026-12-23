"""Download small open Zenodo research files with source checksums.

The 2.64 GB map archive is intentionally represented by metadata only until a
storage limit is chosen. No pickle/joblib model is downloaded or executed.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "data/external/source_verification_20261129"
BASE = ROOT / "data/external"
SELECTIONS = {
    "zenodo_salinity_sections_20261129": ("4395277", lambda key, size: key.endswith(".txt")),
    "zenodo_salinity_scenarios_20261129": ("4772967", lambda key, size: size <= 25_000_000),
    "zenodo_salinity_maps_metadata_20261129": ("20003854", lambda key, size:
        key.endswith(".json") or key in {"README.md", "Mekong_Station_Metadata.csv"}),
}


def get(url: str, limit: int) -> bytes:
    with urlopen(Request(url, headers={"User-Agent": "TLCN-academic-data-collection/1.0"}), timeout=60) as response:
        blob = response.read(limit + 1)
    if len(blob) > limit:
        raise ValueError("Response exceeds declared size")
    return blob


def collect(name: str, record_id: str, accept) -> Path:
    source_path = SOURCE / f"zenodo_{record_id}.json"
    source = json.loads(source_path.read_text(encoding="utf-8"))
    folder = BASE / name
    folder.mkdir(parents=True, exist_ok=False)
    metadata = source.get("metadata", {})
    manifest = {"source_id": name, "source_url": f"https://zenodo.org/records/{record_id}",
        "retrieved_at_utc": datetime.now(timezone.utc).isoformat(), "retrieved_by": "automated collection script",
        "data_type": "OBSERVED" if record_id == "4395277" else "SIMULATED",
        "license": metadata.get("license"), "access_status": metadata.get("access_right"),
        "use_role": "reference only; not a new validation label", "files": [], "skipped_files": [], "errors": [],
        "qa_status": "PENDING", "available_at": "unknown", "time_zone": "unknown"}
    try:
        original = folder / "zenodo_record.json"
        original.write_bytes(source_path.read_bytes())
        manifest["files"].append({"file": original.name, "kind": "source_metadata", "rows": 1,
            "bytes": original.stat().st_size, "sha256": hashlib.sha256(original.read_bytes()).hexdigest(),
            "url": f"https://zenodo.org/api/records/{record_id}"})
        for item in source.get("files", []):
            key, size = item["key"], item["size"]
            if not accept(key, size):
                manifest["skipped_files"].append({"key": key, "bytes": size, "reason": "selection_or_size_limit"})
                continue
            url = item.get("links", {}).get("self") or item.get("links", {}).get("content")
            if not url:
                manifest["errors"].append({"key": key, "error": "Missing download URL"})
                continue
            try:
                blob = get(url, size + 1024)
                md5 = hashlib.md5(blob).hexdigest()
                expected = item.get("checksum", "").removeprefix("md5:")
                if expected and md5 != expected:
                    raise ValueError("Zenodo MD5 mismatch")
                path = folder / key
                path.write_bytes(blob)
                manifest["files"].append({"file": key, "kind": "original", "rows": None,
                    "bytes": len(blob), "sha256": hashlib.sha256(blob).hexdigest(),
                    "source_md5": expected, "url": url})
            except Exception as exc:
                manifest["errors"].append({"key": key, "url": url, "error": f"{type(exc).__name__}: {exc}"})
        manifest["qa_status"] = "DOWNLOADED_RAW_NEEDS_SEMANTIC_QA" if not manifest["errors"] else "PARTIAL"
    finally:
        (folder / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return folder


if __name__ == "__main__":
    for name, (record_id, accept) in SELECTIONS.items():
        print(collect(name, record_id, accept), flush=True)
