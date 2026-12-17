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
from functools import lru_cache

from backend.paths import DATA_ROOT, REPO_ROOT
from backend.services import live_bulletins, station_research, trained_daily
from backend.services.workspace import WorkspaceError

DELIVERY = DATA_ROOT / 'outputs/integration_delivery_20261204'
LAB = REPO_ROOT / 'runs/model_lab'
WORKER = REPO_ROOT / 'scripts/training/model_lab_run.py'
LIMIT_SECONDS = 600
RANGES = dict(trees=(50, 500), max_depth=(3, 15), min_leaf=(1, 20))
_lock = threading.Lock()
_running = None          # (process, run id, started)

FEATURE_META = {
    'h': ('Tầm dự báo (1–7 ngày)', 'Thiết lập'),
    'sin_doy': ('Chu kỳ mùa (sin ngày trong năm)', 'Mùa vụ'),
    'cos_doy': ('Chu kỳ mùa (cos ngày trong năm)', 'Mùa vụ'),
    'latest': ('Độ mặn đo gần nhất tại chính trạm', 'Độ trễ mặn'),
    'age': ('Số ngày từ lần đo gần nhất', 'Độ trễ mặn'),
    'mean14': ('Độ mặn trung bình 14 ngày gần nhất', 'Độ trễ mặn'),
    'count14': ('Số ngày có đo trong 14 ngày qua', 'Độ trễ mặn'),
    'own_missing': ('Cờ thiếu số đo riêng tại trạm', 'Độ trễ mặn'),
    'lag1': ('Độ mặn trễ 1 ngày (lag 1)', 'Độ trễ mặn'),
    'd1': ('Biến động mặn 1 ngày (gần nhất - trễ 1 ngày)', 'Độ trễ mặn'),
    'missing1': ('Cờ thiếu lag 1', 'Độ trễ mặn'),
    'lag3': ('Độ mặn trễ 3 ngày (lag 3)', 'Độ trễ mặn'),
    'd3': ('Biến động mặn 3 ngày (gần nhất - trễ 3 ngày)', 'Độ trễ mặn'),
    'missing3': ('Cờ thiếu lag 3', 'Độ trễ mặn'),
    'lag7': ('Độ mặn trễ 7 ngày (lag 7)', 'Độ trễ mặn'),
    'd7': ('Biến động mặn 7 ngày (gần nhất - trễ 7 ngày)', 'Độ trễ mặn'),
    'missing7': ('Cờ thiếu lag 7', 'Độ trễ mặn'),
    'sea_km': ('Khoảng cách theo đường nước tới cửa biển (km)', 'Mạng kênh 3 cửa'),
    'd_soai_rap': ('Khoảng cách đường nước tới Soài Rạp / Vàm Cỏ (km)', 'Mạng kênh 3 cửa'),
    'd_cua_tieu': ('Khoảng cách đường nước tới Cửa Tiểu (km)', 'Mạng kênh 3 cửa'),
    'd_cua_dai': ('Khoảng cách đường nước tới Cửa Đại (km)', 'Mạng kênh 3 cửa'),
    'graph_missing': ('Cờ trạm ngoài mạng kênh', 'Mạng kênh 3 cửa'),
    'lap_mm': ('Ước tính Laplacian 3 cửa tại ngày mốc', 'Mạng kênh 3 cửa'),
    'lap_missing': ('Cờ thiếu ước tính Laplacian 3 cửa', 'Mạng kênh 3 cửa'),
    'lap_diff': ('Chênh lệch trường Laplacian 3 cửa so với số đo trạm', 'Mạng kênh 3 cửa'),
    'g_sea1': ('Độ mặn trạm hoạt động gần nhất phía biển (đồ thị kênh)', 'Mạng kênh 3 cửa'),
    'g_sea1_missing': ('Cờ thiếu trạm đồ thị phía biển', 'Mạng kênh 3 cửa'),
    'g_land1': ('Độ mặn trạm hoạt động gần nhất phía nội đồng (đồ thị kênh)', 'Mạng kênh 3 cửa'),
    'g_land1_missing': ('Cờ thiếu trạm đồ thị phía nội đồng', 'Mạng kênh 3 cửa'),
    'sea_value': ('Độ mặn trạm gần nhất phía cửa biển', 'Trạm lân cận'),
    'sea_age': ('Độ cũ số đo trạm phía biển', 'Trạm lân cận'),
    'sea_missing': ('Cờ thiếu trạm phía biển', 'Trạm lân cận'),
    'land_value': ('Độ mặn trạm gần nhất phía thượng lưu', 'Trạm lân cận'),
    'land_age': ('Độ cũ số đo trạm thượng lưu', 'Trạm lân cận'),
    'land_missing': ('Cờ thiếu trạm thượng lưu', 'Trạm lân cận'),
    'chainage': ('Khoảng cách dọc sông từ cửa biển (km)', 'Vị trí trạm'),
    'location_missing': ('Cờ thiếu lý trình sông', 'Vị trí trạm'),
    'tide_max': ('Đỉnh triều thiên văn FES2022b', 'Thủy triều'),
    'tide_range': ('Biên độ triều trong ngày', 'Thủy triều'),
    'tide_delta': ('Chênh lệch đỉnh triều giữa ngày đích và ngày mốc', 'Thủy triều'),
    'tide_missing': ('Cờ thiếu dữ liệu triều', 'Thủy triều'),
    'meteo_wind_max': ('Tốc độ gió cực đại ngày', 'Khí tượng'),
    'meteo_onshore_mean': ('Gió đẩy từ biển vào cửa sông (TB ngày)', 'Khí tượng'),
    'meteo_onshore_3d': ('Gió hướng vào bờ trung bình 3 ngày', 'Khí tượng'),
    'meteo_msl': ('Khí áp mực biển', 'Khí tượng'),
    'meteo_rain_7d': ('Tổng lượng mưa 7 ngày', 'Khí tượng'),
    'meteo_temp_mean': ('Nhiệt độ trung bình ngày', 'Khí tượng'),
    'meteo_et0_7d': ('Tổng bốc hơi ET0 7 ngày', 'Khí tượng'),
    'meteo_missing': ('Cờ thiếu dữ liệu khí tượng', 'Khí tượng'),
}


