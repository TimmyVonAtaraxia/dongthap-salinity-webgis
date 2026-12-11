"""Compute empirical daily salinity P90 reference presets from ec_unified_20261210.

Keeps the active RuleProfile default (60.42 mS/m) unchanged and writes versioned
station daily P90 references capped at 125.0 mS/m (80% of 156.25 mS/m exterior limit)
to ``data/models/gate_alert_reference_daily_20261210.json``.
"""
from __future__ import annotations

import csv
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from backend.domain.gate_intake_rules import DEFAULT_PROFILE  # noqa: E402
from backend.services import station_research as research  # noqa: E402

WAREHOUSE = ROOT / 'data/derived/ec_unified_20261210'
OUT = ROOT / 'data/models/gate_alert_reference_daily_20261210.json'

TIEN_DAILY_STATIONS = (
    'VAM_KENH',
    'LONG_HAI',
    'VAM_GIONG',
    'HOADINH',
    'TAN_MY_CHANH',
    'CUARACHBAODINH',
    'DONG_TAM',
    'CAU_TRUONG_CHINH_TRI',
    'CAU_XOAI_HOT',
    'CAU_KIM_SON',
    'APP_MYTHO',
)
SAFETY_CAP_MS_M = round(0.8 * DEFAULT_PROFILE['maxExteriorEcMsM'], 2)  # 125.0 mS/m


def _nearest_rank(sorted_vals: list[float], q: float) -> float:
    idx = max(0, min(len(sorted_vals) - 1, math.ceil(q * len(sorted_vals)) - 1))
    return sorted_vals[idx]


def _summary(ec_values: list[float]) -> dict | None:
    if not ec_values:
        return None
    s = sorted(ec_values)
    p50 = round(_nearest_rank(s, 0.50), 2)
    p75 = round(_nearest_rank(s, 0.75), 2)
    p90 = round(_nearest_rank(s, 0.90), 2)
    return {
        'n': len(s),
        'p50_mS_m': p50,
        'p75_mS_m': p75,
        'p90_mS_m': p90,
        'p90_salinity_g_L': round(p90 * 0.0064, 3),
        'conservative_capped_p90_mS_m': round(min(p90, SAFETY_CAP_MS_M), 2),
        'capped_by_safety_limit': p90 > SAFETY_CAP_MS_M,
    }


def build(out_path: Path = OUT) -> dict:
    manifest = json.loads((WAREHOUSE / 'manifest.json').read_text(encoding='utf-8'))
    csv_path = WAREHOUSE / 'ec_unified.csv'
    csv_bytes = csv_path.read_bytes()
    csv_sha256 = hashlib.sha256(csv_bytes).hexdigest()
    if csv_sha256 != manifest['files']['ec_unified.csv']:
        raise ValueError('ec_unified.csv SHA-256 mismatch against manifest.json')

    snapshot_stations = research.snapshot()['stations']

    by_station_all: dict[str, list[float]] = {sid: [] for sid in TIEN_DAILY_STATIONS}
    by_station_07h: dict[str, list[float]] = {sid: [] for sid in TIEN_DAILY_STATIONS}
    by_station_peak: dict[str, dict[str, list[float]]] = {sid: {} for sid in TIEN_DAILY_STATIONS}

    with csv_path.open(encoding='utf-8-sig', newline='') as stream:
        for row in csv.DictReader(stream):
            sid = row.get('canonical_station') or row.get('unit')
            if sid not in by_station_all:
                continue
            sal_text = (row.get('salinity_g_L') or '').strip()
            if not sal_text:
                continue
            try:
                sal = float(sal_text)
            except ValueError:
                continue
            if not math.isfinite(sal) or sal < 0:
                continue
            ec = sal / 0.0064
            by_station_all[sid].append(ec)
            stat = row.get('statistic') or ''
            if stat == 'fixed_time_07h':
                by_station_07h[sid].append(ec)
            elif stat in ('tidal_peak_am', 'tidal_peak_pm'):
                day = row.get('day') or row.get('observation_date') or ''
                if day:
                    by_station_peak[sid].setdefault(day, []).append(ec)

    stations_out = []
    for sid in TIEN_DAILY_STATIONS:
        all_stats = _summary(by_station_all[sid])
        if not all_stats:
            continue
        meta = snapshot_stations.get(sid, {})
        chainage_km = meta.get('chainage_km')
        name = meta.get('name') or sid
        peak2_vals = [max(vals) for vals in by_station_peak[sid].values() if vals]
        stat_07h = _summary(by_station_07h[sid])
        stat_peak2 = _summary(peak2_vals)
        stations_out.append({
            'station_id': sid,
            'name': name,
            'branch': meta.get('branch') or 'Sông Tiền',
            'chainage_km': chainage_km,
            'ec_kind': 'CONVERTED_FROM_SALINITY',
            **all_stats,
            'by_statistic': {
                **({'fixed_time_07h': stat_07h} if stat_07h else {}),
                **({'daily_max_2peaks': stat_peak2} if stat_peak2 else {}),
            },
        })

    stations_out.sort(key=lambda item: (item['chainage_km'] is None, item['chainage_km'] or 0.0, item['station_id']))

    payload = {
        'schema_version': 1,
        'status': 'REFERENCE_PRESETS_AVAILABLE',
        'generated_at_utc': datetime.now(timezone.utc).isoformat(),
        'active_default_rule_profile_p90_mS_m': DEFAULT_PROFILE['p90ReferenceEcMsM'],
        'active_default_rule_version': DEFAULT_PROFILE['ruleVersion'],
        'safety_cap_mS_m': SAFETY_CAP_MS_M,
        'source': 'data/derived/ec_unified_20261210/ec_unified.csv',
        'source_sha256': csv_sha256,
        'method': 'Nearest-rank empirical P90: sorted values[ceil(0.90*n)-1], EC (mS/m) = salinity (g/L) / 0.0064',
        'safety_rationale': (
            'Bản tin độ mặn ngày chủ yếu thu thập trong các tháng mùa khô (lệch về thời kỳ mặn cao), '
            'nên P90 thực nghiệm thô tại các trạm cửa sông và trung lưu dao động từ 158,44 đến 2.812,50 mS/m. '
            'Để cảnh giác cao (rút thời hạn mẫu từ 6 giờ xuống 2 giờ) luôn kích hoạt trước khi EC ngoài đạt 80% '
            'ngưỡng lấy nước 156,25 mS/m, ngưỡng áp dụng theo trạm được chặn trần an toàn ở 125,0 mS/m; '
            'mặc định toàn hệ thống vẫn giữ mức thận trọng 60,42 mS/m.'
        ),
        'stations': stations_out,
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding='utf-8')
    return payload


if __name__ == '__main__':
    res = build()
    print(json.dumps({'status': res['status'], 'stations': len(res['stations']), 'safety_cap_mS_m': res['safety_cap_mS_m']}, ensure_ascii=False))
