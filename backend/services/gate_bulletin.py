"""Read side of the field-side gate bulletin store (data/derived/tiengiang_gate_bulletin_v1)."""
import csv
import hashlib
import json
import os
from functools import lru_cache
from pathlib import Path

from backend.domain.gate_bulletin import name_key
from backend.repositories import gate_bulletin_warehouse
from backend.services.workspace import ROOT, WorkspaceError

DEFAULT_DIR = ROOT / 'data/derived/tiengiang_gate_bulletin_v1'
NUMBERS = ('water_level_m', 'range_min_m', 'range_max_m', 'change_m', 'salinity_gate_g_l', 'salinity_200m_g_l', 'rain_mm')
NOTE = ('Mực nước đồng và độ mặn đo tại cống/cầu và cách cống 200 m phía đồng, theo bản tin Thủy lợi Tiền Giang. '
        'Không phải độ mặn trên sông; ngày là mốc 7h00 in trong bản tin.')


def _directory():
    return Path(os.getenv('WEBGIS_GATE_BULLETIN_DIR') or DEFAULT_DIR)


def _rows(path):
    with path.open(encoding='utf-8', newline='') as stream:
        return list(csv.DictReader(stream))


@lru_cache(maxsize=2)
def _load(directory, stamp):
    folder = Path(directory)
    manifest = json.loads((folder / 'manifest.json').read_text(encoding='utf-8'))
    for name, digest in manifest['sha256'].items():
        if hashlib.sha256((folder / name).read_bytes()).hexdigest() != digest:
            raise ValueError(f'checksum mismatch: {name}')
    readings = _rows(folder / 'readings.csv')
    for row in readings:
        for key in NUMBERS:
            row[key] = float(row[key]) if row[key] not in ('', None) else None
        row['salinity_columns'] = int(row['salinity_columns'] or 0)
    operations = _rows(folder / 'operations.csv')
    for row in operations:
        row['planned'] = row['planned'] == 'True'
    points = _rows(folder / 'points.csv')
    for row in points:
        row['gate_ids'] = [g for g in row['gate_ids'].split(';') if g]
        row['readings'], row['salinity_readings'] = int(row['readings']), int(row['salinity_readings'])
    return manifest, readings, operations, points


def _use_postgres():
    return os.getenv('WEBGIS_RESEARCH_MODE', 'snapshot').lower() == 'postgres' and not os.getenv('WEBGIS_GATE_BULLETIN_DIR')


def file_store():
    folder = _directory()
    try:
        stamp = (folder / 'manifest.json').stat().st_mtime_ns
        return _load(str(folder), stamp)
    except (OSError, ValueError, KeyError) as exc:
        raise WorkspaceError(503, 'Kho bản tin tại cống chưa có hoặc sai checksum.') from exc


def _from_file(gate_id, keys, days):
    manifest, readings, operations, points = file_store()
    matched = [p for p in points if gate_id in p['gate_ids']]
    own = {p['point_key'] for p in matched}
    rows = sorted((r for r in readings if r['point_key'] in own), key=lambda r: r['observed_date'], reverse=True)
    ops = sorted((o for o in operations if o['point_key'] in own | keys), key=lambda o: o['operation_date'] or '', reverse=True)
    return dict(points=[{k: p[k] for k in ('point_name', 'section', 'project', 'match_status', 'first', 'last', 'readings',
                                           'salinity_readings')} for p in matched],
                readings=rows[:days], total_readings=len(rows), operations=ops[:days], total_operations=len(ops))


def for_gate(gate_id, gate_name=None, days=14, internal=False):
    """Readings and operations of the bulletin points matched to one structure, newest first.

    PostgreSQL mode reads dss_reference.gate_bulletin_* under RLS; the checked file store is used only when those
    tables are missing or empty, and the answer says which one was read.
    """
    keys = {name_key(gate_name)} if gate_name else set()
    result = None
    if _use_postgres():
        try:
            result = dict(gate_bulletin_warehouse.for_gate(gate_id, sorted(keys), days, internal), backend='POSTGRESQL_RLS')
        except gate_bulletin_warehouse.GateBulletinUnavailable:
            result = None
    if result is None:
        result = dict(_from_file(gate_id, keys, days), backend='FILE')
    return dict(result, gate_id=gate_id, dataset='tiengiang_gate_bulletin_v1', note=NOTE,
                ambiguous=any(p['match_status'] == 'AMBIGUOUS' for p in result['points']))
