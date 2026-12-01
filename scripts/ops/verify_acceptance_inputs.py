"""Check the source data the owner copies into the acceptance worktree (owner decision 01/12/2026, section 1).

The script reads only this worktree. It never opens the main checkout D:\\Study\\TLCN.

For every item in outputs/acceptance/acceptance_inputs_20261201/required_inputs.csv with action OWNER_COPY it checks:

* the destination exists and no file or folder on the way is a junction or symbolic link;
* the key file has the SHA-256 that ec_unified_20261129/manifest.json (or routes_v1/manifest.json) recorded;
* when the owner saved a source listing (source_listing.csv: relative_path,size,sha256 made at the source
  before copying), every source file is present at the destination with the same size and hash, and no
  extra file appeared;
* the item is ignored by Git in this worktree, so restricted source data cannot be committed by mistake.

It writes outputs/acceptance/acceptance_inputs_20261201/verification.json and exits 0 only when every check passes.

    python -I scripts/ops/verify_acceptance_inputs.py
"""
from __future__ import annotations

import csv
import hashlib
import json
import os
import stat
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

WORKTREE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(WORKTREE / "scripts" / "ops"))
import access_guard  # noqa: E402

OUT = WORKTREE / "outputs" / "acceptance_inputs_20261201"
REQUIRED = OUT / "required_inputs.csv"
LISTING = OUT / "source_listing.csv"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def is_link(path: Path) -> bool:
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return False
    reparse = getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    return stat.S_ISLNK(info.st_mode) or bool(reparse)


def files_under(path: Path) -> list[Path]:
    return [path] if path.is_file() else sorted(p for p in path.rglob("*") if p.is_file() or is_link(p))


def git_ignored(relative: str) -> bool:
    done = subprocess.run(["git", "-C", str(WORKTREE), "check-ignore", "-q", "--no-index", relative],
                          capture_output=True)
    return done.returncode == 0


def read_listing() -> dict:
    if not LISTING.is_file():
        return {}
    with LISTING.open(encoding="utf-8-sig", newline="") as stream:
        return {r["relative_path"].replace("\\", "/"): r for r in csv.DictReader(stream)}


def check_item(item: dict, listing: dict) -> dict:
    relative = item["path"]
    target = WORKTREE / relative
    result = dict(path=relative, checks={}, problems=[])
    access_guard.check_paths([target])

    def fail(code, detail=""):
        result["problems"].append(f"{code} {detail}".strip())

    if not target.exists():
        fail("MISSING")
        return result
    chain = [target] + list(target.parents)[: len(Path(relative).parts) - 1]
    links = [str(p) for p in chain if is_link(p)] + [str(p) for p in files_under(target) if is_link(p)]
    if links:
        fail("LINK_OR_JUNCTION", "; ".join(links))
        return result
    files = files_under(target)
    result["checks"]["file_count"] = len(files)
    result["checks"]["bytes"] = sum(p.stat().st_size for p in files)
    hashes = {p.relative_to(WORKTREE).as_posix(): sha256_file(p) for p in files}
    result["files"] = hashes
    key, expected = item["key_file"], item["expected_sha256"]
    if key:
        actual = hashes.get(key)
        result["checks"]["key_file_sha256"] = actual
        if actual != expected:
            fail("KEY_FILE_CHECKSUM", f"{key}: expected {expected}, found {actual}")
    prefix = relative.rstrip("/") + ("/" if target.is_dir() else "")
    source = {k: v for k, v in listing.items() if k == relative or k.startswith(prefix)}
    if source:
        result["checks"]["source_listing_files"] = len(source)
        for name, row in source.items():
            if name not in hashes:
                fail("NOT_COPIED", name)
            elif hashes[name] != row["sha256"].lower() or (WORKTREE / name).stat().st_size != int(row["size"]):
                fail("DIFFERS_FROM_SOURCE", name)
        for name in hashes:
            if name not in source:
                fail("EXTRA_FILE", name)
    else:
        result["checks"]["source_listing_files"] = None
    result["checks"]["git_ignored"] = git_ignored(relative)
    if not result["checks"]["git_ignored"]:
        fail("NOT_GIT_IGNORED", "restricted source data could be committed")
    return result


def main() -> int:
    with REQUIRED.open(encoding="utf-8", newline="") as stream:
        items = [r for r in csv.DictReader(stream) if r["action"] == "OWNER_COPY"]
    listing = read_listing()
    results = [check_item(item, listing) for item in items]
    with REQUIRED.open(encoding="utf-8", newline="") as stream:
        tracked = [r for r in csv.DictReader(stream) if r["action"] == "PRESENT_TRACKED" and r["key_file"]]
    for item in tracked:
        key = WORKTREE / item["key_file"]
        actual = sha256_file(key) if key.is_file() else None
        problems = [] if actual == item["expected_sha256"] else [f"KEY_FILE_CHECKSUM {item['key_file']}: {actual}"]
        results.append(dict(path=item["path"], checks=dict(key_file_sha256=actual, tracked=True), problems=problems))
    report = dict(checked_at_utc=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                  worktree=str(WORKTREE), source_listing=str(LISTING) if listing else None,
                  status="PASS" if all(not r["problems"] for r in results) else "FAIL", items=results)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "verification.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for r in results:
        print(f"{r['path']}: {'OK' if not r['problems'] else 'FAIL'} {r['checks']} {r['problems'][:5]}")
    if not listing:
        print("No source_listing.csv: file-by-file comparison with the source was not possible.")
    print(f"Status: {report['status']}")
    return 0 if report["status"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
