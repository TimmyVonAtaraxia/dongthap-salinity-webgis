"""Build one self-contained, SHA-256 checksummed canonical research snapshot.

Compiles offline into ``data/derived/station_research_canonical/``:
1. Locked research base snapshot (``data/derived/station_research_v2_20261204``)
2. Canonical native-unit warehouse (``data/derived/ec_unified_20261210``)
3. Non-salinity app context from ``data/derived/staging_supplement_20261210``
4. Owner-approved coordinate overlays from ``data/metadata/stations/station_coordinate_candidates_20261210``

Preserves every original quality flag, rights_class, and base_meta so ``station_research.snapshot()``
loads one pre-compiled bundle while ``station_research.base_snapshot()`` reconstructs the locked
74-station anchor view without runtime multi-layer file overlays.
"""
from __future__ import annotations

import csv
from datetime import datetime, timezone
import gzip
import hashlib
import io
import json
from pathlib import Path
import shutil
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from backend.services import station_research as research  # noqa: E402

OUT = ROOT / 'data/derived/station_research_canonical'
VERSION = 'STATION_RESEARCH_CANONICAL_20261210'


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    return _sha256_bytes(path.read_bytes())


def build(out_dir: Path = OUT) -> dict:
    base_dir = research.DEFAULT_DIR
    sup_dir = research.DEFAULT_SUPPLEMENT_DIR
    overlay_paths = [p for p in research.DEFAULT_COORDINATE_OVERLAYS if p.is_file()]

    base_mtime = max(p.stat().st_mtime_ns for p in base_dir.iterdir())
    sup_mtime = max(p.stat().st_mtime_ns for p in sup_dir.iterdir())

    base_loaded = research._load(str(base_dir), base_mtime)
    sup_loaded = research._load_supplement(str(sup_dir), sup_mtime)
    merged = research._merge_supplement(base_loaded, sup_loaded)
    if overlay_paths:
        merged = research._apply_coordinate_overlay(merged, overlay_paths)

    raw_base_catalog = json.loads((base_dir / 'catalog.json').read_text(encoding='utf-8'))
    raw_base_obs_bytes = gzip.decompress((base_dir / 'observations.csv.gz').read_bytes()).decode('utf-8')
    base_reader = csv.DictReader(io.StringIO(raw_base_obs_bytes))
    base_fieldnames = list(base_reader.fieldnames or [])
    base_rows = [dict(r, supplement='') for r in base_reader]

    sup_rows = [dict(r) for r in sup_loaded['rows']]
    fieldnames = list(base_fieldnames)
    if 'supplement' not in fieldnames:
        fieldnames.append('supplement')
    for row in sup_rows:
        for key in row:
            if key not in fieldnames:
                fieldnames.append(key)

    all_rows = base_rows + sup_rows

    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / '.gitignore').write_text('*\n', encoding='utf-8', newline='\n')

    # Copy unchanged JSON & time-series archives from base snapshot
    for p in sorted(base_dir.iterdir()):
        if not p.is_file():
            continue
        if p.name in ('.gitignore', 'manifest.json', 'catalog.json', 'observations.csv.gz', 'base_meta.json'):
            continue
        shutil.copyfile(p, out_dir / p.name)

    # Restore un-aliased station names before writing catalog.json so _load applies DISPLAY_NAMES cleanly once
    catalog_stations = []
    for s in sorted(merged['stations'].values(), key=lambda x: x['station_id']):
        item = dict(s)
        if 'source_name' in item:
            item['name'] = item.pop('source_name')
        catalog_stations.append(item)

    catalog_payload = {
        'version': VERSION,
        'stations': catalog_stations,
        'citations': raw_base_catalog.get('citations', {}),
        'excluded_datasets': raw_base_catalog.get('excluded_datasets', {}),
        'source_chainage': raw_base_catalog.get('source_chainage'),
        'province_rule': raw_base_catalog.get('province_rule'),
    }
    (out_dir / 'catalog.json').write_text(json.dumps(catalog_payload, ensure_ascii=False), encoding='utf-8')

    base_meta = {
        'base_version': raw_base_catalog.get('version'),
        'base_station_ids': [s['station_id'] for s in raw_base_catalog['stations']],
        'base_stations': {s['station_id']: s for s in raw_base_catalog['stations']},
    }
    (out_dir / 'base_meta.json').write_text(json.dumps(base_meta, ensure_ascii=False), encoding='utf-8')

    csv_buf = io.StringIO(newline='')
    writer = csv.DictWriter(csv_buf, fieldnames=fieldnames, extrasaction='ignore', lineterminator='\n')
    writer.writeheader()
    for row in all_rows:
        writer.writerow({k: ('' if row.get(k) is None else row.get(k)) for k in fieldnames})
    obs_bytes = csv_buf.getvalue().encode('utf-8')
    with (out_dir / 'observations.csv.gz').open('wb') as raw_out:
        with gzip.GzipFile(fileobj=raw_out, mode='wb', mtime=0) as gz:
            gz.write(obs_bytes)

    staging_manifest = ROOT / 'data/derived/staging_supplement_20261210/manifest.json'
    files = {
        p.name: _sha256_file(p)
        for p in sorted(out_dir.iterdir())
        if p.is_file() and p.name not in ('.gitignore', 'manifest.json')
    }
    manifest = {
        'version': VERSION,
        'created_at_utc': datetime.now(timezone.utc).isoformat(),
        'counts': {
            'stations': len(catalog_stations),
            'base_stations': len(base_meta['base_station_ids']),
            'observations': len(all_rows),
            'base_observations': len(base_rows),
            'supplement_observations': len(sup_rows),
        },
        'source_manifests': {
            'base_snapshot_manifest_sha256': _sha256_file(base_dir / 'manifest.json'),
            'ec_unified_20261210_manifest_sha256': _sha256_file(sup_dir / 'manifest.json'),
            'staging_supplement_manifest_sha256': _sha256_file(staging_manifest),
            'coordinate_overlays_sha256': {p.name: _sha256_file(p) for p in overlay_paths},
        },
        'supplement_manifest': sup_loaded['manifest'],
        'coordinate_overlay': merged.get('coordinate_overlay'),
        'files': files,
    }
    (out_dir / 'manifest.json').write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding='utf-8')
    return manifest


