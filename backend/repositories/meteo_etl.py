"""Read-only queries for the daily meteorology ETL schema (meteo_etl)."""
from __future__ import annotations

from datetime import date, datetime
import math
from uuid import UUID

import psycopg

from backend.database import read_connection


class MeteoEtlUnavailableError(Exception):
    """Schema meteo_etl or PostgreSQL read connection is unavailable."""


class MeteoStationNotFoundError(Exception):
    """Requested meteo_etl station_code does not exist or is inactive."""


AUDITED_VARIABLES: tuple[tuple[str, str, str], ...] = (
    ('wind_speed_max_ms', 'Gió lớn nhất ngày', 'm/s'),
    ('wind_speed_mean_ms', 'Tốc độ gió TB ngày', 'm/s'),
    ('onshore_wind_mean_ms', 'Gió vào bờ TB ngày', 'm/s'),
    ('msl_pressure_mean_hpa', 'Khí áp mực biển TB', 'hPa'),
    ('precip_sum_mm', 'Tổng lượng mưa ngày', 'mm'),
    ('temp_mean_c', 'Nhiệt độ TB ngày', '°C'),
)

_OBSERVED_COLUMNS = (
    'obs_date', 'source_code', 'data_kind', 'precip_sum_mm', 'temp_mean_c',
    'temp_max_c', 'temp_min_c', 'rh_mean_pct', 'et0_sum_mm',
    'shortwave_rad_mj_m2', 'msl_pressure_mean_hpa', 'msl_pressure_min_hpa',
    'wind_speed_mean_ms', 'wind_speed_max_ms', 'wind_gust_max_ms',
    'wind_dir_dominant_deg', 'onshore_wind_mean_ms', 'vpd_mean_kpa',
    'hourly_coverage_count', 'quality_flag', 'available_at_utc', 'retrieved_at_utc',
)

_FORECAST_COLUMNS = (
    'issue_date', 'target_date', 'lead_days', 'model_name', 'precip_sum_mm',
    'temp_mean_c', 'temp_max_c', 'temp_min_c', 'rh_mean_pct', 'et0_sum_mm',
    'msl_pressure_mean_hpa', 'wind_speed_mean_ms', 'wind_speed_max_ms',
    'wind_dir_dominant_deg', 'onshore_wind_mean_ms', 'hourly_coverage_count',
    'quality_flag', 'retrieved_at_utc',
)

_FEATURE_COLUMNS = (
    'ref_date', 'target_date', 'observed_source_used', 'precip_sum_1d',
    'precip_sum_3d', 'precip_sum_7d', 'precip_sum_14d', 'precip_sum_30d',
    'dry_spell_days', 'water_balance_1d', 'water_balance_7d', 'water_balance_14d',
    'onshore_wind_mean_3d', 'onshore_wind_mean_7d', 'wind_max_3d',
    'msl_anomaly_7d', 'temp_max_7d_mean', 'vpd_mean_7d', 'is_complete_14d',
    'computed_at_utc',
)


def _clean_value(value):
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    return value


def _serialize_row(row: dict | None) -> dict | None:
    if row is None:
        return None
    return {key: _clean_value(val) for key, val in row.items()}


def compute_paired_metrics(
    pairs: list[dict],
    variables: tuple[tuple[str, str, str], ...] = AUDITED_VARIABLES,
) -> list[dict]:
    """Compute paired bias (compare - era5), MAE, and RMSE per variable."""
    results: list[dict] = []
    for var_name, label, unit in variables:
        era5_vals: list[float] = []
        cmp_vals: list[float] = []
        diffs: list[float] = []
        for row in pairs:
            ref = _clean_value(row.get(f'era5_{var_name}'))
            cmp_val = _clean_value(row.get(f'cmp_{var_name}'))
            if ref is None or cmp_val is None:
                continue
            ref_f = float(ref)
            cmp_f = float(cmp_val)
            era5_vals.append(ref_f)
            cmp_vals.append(cmp_f)
            diffs.append(cmp_f - ref_f)

        n = len(diffs)
        if n == 0:
            results.append({
                'variable': var_name,
                'label': label,
                'unit': unit,
                'n': 0,
                'mean_era5': None,
                'mean_compare': None,
                'bias': None,
                'mae': None,
                'rmse': None,
            })
        else:
            results.append({
                'variable': var_name,
                'label': label,
                'unit': unit,
                'n': n,
                'mean_era5': round(sum(era5_vals) / n, 4),
                'mean_compare': round(sum(cmp_vals) / n, 4),
                'bias': round(sum(diffs) / n, 4),
                'mae': round(sum(abs(d) for d in diffs) / n, 4),
                'rmse': round(math.sqrt(sum(d * d for d in diffs) / n), 4),
            })
    return results


