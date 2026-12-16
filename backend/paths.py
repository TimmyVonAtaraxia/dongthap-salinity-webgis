"""Resolve repository paths recorded before the physical refactor of 02/12/2026.

Manifests, GeoJSON provenance fields, registries and evidence files keep the path that was true
when they were written; they are never rewritten. ``data/metadata/path_map.csv`` lists every moved
file or directory (old -> new). Code that has to open a path read from such a record calls
``resolve()`` instead of joining it to the project root directly.
"""
import csv
from functools import lru_cache
import os
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
# The web server sets WEBGIS_DATA_ROOT to its copy of the files stored in PostgreSQL (backend/repositories/web_files.py).
# Scripts and tests leave it unset and work on the repository.
ROOT = DATA_ROOT = Path(os.getenv('WEBGIS_DATA_ROOT') or REPO_ROOT).resolve()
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


def recorded_path(path):
    """Inverse of current_path(): the repo-relative path a file had before the refactor.

    Builders of frozen dataset versions (e.g. ec_unified_20261129) write this form into their
    provenance columns so that a rebuild stays byte-identical to the locked version.
    """
    path = Path(path)
    text = (path.relative_to(ROOT) if path.is_absolute() else path).as_posix()
    for old, new in sorted(_moves(), key=lambda r: -len(r[1])):
        if text == new or text.startswith(new + '/'):
            return old + text[len(new):]
    return text


def locate(root, recorded):
    """Recorded path under another checkout ``root`` (e.g. the acceptance worktree): the moved
    location when it exists there, otherwise the recorded one (a checkout made before the refactor)."""
    moved = Path(root) / current_path(recorded)
    return moved if moved.exists() else Path(root) / str(recorded)


# Downloaded source datasets keep their folder name (provider_dataset_YYYYMMDD) and live in one of
# these places: data/raw/<domain>/ (organised), data/external/ (pinned until the 2026-27 season is
# scored, see data/external/README.md) or data/research/source_discovery/ (search and review logs).
SOURCE_PARENTS = ('data/external', 'data/raw/*', 'data/research/source_discovery')
NEW_SOURCE_PARENT = 'data/staging'


def source_dir(name):
    """Folder of a downloaded source dataset by folder name, e.g. ``source_dir('odm_salinity_20261129')``.

    A name that does not exist yet (a new collection) resolves to ``data/staging/<name>``: newly
    received data stays in staging until it is verified and filed under data/raw/<domain>/.
    """
    name = str(name)
    for parent in SOURCE_PARENTS:
        for folder in sorted(ROOT.glob(f'{parent}/{name}')):
            if folder.is_dir():
                return folder
    return ROOT / NEW_SOURCE_PARENT / name