def _current_sources() -> dict:
    overlay_paths = [p for p in research.DEFAULT_COORDINATE_OVERLAYS if p.is_file()]
    return {
        'base_snapshot_manifest_sha256': _sha256_file(research.DEFAULT_DIR / 'manifest.json'),
        'ec_unified_20261210_manifest_sha256': _sha256_file(research.DEFAULT_SUPPLEMENT_DIR / 'manifest.json'),
        'staging_supplement_manifest_sha256': _sha256_file(ROOT / 'data/derived/staging_supplement_20261210/manifest.json'),
        'coordinate_overlays_sha256': {p.name: _sha256_file(p) for p in overlay_paths},
    }


def is_current(out_dir: Path = OUT) -> bool:
    """True when the compiled snapshot exists, its files match its manifest and its sources are unchanged."""
    path = out_dir / 'manifest.json'
    if not path.is_file():
        return False
    try:
        manifest = json.loads(path.read_text(encoding='utf-8'))
        if manifest.get('version') != VERSION or manifest.get('source_manifests') != _current_sources():
            return False
        return all((out_dir / name).is_file() and _sha256_file(out_dir / name) == digest
                   for name, digest in manifest.get('files', {}).items())
    except (OSError, ValueError):
        return False


def ensure(out_dir: Path = OUT) -> bool:
    """Build the derived (git-ignored) snapshot when it is missing or stale. Returns True when it was rebuilt."""
    if is_current(out_dir):
        return False
    build(out_dir)
    return True


if __name__ == '__main__':
    result = build()
    print(json.dumps({'version': result['version'], 'counts': result['counts'],
                      'files': len(result['files'])}, ensure_ascii=False))