def _run_read(query_fn):
    try:
        with read_connection() as conn:
            return query_fn(conn)
    except MeteoStationNotFoundError:
        raise
    except (psycopg.Error, RuntimeError, ValueError) as exc:
        raise MeteoEtlUnavailableError(
            'Không đọc được schema meteo_etl trong cơ sở dữ liệu PostgreSQL.'
        ) from exc


def freshness_summary() -> dict:
    """Return 9-station freshness status, table row counts, and recent ETL runs."""
    def _query(conn):
        stations = conn.execute(
            """
            SELECT f.station_code, f.station_name, s.axis_role, s.coordinate_quality,
                   s.lat, s.lon, s.onshore_axis_deg, s.measurement_site_code,
                   f.latest_obs_date, f.era5_latest_date, f.days_last_30,
                   f.missing_days_last_30, f.latest_issue_date,
                   f.last_run_status, f.last_run_started_at_utc
            FROM meteo_etl.v_etl_freshness f
            JOIN meteo_etl.meteo_station s ON s.station_code = f.station_code
            ORDER BY f.station_code
            """
        ).fetchall()

        observed_sources = conn.execute(
            """
            SELECT source_code, count(*)::int AS row_count,
                   min(obs_date) AS min_date, max(obs_date) AS max_date
            FROM meteo_etl.daily_observed
            GROUP BY source_code
            ORDER BY source_code
            """
        ).fetchall()

        fc_summary = conn.execute(
            """
            SELECT count(*)::int AS row_count,
                   min(issue_date) AS min_issue_date,
                   max(issue_date) AS max_issue_date,
                   max(target_date) AS max_target_date
            FROM meteo_etl.daily_forecast_snapshot
            """
        ).fetchone()

        mart_count = conn.execute(
            'SELECT count(*)::int AS row_count FROM meteo_etl.daily_feature_mart'
        ).fetchone()

        recent_runs = conn.execute(
            """
            SELECT run_id, source_code, run_mode, requested_start, requested_end,
                   started_at_utc, completed_at_utc, status,
                   stations_requested, stations_succeeded,
                   rows_observed_upserted, rows_forecast_inserted,
                   rows_features_written, rows_quarantined
            FROM meteo_etl.etl_run
            ORDER BY started_at_utc DESC
            LIMIT 10
            """
        ).fetchall()

        total_observed = sum(row['row_count'] for row in observed_sources)
        return {
            'schema': 'meteo_etl',
            'station_count': len(stations),
            'stations': [_serialize_row(row) for row in stations],
            'counts': {
                'stations': len(stations),
                'daily_observed': total_observed,
                'daily_forecast_snapshot': fc_summary['row_count'] if fc_summary else 0,
                'daily_feature_mart': mart_count['row_count'] if mart_count else 0,
            },
            'observed_sources': [_serialize_row(row) for row in observed_sources],
            'forecast_summary': _serialize_row(fc_summary),
            'recent_runs': [_serialize_row(row) for row in recent_runs],
        }

    return _run_read(_query)


