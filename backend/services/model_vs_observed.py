"""Observed salinity against the serving daily model on its own paired test (read only, never fits).

Two sources are kept apart: the retrospective test of the serving run and the prospective 2026-27 record.
Guests only get pairs whose observed day is in the public readings; the statistics are computed on those pairs.
"""
from __future__ import annotations

import csv
import gzip
import hashlib
import io
import json
import math
from functools import lru_cache
from pathlib import Path

from backend.paths import DATA_ROOT
from backend.services import station_page, trained_daily
from backend.services.workspace import WorkspaceError

ROOT = DATA_ROOT
SARIMA_FILE = ROOT / 'outputs/daily_research/sarima_daily_20261214/predictions.csv'
PROSPECTIVE_FILE = ROOT / 'data/prospective/scores.csv'
PROSPECTIVE_PROTOCOL = 'PROSPECTIVE_DAILY_2026_27_V2'
STATISTIC = {'h07': 'at_07h', 'peak2': 'daily_max', 'morning': 'bulletin_max'}
ALERT_G_L = 4.0
CLOSE_G_L = 0.5


def _number(text):
    try:
        value = float(text)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def pair_stats(pairs):
    """pairs: dicts with observed, predicted, persistence. Persistence is compared on the same pairs only."""
    paired = [p for p in pairs if p.get('persistence') is not None]
    n = len(paired)
    if not n:
        return dict(n=0)
    ys = [p['observed'] for p in paired]
    fs = [p['predicted'] for p in paired]
    errors = [f - y for f, y in zip(fs, ys)]
    mean_y, mean_f = sum(ys) / n, sum(fs) / n
    sxy = sum((y - mean_y) * (f - mean_f) for y, f in zip(ys, fs))
    sxx = sum((y - mean_y) ** 2 for y in ys)
    syy = sum((f - mean_f) ** 2 for f in fs)
    return dict(
        n=n,
        mae=sum(abs(e) for e in errors) / n,
        rmse=math.sqrt(sum(e * e for e in errors) / n),
        bias=sum(errors) / n,
        r=sxy / math.sqrt(sxx * syy) if sxx > 0 and syy > 0 else None,
        share_within_0_5=sum(abs(e) <= CLOSE_G_L for e in errors) / n,
        missed_4=sum(y >= ALERT_G_L > f for y, f in zip(ys, fs)),
        false_4=sum(f >= ALERT_G_L > y for y, f in zip(ys, fs)),
        persistence_mae=sum(abs(p['persistence'] - p['observed']) for p in paired) / n,
    )


@lru_cache(maxsize=6)
def _evaluation_rows(run, checksum, kind):
    raw = (Path(run) / f'evaluation_{kind}_RF.csv.gz').read_bytes()
    if hashlib.sha256(raw).hexdigest() != checksum:
        raise WorkspaceError(503, 'Tệp đánh giá của mô hình không khớp checksum.')
    table = {}
    for row in csv.DictReader(io.StringIO(gzip.decompress(raw).decode('utf-8'))):
        if row['scenario'] == 'NATURAL':
            table.setdefault((row['station_id'], int(row['h'])), []).append(row)
    return table


@lru_cache(maxsize=2)
def _sarima_rows(path, mtime):
    table = {}
    with open(path, encoding='utf-8', newline='') as stream:
        for row in csv.DictReader(stream):
            value = _number(row.get('pred'))
            if value is not None:
                table[row['kind'], row['station_id'], int(row['h']), row['target_date'], row['variant']] = value
    return table


def _sarima_lookup(kind, station_id, h, variant='S1'):
    if not SARIMA_FILE.is_file():
        return lambda _day: None
    table = _sarima_rows(str(SARIMA_FILE), SARIMA_FILE.stat().st_mtime_ns)
    return lambda day: table.get((kind, station_id, h, day, variant))


def build_pairs(rows, observed_days, internal, date_from=None, date_to=None, sarima=lambda _day: None):
    pairs = []
    for row in rows:
        day = row['target_date']
        if (date_from and day < date_from) or (date_to and day > date_to):
            continue
        if not internal and day not in observed_days:
            continue
        observed, predicted = _number(row['y']), _number(row['pred'])
        if observed is None or predicted is None:
            continue
        persistence = _number(row.get('persistence'))
        if not internal and row.get('origin') not in observed_days:
            persistence = None      # the held value would repeat a reading the guest may not see
        pairs.append(dict(date=day, observed=observed, predicted=predicted, persistence=persistence, sarima=sarima(day)))
    return sorted(pairs, key=lambda p: p['date'])


def _prospective(station_id, h):
    if not PROSPECTIVE_FILE.is_file():
        return dict(n=0)
    errors, held = [], []
    with PROSPECTIVE_FILE.open(encoding='utf-8-sig', newline='') as stream:
        for row in csv.DictReader(stream):
            if (row['station'], row['h'], row['protocol_id']) != (station_id, str(h), PROSPECTIVE_PROTOCOL):
                continue
            if row['label_status'] != 'COMPLETE' or row['eligible'] != 'True':
                continue
            error, persisted = _number(row['abs_error']), _number(row['persistence_abs_error'])
            if error is not None and persisted is not None:
                errors.append(error * 0.0064)
                held.append(persisted * 0.0064)
    if not errors:
        return dict(n=0)
    return dict(n=len(errors), mae=sum(errors) / len(errors), persistence_mae=sum(held) / len(held),
                note='Kiểm định triển vọng 2026-27 (mô hình phục vụ EC ngày), tách riêng khỏi hồi cứu.')


def compare(station_id, kind='h07', h=1, date_from=None, date_to=None, internal=False):
    if kind not in STATISTIC:
        raise WorkspaceError(422, 'Kiểu số đo không được hỗ trợ.')
    data = trained_daily.bundle()
    checksum = data and data['manifest'].get('files', {}).get(f'evaluation_{kind}_RF.csv.gz')
    if not checksum:
        return dict(status='NOT_AVAILABLE', message='Chưa có bộ đánh giá của mô hình đang phục vụ.')
    rows = _evaluation_rows(data['run'], checksum, kind).get((station_id, h), [])
    observed_days = {} if internal else station_page._salinity_days(station_id, internal, STATISTIC[kind], 'value_native')[0]
    pairs = build_pairs(rows, observed_days, internal, date_from, date_to, _sarima_lookup(kind, station_id, h))
    by_horizon = []
    for lead in range(1, 8):
        lead_rows = _evaluation_rows(data['run'], checksum, kind).get((station_id, lead), [])
        stats = pair_stats(build_pairs(lead_rows, observed_days, internal, date_from, date_to))
        if stats['n']:
            by_horizon.append(dict(h=lead, **stats))
    gate = trained_daily._gate_table(data['run'], data['manifest_json'], kind, 'RF').get((h, station_id))
    with_sarima = [dict(p, predicted=p['sarima']) for p in pairs if p['sarima'] is not None]
    return dict(
        status='OK' if pairs else 'NO_PAIRS', station_id=station_id, kind=kind, h=h, unit='g/L',
        run_id=Path(data['run']).name, source='Hồi cứu trên tập kiểm tra của mô hình đang phục vụ',
        pairs=pairs, stats=pair_stats(pairs), by_horizon=by_horizon,
        sarima_stats=pair_stats(with_sarima) if with_sarima else None,
        serving=dict(use_model=gate['use_model'], reason=gate['reason']) if gate else dict(use_model=False, reason='NOT_EVALUATED'),
        prospective=_prospective(station_id, h) if internal else None,
    )
