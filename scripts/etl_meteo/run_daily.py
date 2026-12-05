"""CLI orchestrator for daily meteorology ETL (daily, backfill, weekly, features-only)."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sys
import uuid

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.etl_meteo.config import (
    DEFAULT_STATIONS,
    LOCK_FILE,
    STALE_LOCK_HOURS,
    MeteoStation,
)
from scripts.etl_meteo.extract import extract_era5_archive, extract_forecast, iso_utc, probe_server_today_vn, utc_now
from scripts.etl_meteo.load_files import append_run_log, ensure_staging_gitignore, write_curated_table
from scripts.etl_meteo.load_pg import (
    connect_pg,
    export_table_df,
    fetch_active_stations,
    finish_etl_run,
    insert_forecast_snapshots,
    load_best_observed_df,
    load_forecasts_df,
    start_etl_run,
    upsert_daily_observed,
    upsert_feature_mart,
)
from scripts.etl_meteo.transform import aggregate_hourly_payload, build_feature_mart


@contextmanager
def etl_lock(lock_path: Path = LOCK_FILE):
    ensure_staging_gitignore()
    now = utc_now()
    if lock_path.exists():
        try:
            meta = json.loads(lock_path.read_text(encoding="utf-8"))
            started = datetime.fromisoformat(meta["started_at_utc"].replace("Z", "+00:00"))
            age_hours = (now - started).total_seconds() / 3600.0
            if age_hours < STALE_LOCK_HOURS:
                raise RuntimeError(f"Another meteo ETL run is active (lock age {age_hours:.2f}h, pid={meta.get('pid')})")
            lock_path.unlink()
        except (ValueError, KeyError, json.JSONDecodeError):
            age_hours = (now.timestamp() - lock_path.stat().st_mtime) / 3600.0
            if age_hours < STALE_LOCK_HOURS:
                raise RuntimeError("Another meteo ETL run holds .etl.lock")
            lock_path.unlink()

    lock_path.write_text(
        json.dumps({"pid": os.getpid(), "started_at_utc": iso_utc(now)}),
        encoding="utf-8",
    )
    try:
        yield
    finally:
        if lock_path.exists():
            lock_path.unlink()


def _filter_stations(stations: list[MeteoStation], subset_csv: str | None) -> list[MeteoStation]:
    if not subset_csv:
        return stations
    wanted = {s.strip().upper() for s in subset_csv.split(",") if s.strip()}
    selected = [s for s in stations if s.station_code in wanted]
    missing = wanted - {s.station_code for s in selected}
    if missing:
        raise ValueError(f"Unknown station_code(s): {sorted(missing)}")
    return selected


def _transform_items(items: list[dict], mode: str) -> tuple[list[dict], list[dict], int, list[dict]]:
    obs_all: list[dict] = []
    fc_all: list[dict] = []
    quarantined = 0
    warnings: list[dict] = []
    for item in items:
        st: MeteoStation = item["station"]
        res = aggregate_hourly_payload(
            item["payload"],
            station_code=st.station_code,
            onshore_axis_deg=st.onshore_axis_deg,
            retrieved_at_utc=item["retrieved_at_utc"],
            server_today_vn=item["server_today_vn"],
            mode=mode,
        )
        obs_all.extend(res["observed"])
        fc_all.extend(res["forecasts"])
        quarantined += res["quarantined"]
        warnings.extend(res["warnings"])
    return obs_all, fc_all, quarantined, warnings


def _rebuild_features_and_export(conn, run_id: str) -> tuple[int, dict]:
    obs_df = load_best_observed_df(conn)
    fc_df = load_forecasts_df(conn)
    feature_rows = build_feature_mart(obs_df, fc_df)
    written = upsert_feature_mart(conn, feature_rows, run_id)

    best_df = export_table_df(conn, "SELECT * FROM meteo_etl.v_daily_observed_best ORDER BY station_code, obs_date")
    fc_out_df = export_table_df(conn, "SELECT * FROM meteo_etl.daily_forecast_snapshot ORDER BY station_code, issue_date, target_date")
    mart_df = export_table_df(conn, "SELECT * FROM meteo_etl.daily_feature_mart ORDER BY station_code, feature_mode, ref_date, target_date")

    files = {
        "daily_observed": write_curated_table(best_df, "daily_observed"),
        "daily_forecast_snapshots": write_curated_table(fc_out_df, "daily_forecast_snapshots"),
        "daily_feature_mart": write_curated_table(mart_df, "daily_feature_mart"),
    }
    return written, {
        "curated_files": files,
        "curated_rows": {
            "daily_observed": len(best_df),
            "daily_forecast_snapshots": len(fc_out_df),
            "daily_feature_mart": len(mart_df),
        },
    }


def _run_source_stage(
    *,
    conn,
    stations: list[MeteoStation],
    source_code: str,
    run_mode: str,
    dry_run: bool,
    start_date: date | None = None,
    end_date: date | None = None,
) -> dict:
    run_id = str(uuid.uuid4())
    if conn is not None and not dry_run:
        start_etl_run(
            conn,
            run_id=run_id,
            source_code=source_code,
            run_mode=run_mode,
            stations_requested=len(stations),
            requested_start=start_date,
            requested_end=end_date,
        )
        conn.commit()

    try:
        if source_code == "OPENMETEO_FORECAST":
            ext = extract_forecast(stations, run_id)
            obs_rows, fc_rows, quarantined, warnings = _transform_items(ext["items"], "forecast")
        elif source_code == "OPENMETEO_ERA5":
            assert start_date is not None
            ext = extract_era5_archive(stations, run_id, start_date=start_date, end_date=end_date)
            obs_rows, fc_rows, quarantined, warnings = _transform_items(ext["items"], "era5")
        else:
            raise ValueError(f"Unsupported source_code: {source_code}")

        succeeded = ext["manifest"]["stations_succeeded"]
        errors = ext["errors"]
        status = "FAILED" if succeeded == 0 else ("PARTIAL" if errors else "SUCCESS")
        rel_manifest = ext["manifest_path"].relative_to(ROOT).as_posix()

        obs_upserted = 0
        fc_inserted = 0
        features_written = 0
        export_info: dict = {}

        if not dry_run and conn is not None:
            obs_upserted = upsert_daily_observed(conn, obs_rows, run_id)
            fc_inserted = insert_forecast_snapshots(conn, fc_rows, run_id)
            features_written, export_info = _rebuild_features_and_export(conn, run_id)
            finish_etl_run(
                conn,
                run_id=run_id,
                status=status,
                stations_succeeded=succeeded,
                rows_observed_upserted=obs_upserted,
                rows_forecast_inserted=fc_inserted,
                rows_features_written=features_written,
                rows_quarantined=quarantined,
                raw_manifest_path=rel_manifest,
                raw_sha256=ext["manifest_sha256"],
                error_summary={"errors": errors, "qa_warnings": warnings[:50]},
            )
            conn.commit()

        summary = {
            "run_id": run_id,
            "source_code": source_code,
            "run_mode": run_mode,
            "dry_run": dry_run,
            "status": status,
            "stations_requested": len(stations),
            "stations_succeeded": succeeded,
            "transformed_observed_rows": len(obs_rows),
            "transformed_forecast_rows": len(fc_rows),
            "rows_observed_upserted": obs_upserted,
            "rows_forecast_inserted": fc_inserted,
            "rows_features_written": features_written,
            "rows_quarantined": quarantined,
            "raw_manifest_path": rel_manifest,
            "raw_sha256": ext["manifest_sha256"],
            "errors": errors,
            **export_info,
        }
        append_run_log({**summary, "logged_at_utc": iso_utc(utc_now())})
        return summary
    except Exception as exc:
        if not dry_run and conn is not None:
            conn.rollback()
            finish_etl_run(
                conn,
                run_id=run_id,
                status="FAILED",
                stations_succeeded=0,
                error_summary={"fatal": f"{type(exc).__name__}: {exc}"},
            )
            conn.commit()
        raise


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run Daily Meteorology ETL pipeline.")
    parser.add_argument(
        "--mode",
        choices=["daily", "backfill", "weekly", "features-only"],
        default="daily",
        help="Pipeline execution mode.",
    )
    parser.add_argument("--start", type=date.fromisoformat, help="Backfill start date (YYYY-MM-DD).")
    parser.add_argument("--end", type=date.fromisoformat, help="Backfill end date (YYYY-MM-DD).")
    parser.add_argument("--stations", help="Comma-separated station_code subset (optional).")
    parser.add_argument("--dry-run", action="store_true", help="Extract & transform only; do not write PostgreSQL.")
    args = parser.parse_args(argv)

    if args.mode == "backfill" and args.start is None:
        parser.error("--start YYYY-MM-DD is required when --mode backfill")

    with etl_lock():
        if args.dry_run:
            stations = _filter_stations(list(DEFAULT_STATIONS), args.stations)
            conn = None
        else:
            conn = connect_pg()
            stations = _filter_stations(fetch_active_stations(conn), args.stations)

        try:
            results: list[dict] = []
            if args.mode == "daily":
                results.append(
                    _run_source_stage(
                        conn=conn,
                        stations=stations,
                        source_code="OPENMETEO_FORECAST",
                        run_mode="DAILY_INCREMENTAL",
                        dry_run=args.dry_run,
                    )
                )
            elif args.mode == "backfill":
                results.append(
                    _run_source_stage(
                        conn=conn,
                        stations=stations,
                        source_code="OPENMETEO_ERA5",
                        run_mode="BACKFILL",
                        dry_run=args.dry_run,
                        start_date=args.start,
                        end_date=args.end,
                    )
                )
            elif args.mode == "weekly":
                srv_today = probe_server_today_vn()
                win_start = srv_today - timedelta(days=21)
                results.append(
                    _run_source_stage(
                        conn=conn,
                        stations=stations,
                        source_code="OPENMETEO_ERA5",
                        run_mode="DAILY_INCREMENTAL",
                        dry_run=args.dry_run,
                        start_date=win_start,
                        end_date=None,
                    )
                )
                results.append(
                    _run_source_stage(
                        conn=conn,
                        stations=stations,
                        source_code="OPENMETEO_FORECAST",
                        run_mode="DAILY_INCREMENTAL",
                        dry_run=args.dry_run,
                    )
                )
            elif args.mode == "features-only":
                if args.dry_run or conn is None:
                    raise ValueError("--mode features-only cannot be combined with --dry-run")
                run_id = str(uuid.uuid4())
                start_etl_run(
                    conn,
                    run_id=run_id,
                    source_code="FEATURE_BUILD",
                    run_mode="REBUILD_FEATURES",
                    stations_requested=len(stations),
                )
                conn.commit()
                written, export_info = _rebuild_features_and_export(conn, run_id)
                finish_etl_run(
                    conn,
                    run_id=run_id,
                    status="SUCCESS",
                    stations_succeeded=len(stations),
                    rows_features_written=written,
                )
                conn.commit()
                summary = {
                    "run_id": run_id,
                    "source_code": "FEATURE_BUILD",
                    "run_mode": "REBUILD_FEATURES",
                    "status": "SUCCESS",
                    "rows_features_written": written,
                    **export_info,
                }
                append_run_log({**summary, "logged_at_utc": iso_utc(utc_now())})
                results.append(summary)

            print(json.dumps(results, ensure_ascii=False, indent=2, default=str))
            return 1 if any(r.get("status") == "FAILED" for r in results) else 0
        finally:
            if conn is not None:
                conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