def station_daily(station_code: str, days: int = 30) -> dict:
    """Return observed history, latest forecast snapshot, and latest ML features for one station."""
    def _query(conn):
        station = conn.execute(
            """
            SELECT station_code, station_name, lat, lon, coordinate_quality,
                   coordinate_source, axis_role, onshore_axis_deg, measurement_site_code
            FROM meteo_etl.meteo_station
            WHERE station_code = %s AND is_active
            """,
            (station_code,),
        ).fetchone()
        if station is None:
            raise MeteoStationNotFoundError(f'Không tìm thấy trạm khí tượng {station_code}.')

        obs_cols = ', '.join(_OBSERVED_COLUMNS)
        observed = conn.execute(
            f"""
            SELECT {obs_cols}
            FROM meteo_etl.v_daily_observed_best
            WHERE station_code = %s
            ORDER BY obs_date DESC
            LIMIT %s
            """,
            (station_code, days),
        ).fetchall()

        latest_issue = conn.execute(
            """
            SELECT max(issue_date) AS issue_date
            FROM meteo_etl.daily_forecast_snapshot
            WHERE station_code = %s
            """,
            (station_code,),
        ).fetchone()
        issue_date = latest_issue['issue_date'] if latest_issue else None

        forecast = []
        if issue_date is not None:
            fc_cols = ', '.join(_FORECAST_COLUMNS)
            forecast = conn.execute(
                f"""
                SELECT {fc_cols}
                FROM meteo_etl.daily_forecast_snapshot
                WHERE station_code = %s AND issue_date = %s
                ORDER BY target_date ASC
                """,
                (station_code, issue_date),
            ).fetchall()

        feat_cols = ', '.join(_FEATURE_COLUMNS)
        latest_features = conn.execute(
            f"""
            SELECT {feat_cols}
            FROM meteo_etl.daily_feature_mart
            WHERE station_code = %s AND feature_mode = 'OBSERVED_HISTORY'
            ORDER BY ref_date DESC
            LIMIT 1
            """,
            (station_code,),
        ).fetchone()

        return {
            'station': _serialize_row(station),
            'days': days,
            'observed': [_serialize_row(row) for row in observed],
            'forecast_issue_date': _clean_value(issue_date),
            'forecast': [_serialize_row(row) for row in forecast],
            'latest_features': _serialize_row(latest_features),
        }

    return _run_read(_query)


def bias_audit(station_code: str | None = None) -> dict:
    """Measure paired bias/MAE/RMSE between Open-Meteo (past_days & forecast snapshots) and ERA5."""
    var_selects_obs = ', '.join(
        f'a.{col} AS era5_{col}, b.{col} AS cmp_{col}' for col, _, _ in AUDITED_VARIABLES
    )
    var_selects_fc = ', '.join(
        f'a.{col} AS era5_{col}, f.{col} AS cmp_{col}' for col, _, _ in AUDITED_VARIABLES
    )

    def _query(conn):
        if station_code is not None:
            exists = conn.execute(
                'SELECT 1 FROM meteo_etl.meteo_station WHERE station_code = %s AND is_active',
                (station_code,),
            ).fetchone()
            if exists is None:
                raise MeteoStationNotFoundError(f'Không tìm thấy trạm khí tượng {station_code}.')

        station_filter_obs = 'AND station_code = %s' if station_code else ''
        station_params = (station_code,) if station_code else ()

        era5_window = conn.execute(
            f"""
            SELECT count(*)::int AS row_count, min(obs_date) AS min_date, max(obs_date) AS max_date
            FROM meteo_etl.daily_observed
            WHERE source_code = 'OPENMETEO_ERA5' {station_filter_obs}
            """,
            station_params,
        ).fetchone()

        past_window = conn.execute(
            f"""
            SELECT count(*)::int AS row_count, min(obs_date) AS min_date, max(obs_date) AS max_date
            FROM meteo_etl.daily_observed
            WHERE source_code = 'OPENMETEO_FORECAST_PAST' {station_filter_obs}
            """,
            station_params,
        ).fetchone()

        snap_window = conn.execute(
            f"""
            SELECT count(*)::int AS row_count, min(target_date) AS min_date, max(target_date) AS max_date
            FROM meteo_etl.daily_forecast_snapshot
            WHERE 1=1 {station_filter_obs}
            """,
            station_params,
        ).fetchone()

        join_filter = 'AND a.station_code = %s' if station_code else ''

        past_pairs = conn.execute(
            f"""
            SELECT a.station_code, a.obs_date, {var_selects_obs}
            FROM meteo_etl.daily_observed a
            JOIN meteo_etl.daily_observed b
              ON a.station_code = b.station_code AND a.obs_date = b.obs_date
            WHERE a.source_code = 'OPENMETEO_ERA5'
              AND b.source_code = 'OPENMETEO_FORECAST_PAST'
              AND a.quality_flag IN ('VALID', 'PARTIAL_HOURS')
              AND b.quality_flag IN ('VALID', 'PARTIAL_HOURS')
              {join_filter}
            """,
            station_params,
        ).fetchall()

        snap_pairs = conn.execute(
            f"""
            SELECT a.station_code, a.obs_date, f.issue_date, f.lead_days, {var_selects_fc}
            FROM meteo_etl.daily_observed a
            JOIN meteo_etl.daily_forecast_snapshot f
              ON a.station_code = f.station_code AND a.obs_date = f.target_date
            WHERE a.source_code = 'OPENMETEO_ERA5'
              AND a.quality_flag IN ('VALID', 'PARTIAL_HOURS')
              AND f.quality_flag IN ('VALID', 'PARTIAL_HOURS')
              {join_filter}
            """,
            station_params,
        ).fetchall()

        return {
            'station_code': station_code,
            'windows': {
                'era5': _serialize_row(era5_window),
                'openmeteo_past_days': _serialize_row(past_window),
                'openmeteo_forecast_snapshot': _serialize_row(snap_window),
            },
            'past_days_vs_era5': {
                'paired_rows': len(past_pairs),
                'metrics': compute_paired_metrics(past_pairs),
            },
            'forecast_snapshot_vs_era5': {
                'paired_rows': len(snap_pairs),
                'metrics': compute_paired_metrics(snap_pairs),
            },
        }

    return _run_read(_query)


