"""Full DB / API / WebGIS reconciliation on the acceptance database (owner decision 01/12/2026, section 7).

Every date of the daily series, every policy (STRICT, RESEARCH), every observation type and both label rules
(CORRECTED only for daily_max_2peaks) are requested through the API twice: once from the CSV source and once
from POSTGRES_ACCEPTANCE. The two frames must be identical except for the fields that name the source.
The date lists themselves (daily-dates) must also be identical, so no date exists in one source only.

It also records the SQL-side counts of the acceptance database (rows, MRC, labels, anchors, route decisions).

Environment: ACC_APP_DSN (read-only login role, e.g. acc_app_reader) and ACC_DB_DSN (role allowed to read
the reconciliation views). Output: outputs/acceptance/acceptance_real_20261201/reconciliation_full.json (+ .csv of
differences). Reads only this worktree and the acceptance database.

    .venv\\Scripts\\python.exe scripts/acc/reconcile_full.py
"""
import csv
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts" / "ops"))
import access_guard  # noqa: E402

OUT = ROOT / "outputs" / "acceptance_real_20261201"
TAG = os.environ.get("ACC_RECON_TAG", "")  # e.g. "_real" for the owner database
FRAME = "/api/v1/workspace/simulation/daily-frame"
DATES = "/api/v1/workspace/simulation/daily-dates"
TYPES = ("daily_max_2peaks", "tidal_peak_am", "tidal_peak_pm", "at_07h")
POLICIES = ("STRICT", "RESEARCH")


def strip(body):
    return {k: v for k, v in body.items() if k not in ("data_source", "location_file")}


def first_difference(a, b, path=""):
    if type(a) is not type(b):
        return path or "/"
    if isinstance(a, dict):
        for key in sorted(set(a) | set(b)):
            if key not in a or key not in b:
                return f"{path}/{key}"
            found = first_difference(a[key], b[key], f"{path}/{key}")
            if found:
                return found
        return None
    if isinstance(a, list):
        if len(a) != len(b):
            return f"{path}[len {len(a)} vs {len(b)}]"
        for i, (x, y) in enumerate(zip(a, b)):
            found = first_difference(x, y, f"{path}[{i}]")
            if found:
                return found
        return None
    return None if a == b else path or "/"


def sql_side(dsn):
    import psycopg
    with psycopg.connect(dsn) as conn:
        conn.execute("SET TRANSACTION READ ONLY")

        def rows(sql):
            cur = conn.execute(sql)
            names = [d.name for d in cur.description]
            return [dict(zip(names, r)) for r in cur.fetchall()]
        out = dict(
            database=rows("SELECT current_database() AS db, current_user AS role, inet_server_port() AS port")[0],
            analysis=rows("""SELECT source_kind, count(*) AS n, count(*) FILTER (WHERE data_type='OBSERVED_MRC') AS mrc
                             FROM dss_reference.v_observation_analysis GROUP BY 1 ORDER BY 1"""),
            mrc_duplicate_groups=rows("SELECT count(*) AS n FROM dss_reference.v_observation_analysis_mrc_duplicates")[0]["n"],
            mrc_reconciliation=rows("""SELECT scope, match_status, count(*) AS n FROM dss_reference.v_mrc_reconciliation
                                       GROUP BY 1, 2 ORDER BY 1, 2"""),
            daily_labels=rows("SELECT status, count(*) AS n FROM dss_reference.v_daily_peak_label GROUP BY 1 ORDER BY 1"),
            datasets=rows("SELECT dataset_code, row_count, frozen FROM dss_reference.dataset_version ORDER BY 1"),
            research_anchor_locations=rows(
                """SELECT l.location_id, a.resolved_route_code, a.connectivity_status, a.route_review_status
                   FROM dss_reference.station_river_association a
                   JOIN dss_reference.v_station_location_current_v4 l
                     ON l.location_id = a.location_id AND l.version = a.location_version
                   WHERE l.research_use = 'DAILY_ANCHOR_RESEARCH' ORDER BY 1"""),
            route_decisions=rows("""SELECT decision_id, route_code, projected_chainage_km::text, span_low_km::text,
                                           span_high_km::text, hydraulic_connectivity
                                    FROM dss_reference.station_route_decision ORDER BY 1"""),
            anchor_rows_by_policy=rows("""SELECT policy, count(*) AS n, count(DISTINCT location_id) AS locations
                                          FROM dss_reference.v_daily_anchor_v4 GROUP BY 1 ORDER BY 1"""))
        conn.rollback()
    return out


