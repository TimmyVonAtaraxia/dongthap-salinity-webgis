"""Read-only check of the V2, V4 and V5 issue logs and their hash anchors. Writes nothing.

  .venv\\Scripts\\python.exe -X utf8 scripts\\ops\\verify_issue_logs.py

V2: full hash chain (verify_log) and anchors (verify_anchors). V4, V5: anchors (each anchored row hash must
still be in the log). Exit code 0 when every available log passes, 1 otherwise. Do not run inside
08:45-09:45 or 16:45-17:45 Asia/Ho_Chi_Minh.
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from scripts.prospective.anchor_log import AnchorMismatch, verify_anchors  # noqa: E402
from scripts.prospective.run_daily_cycle import verify_log  # noqa: E402

LOGS = {
    "V2": (ROOT / "data/prospective/daily_issue_log.csv", ROOT / "data/prospective/log_anchors.csv"),
    "V4": (Path(r"D:\Study\TLCN-v4\data\prospective_v4\shadow_issue_log.csv"),
           Path(r"D:\Study\TLCN-v4\data\prospective_v4\log_anchors.csv")),
    "V5": (Path(r"D:\Study\TLCN-v5\data\prospective_v5\shadow_issue_log.csv"),
           Path(r"D:\Study\TLCN-v5\data\prospective_v5\log_anchors.csv")),
}


def count(path):
    with path.open(encoding="utf-8") as stream:
        return max(sum(1 for _ in stream) - 1, 0)


def main():
    report, ok = {}, True
    for name, (log, anchors) in LOGS.items():
        entry = dict(log=str(log), anchors=str(anchors))
        if not log.exists():
            entry["status"] = "MISSING_LOG"
            ok = False
        else:
            try:
                if name == "V2":
                    verify_log(log)
                    entry["hash_chain"] = "OK"
                entry["anchor_errors"] = verify_anchors(log, anchors) if anchors.exists() else "NO_ANCHOR_FILE"
                entry["rows"] = count(log)
                entry["anchor_rows"] = count(anchors) if anchors.exists() else 0
                entry["status"] = "OK" if anchors.exists() else "NO_ANCHORS"
                ok = ok and anchors.exists()
            except (AnchorMismatch, ValueError) as exc:
                entry["status"] = "FAILED"
                entry["error"] = str(exc)
                ok = False
        report[name] = entry
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
