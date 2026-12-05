"""Idempotent PostgreSQL loader for schema meteo_etl on dongthap_gis."""
from __future__ import annotations

from datetime import date
import json
import os
from typing import Sequence

import pandas as pd
import psycopg

from run_webgis import load_local_env
from scripts.etl_meteo.config import METEO_VALUE_COLUMNS, MeteoStation


def connect_pg() -> psycopg.Connection:
    load_local_env()
    return psycopg.connect(
        host=os.getenv("PGHOST", "127.0.0.1"),
        port=os.getenv("PGPORT", "5432"),
        dbname=os.getenv("PGDATABASE", "dongthap_gis"),
        user=os.getenv("PGUSER", "postgres"),
        password=os.getenv("PGPASSWORD") or None,
        connect_timeout=10,
        application_name="meteo_daily_etl",
        options="-c statement_timeout=60000 -c lock_timeout=10000",
    )


def fetch_active_stations(conn: psycopg.Connection) -> list[MeteoStation]:
    rows = conn.execute(
        """
        SELECT station_code, station_name, lat, lon, coordinate_quality, axis_role, onshore_axis_deg
        FROM meteo_etl.meteo_station
        WHERE is_active = true
        ORDER BY station_code
        """
    ).fetchall()
    return [
        MeteoStation(
            station_code=r[0],
            station_name=r[1],
            lat=float(r[2]),
            lon=float(r[3]),
            coordinate_quality=r[4],
            axis_role=r[5],
            onshore_axis_deg=float(r[6]),
        )
        for r in rows
    ]


def start_etl_run(
    conn: psycopg.Connection,
    *,
    run_id: str,
    source_code: str,
    run_mode: str,
    stations_requested: int,
    requested_start: date | None = None,
    requested_end: date | None = None,
) -> None:
    conn.execute(
        """
        INSERT INTO meteo_etl.etl_run (
            run_id, pipeline_name, source_code, run_mode,
            requested_start, requested_end, status, stations_requested
        ) VALUES (%s, 'meteo_daily_etl', %s, %s, %s, %s, 'RUNNING', %s)
        """,
        (run_id, source_code, run_mode, requested_start, requested_end, stations_requested),
    )


def finish_etl_run(
    conn: psycopg.Connection,
    *,
    run_id: str,
    status: str,
    stations_succeeded: int,
    rows_observed_upserted: int = 0,
    rows_forecast_inserted: int = 0,
    rows_features_written: int = 0,
    rows_quarantined: int = 0,
    raw_manifest_path: str | None = None,
    raw_sha256: str | None = None,
    error_summary: dict | None = None,
) -> None:
    conn.execute(
        """
        UPDATE meteo_etl.etl_run
        SET completed_at_utc = now(),
            status = %s,
            stations_succeeded = %s,
            rows_observed_upserted = %s,
            rows_forecast_inserted = %s,
            rows_features_written = %s,
            rows_quarantined = %s,
            raw_manifest_path = %s,
            raw_sha256 = %s,
            error_summary = %s::jsonb
        WHERE run_id = %s
        """,
        (
            status,
            stations_succeeded,
            rows_observed_upserted,
            rows_forecast_inserted,
            rows_features_written,
            rows_quarantined,
            raw_manifest_path,
            raw_sha256,
            json.dumps(error_summary or {}, ensure_ascii=False),
            run_id,
        ),
    )


def upsert_daily_observed(conn: psycopg.Connection, rows: Sequence[dict], run_id: str) -> int:
    if not rows:
        return 0
    cols = [
        "station_code",
        "source_code",
        "obs_date",
        "data_kind",
        *METEO_VALUE_COLUMNS,
        "hourly_coverage_count",
        "quality_flag",
        "available_at_utc",
        "retrieved_at_utc",
        "run_id",
    ]
    placeholders = ", ".join(f"%({c})s" for c in cols)
    update_cols = [
        "data_kind",
        *METEO_VALUE_COLUMNS,
        "hourly_coverage_count",
        "quality_flag",
        "available_at_utc",
        "retrieved_at_utc",
        "run_id",
    ]
    update_sql = ", ".join(f"{c} = EXCLUDED.{c}" for c in update_cols) + ", loaded_at_utc = now()"
    sql = (
        f"INSERT INTO meteo_etl.daily_observed ({', '.join(cols)}) VALUES ({placeholders}) "
        f"ON CONFLICT (station_code, source_code, obs_date) DO UPDATE SET {update_sql}"
    )
    payload = [{**r, "run_id": run_id} for r in rows]
    with conn.cursor() as cur:
        cur.executemany(sql, payload)
    return len(payload)


