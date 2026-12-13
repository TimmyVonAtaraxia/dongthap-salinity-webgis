"""PostgreSQL RLS reads of dss_reference.gate_bulletin_* (field-side gate bulletin store, sql/55)."""
from __future__ import annotations

import psycopg

from backend.database import read_connection

_POINT = 'point_name, section, project, match_status, first_date, last_date, readings, salinity_readings, point_key'
_READING = ('report_id, observed_date, section, project, point_name, point_key, water_level_m, gate_status, level_text, range_min_m, '
            'range_max_m, change_m, change_text, salinity_gate_g_l, salinity_200m_g_l, salinity_columns, rain_mm, source_url, source_file')
_OPERATION = 'report_id, operation_date, area, gate_name, point_key, action, planned, sentence, source_url'


class GateBulletinUnavailable(Exception):
    """Tables of sql/55 missing, not loaded, or the read connection failed."""


def _iso(row, *keys):
    for key in keys:
        if row.get(key) is not None:
            row[key] = row[key].isoformat()
    return row


def for_gate(gate_id: str, extra_keys: list[str], days: int, internal: bool) -> dict:
    scope = 'INTERNAL' if internal else 'PUBLIC'
    try:
        with read_connection() as conn:
            conn.execute("SELECT set_config('webgis.access_scope', %s, true)", (scope,))
            points = [dict(r) for r in conn.execute(
                f'SELECT {_POINT} FROM dss_reference.gate_bulletin_point WHERE %s = ANY(gate_ids) ORDER BY point_key', (gate_id,)).fetchall()]
            keys = [p['point_key'] for p in points]
            readings = [dict(r) for r in conn.execute(
                f'SELECT {_READING} FROM dss_reference.gate_bulletin_reading WHERE point_key = ANY(%s) '
                'ORDER BY observed_date DESC, point_key LIMIT %s', (keys, days)).fetchall()]
            total_readings = conn.execute('SELECT count(*) AS n FROM dss_reference.gate_bulletin_reading WHERE point_key = ANY(%s)',
                                          (keys,)).fetchone()['n']
            op_keys = sorted(set(keys) | set(extra_keys))
            operations = [dict(r) for r in conn.execute(
                f'SELECT {_OPERATION} FROM dss_reference.gate_bulletin_operation WHERE point_key = ANY(%s) '
                'ORDER BY operation_date DESC, point_key LIMIT %s', (op_keys, days)).fetchall()]
            total_operations = conn.execute('SELECT count(*) AS n FROM dss_reference.gate_bulletin_operation WHERE point_key = ANY(%s)',
                                            (op_keys,)).fetchone()['n']
            loaded = conn.execute('SELECT EXISTS (SELECT 1 FROM dss_reference.gate_bulletin_point) AS ok').fetchone()['ok']
    except (psycopg.Error, RuntimeError, ValueError) as exc:
        raise GateBulletinUnavailable(type(exc).__name__) from exc
    if not loaded:
        raise GateBulletinUnavailable('EMPTY')
    for p in points:
        _iso(p, 'first_date', 'last_date')
        p['first'], p['last'] = p.pop('first_date'), p.pop('last_date')
        p.pop('point_key')
    for r in readings:
        _iso(r, 'observed_date')
        r['report_id'] = str(r['report_id'])
        r['gate_status'] = r['gate_status'] or ''
    for o in operations:
        _iso(o, 'operation_date')
        o['report_id'] = str(o['report_id'])
    return dict(points=points, readings=readings, total_readings=total_readings, operations=operations, total_operations=total_operations)
