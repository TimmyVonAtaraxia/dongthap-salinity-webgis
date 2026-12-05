"""Read-only results of the multi-station forecasting study (bundle built by scripts/research/build_research_forecast_bundle.py).

Everything here is a retrospective evaluation, never an issued forecast, and nothing is computed or fitted in a request.
Anonymous callers get aggregates and the Son Doc series (CC BY 4.0 labels); per-day rows of bulletin stations are staff only.
"""
import csv
import gzip
import hashlib
import json
import os
from functools import lru_cache
from pathlib import Path

from backend.services.workspace import WorkspaceError

DEFAULT_DIR = Path(__file__).resolve().parents[2] / 'data/derived/research_forecast_v1'
MAX_ROWS = 2000
DELIVERY_DIR = Path(__file__).resolve().parents[2] / 'outputs/integration_delivery_20261204'
HINDCAST_DIR = Path(__file__).resolve().parents[2] / 'data/derived/map_hindcast_v1'


def _dir():
    return Path(os.environ.get('WEBGIS_RESEARCH_FORECAST_DIR') or DEFAULT_DIR)


@lru_cache(maxsize=2)
def _load(folder, mtime):
    folder = Path(folder)
    try:
        manifest = json.loads((folder / 'manifest.json').read_text(encoding='utf-8'))
        raw = {}
        for name, digest in manifest['files'].items():
            data = (folder / name).read_bytes()
            if hashlib.sha256(data).hexdigest() != digest:
                raise ValueError(f'checksum mismatch: {name}')
            raw[name] = data
        return dict(summary=json.loads(raw['summary.json']), public=json.loads(raw['series_public.json']),
                    internal=list(csv.DictReader(gzip.decompress(raw['series_internal.csv.gz']).decode('utf-8').splitlines())))
    except (OSError, KeyError, ValueError) as exc:
        raise WorkspaceError(503, dict(code='RESEARCH_FORECAST_UNAVAILABLE', fallback='NONE', message=type(exc).__name__)) from exc


def _bundle():
    folder = _dir()
    try:
        mtime = max(p.stat().st_mtime_ns for p in folder.iterdir())
    except (OSError, ValueError) as exc:
        raise WorkspaceError(503, dict(code='RESEARCH_FORECAST_UNAVAILABLE', fallback='NONE', message=type(exc).__name__)) from exc
    return _load(str(folder), mtime)


def summary(internal):
    return dict(_bundle()['summary'], internal_access=internal)


def series(station_id, config, model, h, internal, target_type=None, variant=None):
    bundle = _bundle()
    if not any(s['station_id'] == station_id for s in bundle['summary']['stations']):
        raise WorkspaceError(404, 'Không có trạm này trong danh mục nghiên cứu.')
    found = next((s for s in bundle['public'] if (s['station_id'], s['config'], s['model'], s['h']) == (station_id, config, model, h)), None) if target_type in (None, 'h07') else None
    if found:
        return dict(found, withheld=False, access='PUBLIC', columns=['target_date', 'observed', 'predicted', 'persistence'],
                    note='Chuyển giao: mô hình học trên các trạm sông Tiền, chấm trên Sơn Đốc 2010–2012. Nhãn Sơn Đốc: Apel 2024, CC BY 4.0.')
    if not internal:
        return dict(station_id=station_id, config=config, model=model, h=h, points=[], withheld=True,
                    reason='Chuỗi từng ngày dựa trên số đo bản tin chưa có quyền công bố; trang công khai chỉ hiện sai số tổng hợp.')
    number = lambda text: None if text == '' else float(text)
    raw = _delivery_series() if config.startswith('M') else bundle['internal']
    rows = sorted((r for r in raw if (r['station_id'], r['config'], r['model'], r['h']) == (station_id, config, model, str(h))
                   and (not config.startswith('M') or r['variant'] == (variant or ('S1' if r['target_type'] == 'morning' else 'all')))
                   and (target_type is None or r['target_type'] == target_type)),
                  key=lambda r: (r['target_type'], r['target_date']))[:MAX_ROWS]
    return dict(station_id=station_id, config=config, model=model, h=h, withheld=False, access='INTERNAL', columns=['target_type', 'target_date', 'observed', 'predicted', 'persistence'],
                points=[[r['target_type'], r['target_date'], number(r['y']), number(r['pred']), number(r['y0'])] for r in rows], unit='g/L')


@lru_cache(maxsize=2)
def _read_delivery_series(folder, mtime):
    folder = Path(folder)
    try:
        manifest = json.loads((folder / 'quality_manifest.json').read_text(encoding='utf-8'))
        payload = (folder / 'series_delivery.csv.gz').read_bytes()
        if hashlib.sha256(payload).hexdigest() != manifest['files']['series_delivery.csv.gz']:
            raise ValueError('checksum mismatch')
        return list(csv.DictReader(gzip.decompress(payload).decode('utf-8').splitlines()))
    except (OSError, ValueError, KeyError) as exc:
        raise WorkspaceError(503, dict(code='FORECAST_SERIES_UNAVAILABLE', fallback='NONE')) from exc