def daily_window_for_map(
    station_codes: tuple[str, ...] | list[str],
    start_date: date,
    end_date: date,
) -> dict[str, dict[str, dict]]:
    """Return daily meteorology rows keyed by station_code and ISO date for map overlays."""
    codes = [str(code) for code in station_codes if code]
    if not codes:
        return {}

    def _query(conn):
        fc_rows = conn.execute(
            """
            SELECT DISTINCT ON (station_code, target_date)
                   station_code,
                   target_date AS day,
                   'OPENMETEO_FORECAST_SNAPSHOT'::text AS source_code,
                   issue_date,
                   precip_sum_mm,
                   temp_mean_c,
                   temp_max_c,
                   temp_min_c,
                   rh_mean_pct,
                   et0_sum_mm,
                   msl_pressure_mean_hpa,
                   wind_speed_mean_ms,
                   wind_speed_max_ms,
                   wind_dir_dominant_deg,
                   wind_u_mean_ms,
                   wind_v_mean_ms,
                   onshore_wind_mean_ms
            FROM meteo_etl.daily_forecast_snapshot
            WHERE station_code = ANY(%s)
              AND target_date BETWEEN %s AND %s
              AND quality_flag IN ('VALID', 'PARTIAL_HOURS')
            ORDER BY station_code, target_date, issue_date DESC, forecast_id DESC
            """,
            (codes, start_date, end_date),
        ).fetchall()

        obs_rows = conn.execute(
            """
            SELECT station_code,
                   obs_date AS day,
                   source_code,
                   NULL::date AS issue_date,
                   precip_sum_mm,
                   temp_mean_c,
                   temp_max_c,
                   temp_min_c,
                   rh_mean_pct,
                   et0_sum_mm,
                   msl_pressure_mean_hpa,
                   wind_speed_mean_ms,
                   wind_speed_max_ms,
                   wind_dir_dominant_deg,
                   wind_u_mean_ms,
                   wind_v_mean_ms,
                   onshore_wind_mean_ms
            FROM meteo_etl.v_daily_observed_best
            WHERE station_code = ANY(%s)
              AND obs_date BETWEEN %s AND %s
            ORDER BY station_code, obs_date
            """,
            (codes, start_date, end_date),
        ).fetchall()

        out: dict[str, dict[str, dict]] = {}
        for row in (*fc_rows, *obs_rows):
            clean = _serialize_row(row)
            if not clean:
                continue
            station_map = out.setdefault(clean['station_code'], {})
            station_map[clean['day']] = clean
        return out

    return _run_read(_query)


