"""What the serving daily model is, how far off it is, and throw-away trial runs beside it (plan 16/12, việc 10).

A trial run learns before 01/04/2025 and is scored on 01/04-30/09/2025. It never touches the final test days, never
writes into the serving run and nothing here can replace the serving model.
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone

from backend.paths import DATA_ROOT, REPO_ROOT
from backend.services import station_research, trained_daily
from backend.services.workspace import WorkspaceError

DELIVERY = DATA_ROOT / 'outputs/integration_delivery_20261204'
LAB = REPO_ROOT / 'runs/model_lab'
WORKER = REPO_ROOT / 'scripts/training/model_lab_run.py'
LIMIT_SECONDS = 600
RANGES = dict(trees=(50, 500), max_depth=(3, 15), min_leaf=(1, 20))
_lock = threading.Lock()
_running = None          # (process, run id, started)


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def serving_run():
    """Folder and manifest of the serving run, both checked against their recorded checksums."""
    try:
        pointer = json.loads((DELIVERY / 'latest_trained_daily.json').read_text(encoding='utf-8'))
        folder = DELIVERY / 'trained_daily' / pointer['run_id']
        if _sha(folder / 'manifest.json') != pointer['sha256']:
            raise ValueError('manifest changed')
        manifest = json.loads((folder / 'manifest.json').read_text(encoding='utf-8'))
        artifact = next(a for a in manifest['artifacts'] if a['kind'] == 'h07' and a['family'] == 'RF')
        if _sha(folder / artifact['file']) != artifact['sha256']:
            raise ValueError('model changed')
    except (OSError, ValueError, KeyError, StopIteration) as exc:
        raise WorkspaceError(503, 'Không đọc được mô hình đang dùng hoặc mã kiểm tra không khớp.') from exc
    return folder, manifest, artifact


def info():
    folder, manifest, artifact = serving_run()
    settings = manifest['settings']
    paired = trained_daily._paired_for(str(folder), json.dumps(manifest), 'h07', 'RF')
    names = station_research.snapshot()['stations']
    import pandas as pd
    scored = pd.read_csv(folder / 'evaluation_h07_RF.csv.gz', usecols=['station_id', 'h', 'scenario'])
    days = scored[(scored.h == 1) & (scored.scenario == 'NATURAL')].station_id.value_counts()
    stations = sorted(scored.station_id.unique(), key=lambda u: (-int(days.get(u, 0)), u))   # the chart opens on the best-covered one
    return dict(
        run_id=manifest['run_id'], trained_at=settings['created_at'], model_sha256=artifact['sha256'],
        parameters=settings['RF'], fit_rows=artifact['fit_rows'],
        train_end=settings['train_end']['h07'], validation_end=settings['validation_end']['h07'],
        test_errors=[dict(h=h, n=v['n'], stations=v['stations'], model_mae=round(v['model_macro_MAE'], 3),
                          persistence_mae=round(v['persistence_macro_MAE'], 3)) for h, v in sorted(paired.items())],
        stations=[dict(id=u, name=(names.get(u) or {}).get('name') or u) for u in stations],
        ranges=RANGES, limit_seconds=LIMIT_SECONDS)


def _read(path):
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None


def status():
    global _running
    with _lock:
        if _running:
            process, run_id, started = _running
            if process.poll() is None and time.monotonic() - started > LIMIT_SECONDS:
                process.kill()
                process.wait()
            if process.poll() is not None:
                _running = None
        running = _running[1] if _running else None
    last = None
    for folder in sorted(LAB.glob('*'), reverse=True) if LAB.is_dir() else []:
        if folder.name == running:
            continue
        params, result = _read(folder / 'params.json'), _read(folder / 'result.json')
        if params:
            last = dict(run_id=folder.name, parameters=params, result=result,
                        failed=None if result else 'Lượt chạy không hoàn tất.')
            break
    return dict(running=running, elapsed_seconds=round(time.monotonic() - _running[2]) if running else None, last=last)


def start(trees, max_depth, min_leaf):
    global _running
    values = dict(trees=trees, max_depth=max_depth, min_leaf=min_leaf)
    for key, (low, high) in RANGES.items():
        if not low <= values[key] <= high:
            raise WorkspaceError(422, f'{key} phải trong khoảng {low} đến {high}.')
    folder = serving_run()[0]
    status()   # clears a finished run
    with _lock:
        if _running:
            raise WorkspaceError(409, 'Đang có một lượt chạy thử. Chờ xong rồi chạy tiếp.')
        run_id = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
        out = LAB / run_id
        out.mkdir(parents=True)
        (out / 'params.json').write_text(json.dumps(values), encoding='utf-8')
        with (out / 'log.txt').open('wb') as log:
            process = subprocess.Popen(
                [sys.executable, str(WORKER), str(folder), str(out), '--limit', str(LIMIT_SECONDS)],
                cwd=REPO_ROOT, stdout=log, stderr=subprocess.STDOUT,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        _running = (process, run_id, time.monotonic())
    return status()