def insert_forecast_snapshots(conn: psycopg.Connection, rows: Sequence[dict], run_id: str) -> int:
    if not rows:
        return 0
    cols = [
        "station_code",
        "source_code",
        "model_name",
        "issue_date",
        "target_date",
        *METEO_VALUE_COLUMNS,
        "hourly_coverage_count",
        "quality_flag",
        "retrieved_at_utc",
        "run_id",
    ]
    placeholders = ", ".join(f"%({c})s" for c in cols)
    sql = (
        f"INSERT INTO meteo_etl.daily_forecast_snapshot ({', '.join(cols)}) VALUES ({placeholders}) "
        "ON CONFLICT (station_code, source_code, model_name, issue_date, target_date) DO NOTHING "
        "RETURNING forecast_id"
    )
    inserted = 0
    with conn.cursor() as cur:
        for r in rows:
            cur.execute(sql, {**r, "run_id": run_id})
            if cur.fetchone() is not None:
                inserted += 1
    return inserted


def load_best_observed_df(conn: psycopg.Connection) -> pd.DataFrame:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT station_code, source_code, obs_date, precip_sum_mm, et0_sum_mm,
                   onshore_wind_mean_ms, wind_speed_max_ms, msl_pressure_mean_hpa,
                   temp_max_c, vpd_mean_kpa, quality_flag
            FROM meteo_etl.v_daily_observed_best
            ORDER BY station_code, obs_date
            """
        )
        cols = [d.name for d in cur.description]
        data = cur.fetchall()
    return pd.DataFrame(data, columns=cols)


def load_forecasts_df(conn: psycopg.Connection) -> pd.DataFrame:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT station_code, source_code, model_name, issue_date, target_date,
                   precip_sum_mm, temp_max_c, et0_sum_mm, wind_speed_max_ms,
                   onshore_wind_mean_ms, msl_pressure_mean_hpa, quality_flag
            FROM meteo_etl.daily_forecast_snapshot
            WHERE quality_flag IN ('VALID', 'PARTIAL_HOURS')
            ORDER BY station_code, issue_date, target_date
            """
        )
        cols = [d.name for d in cur.description]
        data = cur.fetchall()
    return pd.DataFrame(data, columns=cols)


def upsert_feature_mart(conn: psycopg.Connection, rows: Sequence[dict], run_id: str) -> int:
    if not rows:
        return 0
    cols = [
        "station_code",
        "feature_mode",
        "ref_date",
        "target_date",
        "observed_source_used",
        "precip_sum_1d",
        "precip_sum_3d",
        "precip_sum_7d",
        "precip_sum_14d",
        "precip_sum_30d",
        "dry_spell_days",
        "water_balance_1d",
        "water_balance_7d",
        "water_balance_14d",
        "onshore_wind_mean_3d",
        "onshore_wind_mean_7d",
        "wind_max_3d",
        "msl_anomaly_7d",
        "temp_max_7d_mean",
        "vpd_mean_7d",
        "fc_precip_sum_mm",
        "fc_precip_sum_to_target_mm",
        "fc_temp_max_c",
        "fc_et0_sum_mm",
        "fc_wind_speed_max_ms",
        "fc_onshore_wind_mean_ms",
        "fc_msl_pressure_mean_hpa",
        "doy_sin",
        "doy_cos",
        "is_complete_14d",
        "run_id",
    ]
    placeholders = ", ".join(f"%({c})s" for c in cols)
    update_cols = [c for c in cols if c not in ("station_code", "feature_mode", "ref_date", "target_date")]
    update_sql = ", ".join(f"{c} = EXCLUDED.{c}" for c in update_cols) + ", computed_at_utc = now()"
    sql = (
        f"INSERT INTO meteo_etl.daily_feature_mart ({', '.join(cols)}) VALUES ({placeholders}) "
        f"ON CONFLICT (station_code, feature_mode, ref_date, target_date) DO UPDATE SET {update_sql}"
    )
    payload = [{**r, "run_id": run_id} for r in rows]
    with conn.cursor() as cur:
        cur.executemany(sql, payload)
    return len(payload)


def export_table_df(conn: psycopg.Connection, query: str) -> pd.DataFrame:
    with conn.cursor() as cur:
        cur.execute(query)
        cols = [d.name for d in cur.description]
        data = cur.fetchall()
    return pd.DataFrame(data, columns=cols)
