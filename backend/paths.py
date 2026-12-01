"""Resolve repository paths recorded before the physical refactor of 02/12/2026.

Manifests, GeoJSON provenance fields, registries and evidence files keep the path that was true
when they were written; they are never rewritten. ``data/metadata/path_map.csv`` lists every moved
file or directory (old -> new). Code that has to open a path read from such a record calls
``resolve()`` instead of joining it to the project root directly.
"""
import csv
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MAP_FILE = ROOT / 'data/metadata/path_map.csv'


@lru_cache(maxsize=1)
def _moves():
    if not MAP_FILE.is_file():
        return ()
    with MAP_FILE.open(encoding='utf-8', newline='') as fh:
        rows = [(r['old_path'], r['new_path']) for r in csv.DictReader(fh) if r.get('old_path')]
    return tuple(sorted(rows, key=lambda r: -len(r[0])))


def current_path(recorded):
    """Repo-relative path where a recorded path lives now; returned unchanged when it was not moved."""
    text = str(recorded).replace('\\', '/')
    for old, new in _moves():
        if text == old or text.startswith(old + '/'):
            return new + text[len(old):]
    return text


def resolve(recorded):
    """Absolute path of a recorded repo-relative path after the refactor."""
    return ROOT / current_path(recorded)