def map_day_stations(target_day: date) -> list[dict]:
    """Return one merged daily meteorology row per active station (observed > forecast snapshot)."""
    def _query(conn):
        rows = conn.execute(
            """
            SELECT s.station_code,
                   s.station_name,
                   s.lat,
                   s.lon,
                   s.axis_role,
                   s.coordinate_quality,
                   CASE
                     WHEN obs.station_code IS NOT NULL THEN obs.source_code
                     WHEN fc.station_code IS NOT NULL THEN 'OPENMETEO_FORECAST_SNAPSHOT'
                     ELSE NULL
                   END AS source_code,
                   CASE
                     WHEN obs.station_code IS NOT NULL THEN NULL::date
                     ELSE fc.issue_date
                   END AS issue_date,
                   COALESCE(obs.precip_sum_mm, fc.precip_sum_mm) AS precip_sum_mm,
                   COALESCE(obs.temp_mean_c, fc.temp_mean_c) AS temp_mean_c,
                   COALESCE(obs.temp_max_c, fc.temp_max_c) AS temp_max_c,
                   COALESCE(obs.temp_min_c, fc.temp_min_c) AS temp_min_c,
                   COALESCE(obs.msl_pressure_mean_hpa, fc.msl_pressure_mean_hpa) AS msl_pressure_mean_hpa,
                   COALESCE(obs.wind_speed_mean_ms, fc.wind_speed_mean_ms) AS wind_speed_mean_ms,
                   COALESCE(obs.wind_speed_max_ms, fc.wind_speed_max_ms) AS wind_speed_max_ms,
                   COALESCE(obs.wind_dir_dominant_deg, fc.wind_dir_dominant_deg) AS wind_dir_dominant_deg,
                   COALESCE(obs.wind_u_mean_ms, fc.wind_u_mean_ms) AS wind_u_mean_ms,
                   COALESCE(obs.wind_v_mean_ms, fc.wind_v_mean_ms) AS wind_v_mean_ms,
                   COALESCE(obs.onshore_wind_mean_ms, fc.onshore_wind_mean_ms) AS onshore_wind_mean_ms
            FROM meteo_etl.meteo_station s
            LEFT JOIN meteo_etl.v_daily_observed_best obs
              ON obs.station_code = s.station_code AND obs.obs_date = %s
            LEFT JOIN LATERAL (
                SELECT f.station_code,
                       f.issue_date,
                       f.precip_sum_mm,
                       f.temp_mean_c,
                       f.temp_max_c,
                       f.temp_min_c,
                       f.msl_pressure_mean_hpa,
                       f.wind_speed_mean_ms,
                       f.wind_speed_max_ms,
                       f.wind_dir_dominant_deg,
                       f.wind_u_mean_ms,
                       f.wind_v_mean_ms,
                       f.onshore_wind_mean_ms
                FROM meteo_etl.daily_forecast_snapshot f
                WHERE f.station_code = s.station_code
                  AND f.target_date = %s
                  AND f.quality_flag IN ('VALID', 'PARTIAL_HOURS')
                ORDER BY f.issue_date DESC, f.forecast_id DESC
                LIMIT 1
            ) fc ON true
            WHERE s.is_active
            ORDER BY s.station_code
            """,
            (target_day, target_day),
        ).fetchall()
        return [_serialize_row(r) for r in rows]

    return _run_read(_query)


