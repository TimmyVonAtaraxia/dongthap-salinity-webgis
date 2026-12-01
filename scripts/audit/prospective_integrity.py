"""Task 5: tamper scenarios on COPIES of the prospective issue log and live store.

Copies go to outputs/data_quality/data_readiness_audit/tmp/ (git-ignored by the audit, never committed). The
verification and scoring functions are imported from this worktree's scripts/prospective/, whose
code is identical (modulo line endings) to the main checkout at the audited commit.
"""
from __future__ import annotations

import csv
import shutil
from datetime import datetime, timezone
from pathlib import Path
import sys

sys.dont_write_bytecode = True
WORKTREE = Path(__file__).resolve().parents[2]
if str(WORKTREE) not in sys.path:
    sys.path.insert(0, str(WORKTREE))

from scripts.audit import common  # noqa: E402
from scripts.prospective.run_daily_cycle import COLUMNS, row_hash, verify_log  # noqa: E402
from scripts.prospective.score_issues import score_issues, v2_labels  # noqa: E402

TMP = common.OUT / "tmp"


def read(path: Path) -> list[dict]:
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def write(path: Path, rows: list[dict]) -> None:
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=COLUMNS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def rechain(rows: list[dict]) -> list[dict]:
    previous = ""
    out = []
    for row in rows:
        row = dict(row)
        row["prev_row_sha256"] = previous
        row["row_sha256"] = row_hash(row)
        previous = row["row_sha256"]
        out.append(row)
    return out


def detected(path: Path) -> tuple[bool, str]:
    try:
        verify_log(path)
        return False, "verify_log passed"
    except ValueError as exc:
        return True, f"verify_log: {exc}"


def scenarios(base: list[dict], folder: Path) -> list[dict]:
    mid = len(base) // 2
    cases = {}
    edited = [dict(r) for r in base]
    edited[mid]["ec_mS_m"] = "999.0"
    cases["edit_middle_row_value"] = edited
    cases["delete_middle_row"] = base[:mid] + base[mid + 1:]
    cases["truncate_last_row"] = base[:-1]
    rewritten = [dict(r) for r in base]
    rewritten[mid]["ec_mS_m"] = "999.0"
    cases["rewrite_all_and_recompute_hashes"] = rechain(rewritten)
    dup = dict(base[-1])
    dup["prev_row_sha256"] = base[-1]["row_sha256"]
    dup["row_sha256"] = row_hash(dup)
    cases["append_duplicate_key_valid_chain"] = base + [dup]
    first_day = base[0]["issue_date"]
    cases["drop_first_issue_day_no_rehash"] = [r for r in base if r["issue_date"] != first_day]
    cases["drop_first_issue_day_with_rehash"] = rechain([r for r in base if r["issue_date"] != first_day])
    results = []
    for name, rows in cases.items():
        path = folder / f"{name}.csv"
        write(path, rows)
        hit, evidence = detected(path)
        results.append({"scenario": name, "detected": hit, "evidence": evidence, "rows": len(rows)})
    return results


def label_scenarios() -> list[dict]:
    """v2_labels on synthetic live rows: one peak first seen after the D+3 deadline."""
    def peak(agg, seen, value):
        return {"station": "RACH_MUONG", "observation_date": "2026-12-10", "aggregation": agg, "ec_mS_m": str(value),
                "retrieved_at_utc": seen, "first_seen_utc": seen}
    now = datetime(2026, 12, 20, tzinfo=timezone.utc)
    on_time = [peak("tidal_peak_am", "2026-12-11T02:00:00Z", 700), peak("tidal_peak_pm", "2026-12-12T02:00:00Z", 800)]
    late = [peak("tidal_peak_am", "2026-12-11T02:00:00Z", 700), peak("tidal_peak_pm", "2026-12-14T17:30:00Z", 800)]
    just_in = [peak("tidal_peak_am", "2026-12-11T02:00:00Z", 700), peak("tidal_peak_pm", "2026-12-13T16:59:00Z", 800)]
    revised = on_time + [peak("tidal_peak_pm", "2026-12-12T09:00:00Z", 1200)]
    out = []
    for name, rows, expect in (("both_peaks_before_deadline", on_time, "COMPLETE"),
                               ("pm_peak_after_deadline_D+4_00:30_local", late, "PARTIAL"),
                               ("pm_peak_at_D+3_23:59_local", just_in, "COMPLETE"),
                               ("later_revision_ignored", revised, "COMPLETE")):
        label = v2_labels(rows, now)[("RACH_MUONG", "2026-12-10")]
        value_ok = name != "later_revision_ignored" or label["observed_ec_mS_m"] == 800.0
        out.append({"scenario": name, "detected": label["label_status"] == expect and value_ok,
                    "evidence": f"label_status={label['label_status']}, observed={label['observed_ec_mS_m']}, expected={expect}",
                    "rows": len(rows)})
    return out


def main() -> list[dict]:
    common.utf8_stdout()
    TMP.mkdir(parents=True, exist_ok=True)
    copies = {}
    for relative in ("data/prospective/daily_issue_log.csv", "data/live/ec_live_2026_27.csv",
                     "data/holdout/prospective_2026_27_protocol_v2.json"):
        target = TMP / Path(relative).name
        shutil.copyfile(common.SOURCE / relative, target)
        copies[relative] = common.sha256(target)
    log_copy = TMP / "daily_issue_log.csv"
    base_ok, base_evidence = detected(log_copy)
    results = [{"scenario": "unmodified_copy", "detected": base_ok, "evidence": base_evidence,
                "rows": len(read(log_copy))}]
    results += scenarios(read(log_copy), TMP)
    results += label_scenarios()
    scores = score_issues(log_copy, TMP / "ec_live_2026_27.csv", TMP / "scores.csv",
                          datetime(2026, 11, 30, 12, tzinfo=timezone.utc))
    results.append({"scenario": "score_issues_on_copy", "detected": None,
                    "evidence": f"{len(scores)} scored rows written to tmp/scores.csv", "rows": len(scores)})
    lines = ["# Toàn vẹn kiểm định triển vọng (Task 5)", "",
             "Mọi phép thử chạy trên **bản chép** trong `outputs/data_quality/data_readiness_audit/tmp/` (không commit). Hàm gọi: "
             "`scripts/prospective/run_daily_cycle.verify_log`, `scripts/prospective/score_issues.v2_labels`, `score_issues`.", "",
             "SHA-256 bản chép:", ""]
    lines += [f"- `{k}`: `{v}`" for k, v in copies.items()]
    lines += ["", "| Tình huống | Phát hiện/đúng kỳ vọng | Bằng chứng | Số hàng |", "| --- | --- | --- | --- |"]
    for r in results:
        lines.append(f"| {r['scenario']} | {r['detected']} | {r['evidence']} | {r['rows']} |")
    (common.OUT / "prospective_integrity_table.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    for r in results:
        print(r)
    return results


if __name__ == "__main__":
    main()
