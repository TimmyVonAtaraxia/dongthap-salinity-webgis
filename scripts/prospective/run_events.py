"""Run events of the scheduled daily cycle (INC-20261201-SCHEDULER-01).

The PowerShell wrapper (run_cycle.ps1) and the cycle (run_daily_cycle.py) append one JSON object per line to
data/prospective/runs/events.jsonl, flushed at once, so the record survives an abrupt end of either process.

Events: START, CHILD_STARTED and END from the wrapper; STAGE from the cycle; STALE_RUN written by this module.

Status of a run:
  COMPLETED    END with exit code 0
  FAILED       END with a non-zero exit code
  INTERRUPTED  START without END, and either a later run has started or more than MAX_RUN_HOURS have passed
               (the task's ExecutionTimeLimit is 1 hour, so the wrapper cannot still be running)
  RUNNING      START without END, younger than MAX_RUN_HOURS and no later run
  UNKNOWN      events without a START (for example a line written before this logging existed)

    python -I -u scripts/prospective/run_events.py --events data/prospective/runs/events.jsonl --mark-stale RUN_ID
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

MAX_RUN_HOURS = 1.5


def parse_time(text):
    return datetime.fromisoformat(str(text).replace("Z", "+00:00"))


def append_event(path, record):
    """Append one JSON line and push it to disk before returning."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n"
    with path.open("a", encoding="utf-8", newline="\n") as stream:
        stream.write(line)
        stream.flush()
        os.fsync(stream.fileno())


def read_events(path):
    path = Path(path)
    if not path.exists():
        return []
    events = []
    with path.open(encoding="utf-8-sig") as stream:
        for number, line in enumerate(stream, 1):
            line = line.strip()
            if not line:
                continue
            try:
                events.append(json.loads(line))
            except ValueError:
                events.append({"event": "UNREADABLE_LINE", "line_number": number})
    return events


def classify(events, now_utc=None):
    """{run_id: {status, start, end, stages, ...}} from the event list."""
    now_utc = now_utc or datetime.now(timezone.utc)
    runs = {}
    for event in events:
        run_id = event.get("run_id")
        if not run_id:
            continue
        run = runs.setdefault(run_id, dict(run_id=run_id, start=None, end=None, stages=[], child_started=None,
                                           stale_marked=False))
        kind = event.get("event")
        if kind == "START":
            run["start"] = event
        elif kind == "END":
            run["end"] = event
        elif kind == "CHILD_STARTED":
            run["child_started"] = event
        elif kind == "STAGE":
            run["stages"].append(event.get("stage"))
        elif kind == "STALE_RUN":
            run["stale_marked"] = True
    starts = sorted((parse_time(r["start"]["at_utc"]), rid) for rid, r in runs.items() if r["start"])
    for run_id, run in runs.items():
        if run["start"] is None:
            run["status"] = "UNKNOWN"
            continue
        if run["end"] is not None:
            code = run["end"].get("exit_code")
            run["status"] = "COMPLETED" if code == 0 else "FAILED"
            continue
        started = parse_time(run["start"]["at_utc"])
        later = any(t > started and rid != run_id for t, rid in starts)
        old = now_utc - started > timedelta(hours=MAX_RUN_HOURS)
        run["status"] = "INTERRUPTED" if (later or old) else "RUNNING"
    return runs


def mark_stale(path, current_run_id, now_utc=None):
    """Append a STALE_RUN event for every INTERRUPTED run that has none yet; return the marked run ids."""
    now_utc = now_utc or datetime.now(timezone.utc)
    marked = []
    for run_id, run in classify(read_events(path), now_utc).items():
        if run_id == current_run_id or run["status"] != "INTERRUPTED" or run["stale_marked"]:
            continue
        append_event(path, dict(event="STALE_RUN", run_id=run_id, status="INTERRUPTED",
                                detected_by_run_id=current_run_id, at_utc=now_utc.isoformat(timespec="seconds"),
                                last_stage=run["stages"][-1] if run["stages"] else None,
                                stages_reached=run["stages"],
                                note="START without END: the wrapper ended before writing END; stages show how far "
                                     "the cycle got"))
        marked.append(run_id)
    return marked


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--events", required=True)
    parser.add_argument("--mark-stale", metavar="CURRENT_RUN_ID")
    parser.add_argument("--summary", action="store_true")
    args = parser.parse_args(argv)
    if args.mark_stale:
        print(json.dumps({"stale_marked": mark_stale(args.events, args.mark_stale)}))
    if args.summary:
        runs = classify(read_events(args.events))
        for run_id, run in sorted(runs.items()):
            print(run_id, run["status"], (run["stages"] or ["-"])[-1])
    return 0


if __name__ == "__main__":
    sys.exit(main())
