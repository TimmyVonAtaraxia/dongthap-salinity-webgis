"""Read-only SHA-256 snapshot of locked assets, with a compare mode.

Usage (read-only, writes only the output JSON):
  python -I -B scripts/spatial/check_locked_assets.py --out before.json
  python -I -B scripts/spatial/check_locked_assets.py --out after.json --compare before.json

The prospective issue log is append-only and grows every day, so it is not compared as a
whole file: the snapshot records its byte length and the SHA-256 of those bytes, and the
compare step checks that the current file still starts with exactly that prefix.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys

MAIN = Path(__file__).resolve().parents[2]
V4 = Path(__file__).resolve().parents[3] / "TLCN-v4"
V5 = Path(__file__).resolve().parents[3] / "TLCN-v5"


def default_spec() -> dict:
    files = sorted(str(p) for p in (MAIN / "data/holdout").glob("prospective_2026_27_protocol*.json"))
    files += [str(MAIN / "data/models/daily_registry.json"), str(MAIN / "data/models/multivariate_registry.json"),
              str(MAIN / "data/metadata/station_master_v2.csv"),
              str(V4 / "data/prospective_v4/shadow_protocol_v4.json"),
              str(V5 / "data/prospective_v5/shadow_protocol_v5.json")]
    trees = [str(MAIN / "runs/daily_ec"), str(MAIN / "data/derived/ec_unified_20261129"),
             str(V5 / "runs/daily_ec_v5_candidates")]
    return dict(files=files, trees=trees, append_only=[str(MAIN / "data/prospective/daily_issue_log.csv")])


def sha256_file(path: Path, limit: int | None = None) -> str:
    digest = hashlib.sha256()
    remaining = limit
    with path.open("rb") as stream:
        while True:
            size = 1 << 20 if remaining is None else min(1 << 20, remaining)
            if size == 0:
                break
            chunk = stream.read(size)
            if not chunk:
                break
            digest.update(chunk)
            if remaining is not None:
                remaining -= len(chunk)
    return digest.hexdigest()


def snapshot(spec: dict) -> dict:
    files = {}
    for name in spec.get("files", []):
        path = Path(name)
        files[name] = sha256_file(path) if path.is_file() else None
    trees = {}
    for name in spec.get("trees", []):
        root = Path(name)
        entries = {}
        if root.is_dir():
            for path in sorted(root.rglob("*")):
                if path.is_file():
                    entries[str(path)] = sha256_file(path)
        trees[name] = entries if root.is_dir() else None
    append_only = {}
    for name in spec.get("append_only", []):
        path = Path(name)
        if path.is_file():
            length = path.stat().st_size
            append_only[name] = dict(length=length, prefix_sha256=sha256_file(path, length))
        else:
            append_only[name] = None
    return dict(created_at_utc=datetime.now(timezone.utc).isoformat(), files=files, trees=trees,
                append_only=append_only)


def compare(previous: dict, current: dict) -> dict:
    changed, added, removed = [], [], []
    for name, old in previous.get("files", {}).items():
        new = current.get("files", {}).get(name)
        if old != new:
            (added if old is None else removed if new is None else changed).append(name)
    for tree, old_entries in previous.get("trees", {}).items():
        old_entries = old_entries or {}
        new_entries = current.get("trees", {}).get(tree) or {}
        for name, digest in old_entries.items():
            if name not in new_entries:
                removed.append(name)
            elif new_entries[name] != digest:
                changed.append(name)
        added += [name for name in new_entries if name not in old_entries]
    append_checks = {}
    for name, old in previous.get("append_only", {}).items():
        path = Path(name)
        if old is None:
            append_checks[name] = "ABSENT_BEFORE"
            continue
        if not path.is_file():
            removed.append(name)
            append_checks[name] = "MISSING"
            continue
        size = path.stat().st_size
        if size < old["length"] or sha256_file(path, old["length"]) != old["prefix_sha256"]:
            changed.append(name)
            append_checks[name] = "PREFIX_CHANGED"
        else:
            append_checks[name] = f"PREFIX_UNCHANGED (+{size - old['length']} bytes appended)"
    status = "CHANGED" if changed or added or removed else "UNCHANGED"
    return dict(status=status, changed=sorted(changed), added=sorted(added), removed=sorted(removed),
                append_only=append_checks)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", required=True, help="Path of the snapshot JSON to write.")
    parser.add_argument("--compare", help="Previous snapshot JSON to compare against.")
    args = parser.parse_args(argv)
    current = snapshot(default_spec())
    if args.compare:
        previous = json.loads(Path(args.compare).read_text(encoding="utf-8"))
        current["comparison"] = dict(against=args.compare, **compare(previous, current))
    Path(args.out).write_text(json.dumps(current, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    n_files = len(current["files"]) + sum(len(v or {}) for v in current["trees"].values())
    print(f"Hashed {n_files} files; append-only: {len(current['append_only'])}")
    if args.compare:
        print(f"Comparison: {current['comparison']['status']}")
        return 0 if current["comparison"]["status"] == "UNCHANGED" else 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
