"""PostgreSQL RLS-enforced reads and audited exports for the salinity warehouse."""
from __future__ import annotations

import math
import os
import psycopg

from backend.database import read_connection
from backend.repositories.dss_storage import StorageDisabled, write_connection

_FIELD_TO_COL = {
    'value_native': 'value_native',
    'value_ec_mS_m_in_ec_unified': 'value_ec_ms_m',
    'value_ec_ms_m': 'value_ec_ms_m',
}


class SalinityWarehouseUnavailable(Exception):
    """PostgreSQL salinity warehouse tables or read connection unavailable."""


def _from_07h(clock: str | None) -> int:
    try:
        hours, minutes = (int(x) for x in (clock or '')[:5].split(':'))
    except ValueError:
        return 24 * 60
    return abs(hours * 60 + minutes - 7 * 60)


def _timed_source(source_dataset: str, clock: str | None) -> str:
    hhmm = (clock or '')[:5]
    return f'{source_dataset} · đo lúc {hhmm}' if hhmm else source_dataset


def salinity_days(
    station_id: str,
    internal: bool,
    allowed_stats: tuple[str, ...],
    statistic: str,
    field: str,
) -> tuple[dict[str, tuple[float, str]], set[str]]:
    """Query dss_reference.salinity_daily_obs under PostgreSQL RLS for the caller's scope."""
    col = _FIELD_TO_COL.get(field)
    if col is None:
        raise ValueError(f'Unsupported salinity field: {field}')
    if not allowed_stats:
        return {}, set()
    scope = 'INTERNAL' if internal else 'PUBLIC'
    try:
        with read_connection() as conn:
            conn.execute("SELECT set_config('webgis.access_scope', %s, true)", (scope,))
            rows = conn.execute(
                f"""
                SELECT obs_date, {col} AS val, observation_time_local, source_dataset, value_note, is_live
                FROM dss_reference.salinity_daily_obs
                WHERE station_id = %s
                  AND statistic = ANY(%s)
                  AND (NOT is_supplement OR parameter = 'salinity')
                  AND {col} IS NOT NULL
                ORDER BY obs_date ASC, is_live ASC, obs_id ASC
                """,
                (station_id, list(allowed_stats)),
            ).fetchall()
            held: set[str] = set()
            if not internal:
                held_rows = conn.execute(
                    "SELECT obs_date FROM dss_reference.salinity_withheld_dates(%s, %s, %s)",
                    (station_id, list(allowed_stats), col),
                ).fetchall()
                held = {r['obs_date'].isoformat() for r in held_rows}
    except (psycopg.Error, RuntimeError, ValueError) as exc:
        raise SalinityWarehouseUnavailable(type(exc).__name__) from exc

    chosen: dict[str, tuple[float, str, int | None, str | None]] = {}
    for row in rows:
        value = row['val']
        if value is None or not math.isfinite(value):
            continue
        day = row['obs_date'].isoformat()
        current = chosen.get(day)
        if statistic in ('daily_max', 'bulletin_max'):
            better = current is None or value > current[0]
        elif statistic == 'app_instant':
            gap = _from_07h(row['observation_time_local'])
            if current is None or gap < current[2]:
                chosen[day] = (value, _timed_source(row['source_dataset'], row['observation_time_local']), gap, row['value_note'])
            continue
        else:
            better = current is None or (not row['is_live'] and row['source_dataset'] < current[1])
        if better:
            chosen[day] = (value, row['source_dataset'], None, row['value_note'])

    return (
        {d: (v[0], f'{v[1]} · {v[3]}' if v[3] else v[1]) for d, v in chosen.items()},
        held - set(chosen),
    )


def rf_daily_map(station_id: str, target_kind: str) -> dict[str, tuple[float, str]]:
    """Return {day_iso: (pred_g_l, model_tag)} from PostgreSQL using best priority & lead."""
    try:
        with read_connection() as conn:
            rows = conn.execute(
                """
                SELECT DISTINCT ON (target_date) target_date, pred_g_l, model_tag
                FROM dss_reference.salinity_daily_forecast
                WHERE station_id = %s AND target_type = %s
                ORDER BY target_date ASC, priority ASC, lead_days ASC
                """,
                (station_id, target_kind),
            ).fetchall()
    except (psycopg.Error, RuntimeError, ValueError) as exc:
        raise SalinityWarehouseUnavailable(type(exc).__name__) from exc
    return {r['target_date'].isoformat(): (r['pred_g_l'], r['model_tag']) for r in rows}


def fes_daily_map(point_code: str) -> dict[str, dict[str, float]]:
    """Return {day_iso: {'tide_max': ..., 'tide_range': ...}} from PostgreSQL."""
    try:
        with read_connection() as conn:
            rows = conn.execute(
                """
                SELECT tide_date, tide_max_cm, tide_range_cm
                FROM dss_reference.tide_daily_fes
                WHERE point_code = %s
                ORDER BY tide_date ASC
                """,
                (point_code,),
            ).fetchall()
    except (psycopg.Error, RuntimeError, ValueError) as exc:
        raise SalinityWarehouseUnavailable(type(exc).__name__) from exc
    return {
        r['tide_date'].isoformat(): {'tide_max': r['tide_max_cm'], 'tide_range': r['tide_range_cm']}
        for r in rows
    }


def audit_access(actor_name: str, action: str, table_name: str, record_id: str) -> bool:
    """Append an EXPORT_CSV / EXPORT_XLSX / READ_INTERNAL record via SECURITY DEFINER."""
    if os.getenv('WEBGIS_RESEARCH_MODE', 'snapshot').lower() != 'postgres':
        return False
    try:
        with write_connection() as conn:
            conn.execute("SELECT set_config('webgis.actor', %s, true)", (actor_name or 'ANONYMOUS',))
            conn.execute("SELECT webgis_security.record_data_access(%s, %s, %s)", (action, table_name, record_id))
        return True
    except (StorageDisabled, psycopg.Error, RuntimeError):
        return False