def station_continuous_aggregated(
    station_code: str,
    start_date: date,
    end_date: date,
    resolution: str = 'day',
) -> list[dict]:
    """Generate a continuous date spine and aggregate daily meteorology via PostgreSQL DATE_TRUNC.

    Returns both Avg and Max metrics per day/week/month bucket without fabricating missing days.
    """
    if resolution not in ('day', 'week', 'month'):
        raise ValueError(f'Unsupported resolution: {resolution!r}')

    def _query(conn):
        rows = conn.execute(
            """
            WITH spine AS (
                SELECT gs::date AS d
                FROM generate_series(%s::date, %s::date, interval '1 day') AS gs
            ),
            fc AS (
                SELECT DISTINCT ON (target_date)
                       target_date AS d,
                       'OPENMETEO_FORECAST_SNAPSHOT'::text AS source_code,
                       precip_sum_mm,
                       temp_mean_c,
                       temp_max_c,
                       rh_mean_pct,
                       et0_sum_mm,
                       msl_pressure_mean_hpa,
                       wind_speed_mean_ms,
                       wind_speed_max_ms,
                       wind_dir_dominant_deg,
                       onshore_wind_mean_ms
                FROM meteo_etl.daily_forecast_snapshot
                WHERE station_code = %s
                  AND target_date BETWEEN %s AND %s
                  AND quality_flag IN ('VALID', 'PARTIAL_HOURS')
                ORDER BY target_date, issue_date DESC, forecast_id DESC
            ),
            daily AS (
                SELECT s.d,
                       COALESCE(o.source_code, fc.source_code) AS source_code,
                       COALESCE(o.precip_sum_mm, fc.precip_sum_mm) AS precip_sum_mm,
                       COALESCE(o.temp_mean_c, fc.temp_mean_c) AS temp_mean_c,
                       COALESCE(o.temp_max_c, fc.temp_max_c, o.temp_mean_c, fc.temp_mean_c) AS temp_max_c,
                       COALESCE(o.rh_mean_pct, fc.rh_mean_pct) AS rh_mean_pct,
                       COALESCE(o.et0_sum_mm, fc.et0_sum_mm) AS et0_sum_mm,
                       COALESCE(o.msl_pressure_mean_hpa, fc.msl_pressure_mean_hpa) AS msl_pressure_mean_hpa,
                       COALESCE(o.wind_speed_mean_ms, fc.wind_speed_mean_ms) AS wind_speed_mean_ms,
                       COALESCE(o.wind_speed_max_ms, fc.wind_speed_max_ms, o.wind_speed_mean_ms, fc.wind_speed_mean_ms) AS wind_speed_max_ms,
                       COALESCE(o.wind_dir_dominant_deg, fc.wind_dir_dominant_deg) AS wind_dir_dominant_deg,
                       COALESCE(o.onshore_wind_mean_ms, fc.onshore_wind_mean_ms) AS onshore_wind_mean_ms
                FROM spine s
                LEFT JOIN meteo_etl.v_daily_observed_best o
                  ON o.station_code = %s AND o.obs_date = s.d
                LEFT JOIN fc
                  ON fc.d = s.d
            ),
            bucketed AS (
                SELECT DATE_TRUNC(%s, d)::date AS bucket_date,
                       source_code,
                       precip_sum_mm,
                       temp_mean_c,
                       temp_max_c,
                       rh_mean_pct,
                       et0_sum_mm,
                       msl_pressure_mean_hpa,
                       wind_speed_mean_ms,
                       wind_speed_max_ms,
                       wind_dir_dominant_deg,
                       onshore_wind_mean_ms
                FROM daily
            )
            SELECT bucket_date,
                   count(*)::int AS total_days,
                   count(source_code)::int AS meteo_days,
                   string_agg(DISTINCT source_code, '+') AS meteo_source_flag,
                   avg(precip_sum_mm) AS precip_avg_mm,
                   max(precip_sum_mm) AS precip_max_mm,
                   sum(precip_sum_mm) AS precip_total_mm,
                   avg(temp_mean_c) AS temp_avg_c,
                   max(temp_max_c) AS temp_max_c,
                   avg(rh_mean_pct) AS rh_avg_pct,
                   max(rh_mean_pct) AS rh_max_pct,
                   avg(et0_sum_mm) AS et0_avg_mm,
                   max(et0_sum_mm) AS et0_max_mm,
                   sum(et0_sum_mm) AS et0_total_mm,
                   avg(wind_speed_mean_ms) AS wind_speed_avg_ms,
                   max(wind_speed_max_ms) AS wind_speed_max_ms,
                   avg(wind_dir_dominant_deg) AS wind_dir_deg,
                   avg(onshore_wind_mean_ms) AS onshore_wind_avg_ms,
                   max(onshore_wind_mean_ms) AS onshore_wind_max_ms,
                   avg(msl_pressure_mean_hpa) AS msl_avg_hpa,
                   max(msl_pressure_mean_hpa) AS msl_max_hpa
            FROM bucketed
            GROUP BY bucket_date
            ORDER BY bucket_date ASC
            """,
            (start_date, end_date, station_code, start_date, end_date, station_code, resolution),
        ).fetchall()
        return [_serialize_row(r) for r in rows]

    return _run_read(_query)
