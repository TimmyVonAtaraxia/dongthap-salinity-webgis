"""Preserve primary metadata for claims and candidate public downloads."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data/external/source_verification_20261129"
URLS = {
    "crossref_vamkenh_doi": "https://api.crossref.org/works/10.3390/w18192379",
    "zenodo_20003854": "https://zenodo.org/api/records/20003854",
    "zenodo_4395277": "https://zenodo.org/api/records/4395277",
    "zenodo_4772967": "https://zenodo.org/api/records/4772967",
    "zenodo_4771261": "https://zenodo.org/api/records/4771261",
}


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=False)
    manifest = {"source_id": "source_verification", "retrieved_at_utc": datetime.now(timezone.utc).isoformat(),
                "retrieved_by": "automated verification script", "license": "metadata only; source licenses recorded per record",
                "data_type": "metadata_only", "files": [], "errors": [], "findings": {},
                "normalized_rows": 0, "qa_status": "METADATA_VERIFIED"}
    try:
        for key, url in URLS.items():
            try:
                with urlopen(Request(url, headers={"User-Agent": "TLCN-academic-data-verification/1.0"}), timeout=20) as response:
                    blob = response.read(2_000_001)
                if len(blob) > 2_000_000:
                    raise ValueError("Metadata response too large")
                path = OUT / f"{key}.json"
                path.write_bytes(blob)
                manifest["files"].append({"file": path.name, "url": url, "bytes": len(blob),
                                          "sha256": hashlib.sha256(blob).hexdigest(), "rows": 1})
                data = json.loads(blob)
                record = data.get("message", data)
                if key.startswith("crossref"):
                    manifest["findings"][key] = {"title": record.get("title"), "publisher": record.get("publisher"),
                        "author": [" ".join(filter(None, [x.get("given"), x.get("family")])) for x in record.get("author", [])],
                        "published": record.get("published"), "link": record.get("link"), "license": record.get("license")}
                else:
                    metadata = record.get("metadata", {})
                    manifest["findings"][key] = {"title": metadata.get("title"), "creators": metadata.get("creators"),
                        "publication_date": metadata.get("publication_date"), "license": metadata.get("license"),
                        "access_status": metadata.get("access_right"),
                        "files": [{"key": f.get("key"), "size": f.get("size"), "checksum": f.get("checksum")}
                                  for f in record.get("files", [])]}
            except Exception as exc:
                manifest["errors"].append({"url": url, "error": f"{type(exc).__name__}: {exc}"})
    finally:
        (OUT / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(OUT)


if __name__ == "__main__":
    main()