def safe_sql_side(dsn):
    """SQL-side counts; a connection failure here must not discard the frame comparison."""
    try:
        return sql_side(dsn)
    except Exception as error:  # noqa: BLE001 - recorded in the evidence instead
        return dict(error=f"{type(error).__name__}: {error}")


def main():
    app_dsn, owner_dsn = os.environ.get("ACC_APP_DSN"), os.environ.get("ACC_DB_DSN")
    if not app_dsn or not owner_dsn:
        raise SystemExit("Set ACC_APP_DSN and ACC_DB_DSN")
    access_guard.check_paths([ROOT, OUT])
    keep = {k: v for k, v in os.environ.items()
            if not k.startswith(("WEBGIS_DAILY", "WEBGIS_ACC", "WEBGIS_PEAK", "WEBGIS_STATION_LOCATION", "WEBGIS_ROUTE"))}
    keep.update(WEBGIS_RESEARCH_MODE="snapshot", WEBGIS_ACC_DSN=app_dsn)
    started = time.time()
    with patch.dict(os.environ, keep, clear=True):
        from fastapi.testclient import TestClient
        from backend.main import app
        from backend.services import spatial_simulation as simulation
        simulation.clear_daily_caches()
        client = TestClient(app)

        def get(path, source, **params):
            with patch.dict(os.environ, WEBGIS_DAILY_SOURCE=source):
                response = client.get(path, params=params)
            if response.status_code != 200:
                raise SystemExit(f"{source} {path} {params}: HTTP {response.status_code} {response.text[:300]}")
            return response.json()

        combos = [(p, t, r) for p in POLICIES for t in TYPES
                  for r in (("LEGACY", "CORRECTED") if t == "daily_max_2peaks" else ("LEGACY",))]
        summary, differences, frames = {}, [], 0
        for policy, observation_type, rule in combos:
            params = dict(anchor_policy=policy, observation_type=observation_type, label_rule=rule)
            pg_dates, csv_dates = get(DATES, "POSTGRES_ACCEPTANCE", **params), get(DATES, "CSV", **params)
            key = f"{policy}/{observation_type}/{rule}"
            dates_equal = strip(pg_dates) == strip(csv_dates)
            if not dates_equal:
                differences.append(dict(combination=key, date="(daily-dates)",
                                        first_difference=first_difference(strip(pg_dates), strip(csv_dates))))
            days = sorted(set(pg_dates["items"]) | set(csv_dates["items"]))
            equal_frames = anchored_days = interpolated_segments = 0
            for day in days:
                pg = get(FRAME, "POSTGRES_ACCEPTANCE", date=day, **params)
                cv = get(FRAME, "CSV", date=day, **params)
                frames += 1
                if pg["data_source"]["kind"] != "POSTGRES_ACCEPTANCE" or cv["data_source"]["kind"] != "CSV":
                    raise SystemExit(f"wrong data source on {key} {day}")
                diff = first_difference(strip(pg), strip(cv))
                if diff:
                    differences.append(dict(combination=key, date=day, first_difference=diff))
                else:
                    equal_frames += 1
                anchored_days += pg["n_anchors"] >= 2
                interpolated_segments += sum(s["properties"]["status"] == "INTERPOLATED" for s in pg["strict_segments"])
            summary[key] = dict(days=len(days), dates_equal=dates_equal, equal_frames=equal_frames,
                                days_with_2plus_anchors=anchored_days, interpolated_segments=interpolated_segments)
            print(key, summary[key], flush=True)
    result = dict(checked_at_utc=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                  seconds=round(time.time() - started, 1), frames_compared=frames,
                  differences=len(differences), combinations=summary, sql=safe_sql_side(owner_dsn),
                  rule="frames equal except data_source and location_file; every date of both sources")
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"reconciliation_full{TAG}.json").write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str) + "\n",
                                                  encoding="utf-8")
    with (OUT / f"reconciliation_differences{TAG}.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=["combination", "date", "first_difference"], lineterminator="\n")
        writer.writeheader()
        writer.writerows(differences)
    print(f"frames {frames}, differences {len(differences)}, {result['seconds']} s")
    return 0 if not differences else 1


if __name__ == "__main__":
    sys.exit(main())
