"""Web data comes from PostgreSQL only.

`publish` loads the repository's data files into dss_reference.web_file (ingest side). `pull` copies that table into a
private cache folder which the web server uses as its data root, so nothing is read from the repository while serving.
A server that cannot reach PostgreSQL answers 503; it never falls back to repository files.
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
MIRROR_DIR = REPO_ROOT / '.cache/pg_data'
TABLE = 'dss_reference.web_file'

# Folders published with everything below them.
TREES = (
    'config', 'data/derived/canal_graph_v1', 'data/derived/ec_unified_20261129', 'data/derived/ec_unified_20261210', 'data/derived/gate_review_v1',
    'data/derived/map_hindcast_v1', 'data/derived/research_forecast_v1', 'data/derived/staging_supplement_20261210',
    'data/derived/station_research_canonical', 'data/derived/station_research_v2_20261204',
    'data/derived/tiengiang_gate_bulletin_v1', 'data/derived/tiengiang_notice_windows_20261210',
    'data/external/multivariate_weather', 'data/external/mythuan_weather_20261104',
    'data/external/mrc_kratie_discharge_20261029', 'data/external/tien_manual_2024_2026_20261029',
    'data/external/openmeteo_historical_forecast_20261211', 'data/external/openmeteo_stations_daily_20261207',
    'data/metadata', 'data/models', 'data/research', 'data/spatial', 'data/holdout', 'data/prospective',
    'data/raw/hydrology/hydro_explorer_results_20261202', 'data/raw/hydrology/tien_manual_long_20261029',
    'data/raw/meteorology/openmeteo', 'data/raw/spatial/gates', 'data/raw/supplied/salinity_gate_compilation',
    'data/raw/supplied/user_v3_review_20261015',
    *(f'data/raw/oceanography/gtsm_reanalysis_v3_mouths_20261202/{part}' for part in ('provenance', 'extract')),
    *(f'data/raw/{folder}/derived' for folder in (
        'terrain/riverbed_bathymetry_hull_vasilopoulos_2018_20261202', 'terrain/riverbed_bathymetry_surveys_20261202',
        'hydrology/hull_vmd_waterlevel_2016_2018_20261202', 'hydrology/hull_vmd_discharge_2001_2018_20261202')),
    'outputs/daily_research/app_salinity_20261210', 'outputs/daily_research/sarima_daily_20261214',
    'outputs/monthly_research/frozen_ec_gap_20261104', 'outputs/monthly_research/frozen_ec_followup_20261108',
    'outputs/monthly_research/frozen_ec_remedies_20261108',
    'outputs/integration_delivery_20261204/candidates', 'outputs/integration_delivery_20261204/issues',
    'runs/daily_ec', 'runs/intraday_2h/20261212T_INTRADAY_SHAPE_V1', 'runs/local_ec_backtest',
    'runs/multivariate_ec',
)
# Folders where only the files directly inside are published, and single files taken from large raw folders.
SHALLOW = ('outputs/integration_delivery_20261204',)
FILES = (
    'data/live/ec_live_2026_27.csv', 'docs/DATA_CATALOG.csv',
    *(f'data/raw/{folder}/manifest.json' for folder in (
        'oceanography/gtsm_reanalysis_v3_mouths_20261202', 'terrain/riverbed_bathymetry_hull_vasilopoulos_2018_20261202',
        'terrain/riverbed_bathymetry_surveys_20261202', 'hydrology/hull_vmd_waterlevel_2016_2018_20261202',
        'hydrology/hull_vmd_discharge_2001_2018_20261202')),
    'data/external/fes2022b_mouths_20261129/hourly_tide.csv',
    'data/external/fes2022b_mouths_20261129/manifest.json',
    'data/raw/salinity_models/zenodo_salinity_rasters_20261129/point_values.csv',
)


def repository_files(root: Path = REPO_ROOT) -> dict[str, Path]:
    """{relative posix path: file} of everything the web may show."""
    found: dict[str, Path] = {}

    def add(path: Path):
        if path.is_file() and '__pycache__' not in path.parts:
            found[path.relative_to(root).as_posix()] = path

    for name in TREES:
        for path in (root / name).rglob('*'):
            add(path)
    for name in SHALLOW:
        for path in (root / name).glob('*'):
            add(path)
    for name in FILES:
        add(root / name)
    pointer = root / 'outputs/integration_delivery_20261204/latest_trained_daily.json'
    if pointer.is_file():   # only the trained run being served, not the older ones
        run = str(json.loads(pointer.read_text(encoding='utf-8')).get('run_id') or '')
        if run and '/' not in run and '\\' not in run:
            for path in (pointer.parent / 'trained_daily' / run).rglob('*'):
                add(path)
    return found


def publish(connection, root: Path = REPO_ROOT, only: tuple[str, ...] | None = None) -> dict:
    """Upsert changed files (and, on a full run, drop rows no longer published). The caller owns the transaction."""
    files = repository_files(root)
    if only is not None:
        files = {name: path for name, path in files.items() if name in only}
    held = dict(connection.execute(f'SELECT path, sha256 FROM {TABLE}').fetchall())
    counts = dict(files=len(files), added=0, changed=0, removed=0)
    for name, path in sorted(files.items()):
        content = path.read_bytes()
        digest = hashlib.sha256(content).hexdigest()
        if held.get(name) == digest:
            continue
        counts['changed' if name in held else 'added'] += 1
        connection.execute(
            f'''INSERT INTO {TABLE}(path, sha256, size_bytes, content) VALUES (%s, %s, %s, %s)
                ON CONFLICT (path) DO UPDATE SET sha256 = EXCLUDED.sha256, size_bytes = EXCLUDED.size_bytes,
                    content = EXCLUDED.content, updated_at = now()''',
            (name, digest, len(content), content))
    if only is None:
        for name in sorted(set(held) - set(files)):
            connection.execute(f'DELETE FROM {TABLE} WHERE path = %s', (name,))
            counts['removed'] += 1
    return counts


def pull(target: Path = MIRROR_DIR, connect=None) -> dict:
    """Make `target` hold exactly the files stored in PostgreSQL."""
    if connect is None:
        from backend.database import read_connection as connect
    state_file = target / '.state.json'
    try:
        state = json.loads(state_file.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        state = {}
    with connect() as connection:
        rows = connection.execute(f'SELECT path, sha256, size_bytes FROM {TABLE}').fetchall()
    wanted = {r['path']: (r['sha256'], r['size_bytes']) for r in rows}
    if not wanted:
        raise RuntimeError(f'{TABLE} is empty. Run python scripts/db/sync_web_data.py --apply first.')
    root = target.resolve()
    changed = 0
    for name, (digest, size) in sorted(wanted.items()):
        destination = (root / name).resolve()
        if not destination.is_relative_to(root):
            raise RuntimeError(f'Unsafe path in {TABLE}: {name}')
        if state.get(name) == digest and destination.is_file() and destination.stat().st_size == size:
            continue
        with connect() as connection:
            content = bytes(connection.execute(f'SELECT content FROM {TABLE} WHERE path = %s', (name,)).fetchone()['content'])
        if hashlib.sha256(content).hexdigest() != digest:
            raise RuntimeError(f'Checksum mismatch in {TABLE}: {name}')
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = destination.with_name(destination.name + '.part')
        temporary.write_bytes(content)
        os.replace(temporary, destination)
        changed += 1
    removed = 0
    if root.is_dir():
        for path in root.rglob('*'):
            if path.is_file() and path != state_file.resolve() and path.relative_to(root).as_posix() not in wanted:
                path.unlink()
                removed += 1
    root.mkdir(parents=True, exist_ok=True)
    state_file.write_text(json.dumps({name: digest for name, (digest, _) in wanted.items()}), encoding='utf-8')
    return dict(files=len(wanted), changed=changed, removed=removed)


def fingerprint(connect=None) -> tuple:
    """Identity of the stored files (names and checksums), without reading their contents."""
    if connect is None:
        from backend.database import read_connection as connect
    with connect() as connection:
        row = connection.execute(
            f"SELECT count(*) AS files, md5(string_agg(path || ':' || sha256, ',' ORDER BY path)) AS digest FROM {TABLE}").fetchone()
    return row['files'], row['digest']


_lock = threading.Lock()
_checked = 0.0
_served = None   # fingerprint of the table the copy was last made from


def ensure_current(max_age: float = 10.0) -> None:
    """Check PostgreSQL at most every `max_age` seconds and copy the files again only when the table changed.

    Raises when PostgreSQL cannot be read."""
    global _checked, _served
    if time.monotonic() - _checked < max_age:
        return
    with _lock:
        if time.monotonic() - _checked < max_age:
            return
        # taken before the copy: a change during the copy is then seen by the next check
        stored = fingerprint()
        if stored != _served:
            pull()
            _served = stored
        _checked = time.monotonic()