@lru_cache(maxsize=2)
def _feature_summary(folder_str: str, artifact_sha: str) -> tuple[int, list[dict]]:
    del artifact_sha
    import joblib
    import numpy as np
    from pathlib import Path

    bundle = joblib.load(Path(folder_str) / 'evaluation_h07_RF.joblib')
    columns = list(bundle.get('columns') or [])
    models = bundle.get('models') or []
    if models and hasattr(models[0], 'feature_importances_'):
        imp = np.mean([m.feature_importances_ for m in models], axis=0)
    else:
        imp = np.zeros(len(columns), dtype=float)

    items: list[dict] = []
    station_imp = 0.0
    station_count = 0
    for col, val in zip(columns, imp):
        if col.startswith('station_'):
            station_imp += float(val)
            station_count += 1
            continue
        label, group = FEATURE_META.get(col, (col, 'Khác'))
        items.append({
            'key': col,
            'label': label,
            'group': group,
            'importance': round(float(val) * 100.0, 2),
        })
    if station_count:
        items.append({
            'key': 'station_one_hot',
            'label': f'Mã định danh trạm ({station_count} biến one-hot)',
            'group': 'Vị trí trạm',
            'importance': round(station_imp * 100.0, 2),
        })
    items.sort(key=lambda row: (-row['importance'], row['key']))
    return len(columns), items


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
    try:
        feature_count, features = _feature_summary(str(folder), artifact['sha256'])
    except Exception:
        feature_count, features = 0, []
    try:
        live_st = live_bulletins.status()
        last_forecast_date = live_st.get('latest_observation_date') or trained_daily.today().isoformat()
        last_collected_at_utc = live_st.get('latest_retrieved_at_utc')
    except Exception:
        last_forecast_date = trained_daily.today().isoformat()
        last_collected_at_utc = None
    return dict(
        run_id=manifest['run_id'], version=manifest['version'], architecture=settings.get('architecture'),
        trained_at=settings['created_at'], model_sha256=artifact['sha256'],
        parameters=settings['RF'], fit_rows=artifact['fit_rows'],
        train_end=settings['train_end']['h07'], validation_end=settings['validation_end']['h07'],
        last_forecast_date=last_forecast_date,
        last_collected_at_utc=last_collected_at_utc,
        feature_count=feature_count,
        features=features,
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