def _delivery_series():
    folder = _delivery_dir()
    try:
        mtime = (folder / 'quality_manifest.json').stat().st_mtime_ns
    except OSError as exc:
        raise WorkspaceError(503, dict(code='FORECAST_SERIES_UNAVAILABLE', fallback='NONE')) from exc
    return _read_delivery_series(str(folder), mtime)


@lru_cache(maxsize=2)
def _read_hindcast(folder, mtime):
    folder = Path(folder)
    try:
        manifest = json.loads((folder / 'manifest.json').read_text(encoding='utf-8'))
        payload = (folder / 'values.csv.gz').read_bytes()
        if hashlib.sha256(payload).hexdigest() != manifest['files']['values.csv.gz']:
            raise ValueError('checksum mismatch')
        return list(csv.DictReader(gzip.decompress(payload).decode('utf-8').splitlines()))
    except (OSError, ValueError, KeyError) as exc:
        raise WorkspaceError(503, dict(code='HINDCAST_UNAVAILABLE', fallback='NONE')) from exc


def hindcast_rows():
    """Reconstructed values for days without observation (scripts/research/map_hindcast.py). Absent file: no rows."""
    folder = Path(os.environ.get('WEBGIS_MAP_HINDCAST_DIR') or HINDCAST_DIR)
    try:
        mtime = (folder / 'manifest.json').stat().st_mtime_ns
    except OSError:
        return []
    return _read_hindcast(str(folder), mtime)


def _delivery_dir():
    return Path(os.environ.get('WEBGIS_FORECAST_DELIVERY_DIR') or DELIVERY_DIR)


@lru_cache(maxsize=2)
def _quality(folder, mtime):
    folder = Path(folder)
    try:
        manifest = json.loads((folder / 'quality_manifest.json').read_text(encoding='utf-8'))
        payload = (folder / 'quality_summary.json').read_bytes()
        if hashlib.sha256(payload).hexdigest() != manifest['files']['quality_summary.json']:
            raise ValueError('checksum mismatch')
        return json.loads(payload)
    except (OSError, KeyError, ValueError) as exc:
        raise WorkspaceError(503, dict(code='FORECAST_QUALITY_UNAVAILABLE', fallback='NONE')) from exc


def quality(station_id=None, target_type=None, config=None, model=None, h=None, variant=None):
    folder = _delivery_dir()
    try:
        mtime = (folder / 'quality_manifest.json').stat().st_mtime_ns
    except OSError as exc:
        raise WorkspaceError(503, dict(code='FORECAST_QUALITY_UNAVAILABLE', fallback='NONE')) from exc
    data = _quality(str(folder), mtime)
    items = [r for r in data['quality'] if (not station_id or r['station_id'] == station_id)
             and (not target_type or r['target_type'] == target_type) and (not config or r['feature_config'] == config)
             and (not model or r['model_name'] == model) and (not h or r['horizon'] == h)
             and (not variant or r['variant'] == variant)]
    # No observations, predictions, model binaries or private provenance in this public endpoint.
    return dict(version=data['version'], counts=data['counts'], stations=data['stations'], not_forecast=data['not_forecast'],
                uncertainty_note=data['uncertainty_note'], selection_note=data['selection_note'], items=items,
                additional_metrics=data.get('additional_metrics', []))


def future(internal=False):
    folder = _delivery_dir()
    try:
        latest = json.loads((folder / 'latest_issue.json').read_text(encoding='utf-8'))
        run_id = latest['run_id']
        if not run_id.isalnum():
            raise ValueError('invalid run id')
        payload = (folder / 'issues' / run_id / 'issue.json').read_bytes()
        if hashlib.sha256(payload).hexdigest() != latest['sha256']:
            raise ValueError('checksum mismatch')
        data = json.loads(payload)
    except FileNotFoundError:
        return dict(status='NOT_ISSUED', counts=dict(issued=0, stations_issuable=0), records=[], segments=[],
                    message='Chưa chạy pipeline phát hành dự báo nghiên cứu.')
    except (OSError, ValueError, KeyError) as exc:
        raise WorkspaceError(503, dict(code='FORECAST_ISSUE_UNAVAILABLE', fallback='NONE')) from exc
    public_keys = ('station_id', 'issue_time', 'valid_date', 'forecast_horizon', 'target_type', 'model_name',
                   'feature_config', 'forecast_status', 'publication_status', 'missing_by_config', 'reasons', 'data_age')
    records = [dict(r) if internal or r['publication_status'] == 'PUBLIC' else {k: r[k] for k in public_keys} for r in data['records']]
    segments = [s for s in data['segments'] if internal or s['publication_status'] == 'PUBLIC']
    return dict(status='ISSUED_RESEARCH' if data['counts']['issued'] else 'BLOCKED_INPUTS', issue_time=data['issue_time'],
                counts=data['counts'], records=records, segments=segments, internal_access=internal,
                message='Dự báo nghiên cứu; kiểm tra trạng thái và đầu vào của từng trạm. Không dùng để vận hành cống.')
