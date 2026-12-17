"""Serve two-stage 2-hourly tidal salinity forecasts for Cửa Tiểu – Sông Tiền; never fits in HTTP requests."""
from __future__ import annotations

import csv
from datetime import date, datetime, timedelta
from functools import lru_cache
import hashlib
import io
import json
import math
from pathlib import Path

import joblib
import numpy as np

from backend.paths import DATA_ROOT
from backend.services import station_research, trained_daily
from backend.services.workspace import WorkspaceError

ROOT = DATA_ROOT
RUN_DIR = ROOT / 'runs/intraday_2h/20261212T_INTRADAY_SHAPE_V1'
TIDE_CSV = ROOT / 'data/external/fes2022b_mouths_20261129/hourly_tide.csv'
DIRECT_STATIONS = frozenset(('VAM_KENH', 'HOA_BINH', 'AN_DINH'))
ODD_HOURS = (1, 3, 5, 7, 9, 11, 13, 15, 17, 19, 21, 23)


def _infer_rows(result):
    """trained_daily._infer returns {'rows': [...], 'meteo_source': ...}; older runs returned the row list itself."""
    return result['rows'] if isinstance(result, dict) else result


@lru_cache(maxsize=1)
def _model_bundle() -> tuple[dict, object]:
    manifest_path = RUN_DIR / 'manifest.json'
    if not manifest_path.is_file():
        raise WorkspaceError(503, 'Chưa có mô hình sóng 2 giờ.')
    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    model_path = RUN_DIR / manifest['model_file']
    raw = model_path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != manifest['model_sha256']:
        raise WorkspaceError(503, 'Checksum mô hình sóng 2 giờ không khớp.')
    payload = joblib.load(io.BytesIO(raw))
    return manifest, payload['model']


@lru_cache(maxsize=1)
def _tide_series() -> tuple[dict[tuple[str, int], float], dict[str, tuple[float, float, float]]]:
    hourly: dict[tuple[str, int], float] = {}
    by_day: dict[str, list[float]] = {}
    with TIDE_CSV.open('r', encoding='utf-8-sig', newline='') as f:
        for r in csv.DictReader(f):
            if r.get('station_id') != 'FES_CUA_TIEU':
                continue
            ts = r.get('observation_time') or ''
            if len(ts) < 13:
                continue
            day_str, hour = ts[:10], int(ts[11:13])
            val = float(r['value'])
            hourly[(day_str, hour)] = val
            by_day.setdefault(day_str, []).append(val)
    daily = {d: (max(vs), max(vs) - min(vs), min(vs)) for d, vs in by_day.items()}
    return hourly, daily


def _tide_at(hourly: dict[tuple[str, int], float], dt: datetime, default: float = 0.0) -> float:
    return hourly.get((dt.date().isoformat(), dt.hour), default)


def _freshwater_windows(hours: list[int]) -> list[str]:
    if not hours:
        return []
    runs: list[list[int]] = [[hours[0]]]
    for h in hours[1:]:
        if h - runs[-1][-1] == 2:
            runs[-1].append(h)
        else:
            runs.append([h])
    return [f'{r[0]:02d}:00–{r[-1]:02d}:00' if len(r) > 1 else f'{r[0]:02d}:00' for r in runs]


def _pick_station_peak(
    day_records: list[tuple[str, float, bool]],
    station_id: str,
    chainage_km: float,
    stations: dict,
) -> tuple[float, str, bool] | None:
    pts: list[tuple[float, float, bool]] = []
    for sid, pred, own_missing in day_records:
        if sid == station_id:
            return max(0.0, float(pred)), 'DIRECT_DAILY_V2_PEAK2', bool(own_missing)
        st = stations.get(sid) or {}
        if st.get('river_system') == 'CUA_TIEU_SONG_TIEN' and st.get('chainage_km') is not None:
            pts.append((float(st['chainage_km']), float(pred), bool(own_missing)))
    left = [p for p in pts if p[0] <= chainage_km]
    right = [p for p in pts if p[0] >= chainage_km]
    if not left or not right:
        return None
    c0, p0, m0 = max(left, key=lambda x: x[0])
    c1, p1, m1 = min(right, key=lambda x: x[0])
    val = p0 if abs(c1 - c0) < 1e-6 else p0 + (p1 - p0) * (chainage_km - c0) / (c1 - c0)
    return max(0.0, float(val)), 'INTERPOLATED_DAILY_PEAK2', bool(m0 or m1)


def _resolve_stage1_peaks(
    station_id: str, chainage_km: float, stations: dict
) -> tuple[str, dict[str, tuple[float, int, str, bool]]]:
    bundle = trained_daily.bundle()
    if not bundle:
        raise WorkspaceError(503, 'Chưa có dự báo ngày DIRECT_DAILY_V2.')
    future = bundle['future']
    today_d = trained_daily.today()
    today_iso = today_d.isoformat()

    future_by_day: dict[str, list[tuple[str, float, bool]]] = {}
    for r in future.get('records', []):
        if r.get('target_type') == 'peak2' and r.get('family') == 'RF' and r.get('pred') is not None:
            future_by_day.setdefault(r['valid_date'], []).append(
                (r['station_id'], float(r['pred']), bool(r.get('own_history_missing')))
            )

    peaks_by_day: dict[str, tuple[float, int, str, bool]] = {}

    # Hôm nay (h=0): dùng future.json nếu đã có, không thì suy luận từ hôm qua (lead=1)
    today_recs = future_by_day.get(today_iso)
    if today_recs is None:
        yday_iso = (today_d - timedelta(days=1)).isoformat()
        inf_yday = trained_daily._infer(bundle['run'], bundle['manifest_json'], yday_iso, 'peak2', 'RF', 'deployment')
        today_recs = [(r['station_id'], float(r['pred']), bool(r.get('own_history_missing'))) for r in _infer_rows(inf_yday) if r['h'] == 1 and r.get('pred') is not None]
    picked_today = _pick_station_peak(today_recs, station_id, chainage_km, stations)
    if picked_today is not None:
        peaks_by_day[today_iso] = (picked_today[0], 0, picked_today[1], picked_today[2])

    # N+1..N+7 tính từ today() (Asia/Ho_Chi_Minh); dùng cache future.json nếu phát hành đúng hôm nay, không thì _infer theo today()
    if future.get('issue_date') == today_iso:
        for h in range(1, 8):
            vd = (today_d + timedelta(days=h)).isoformat()
            picked = _pick_station_peak(future_by_day.get(vd, []), station_id, chainage_km, stations)
            if picked is not None:
                peaks_by_day[vd] = (picked[0], h, picked[1], picked[2])
    else:
        inf_today = trained_daily._infer(bundle['run'], bundle['manifest_json'], today_iso, 'peak2', 'RF', 'deployment')
        by_h: dict[int, list[tuple[str, float, bool]]] = {}
        for r in _infer_rows(inf_today):
            if r.get('pred') is None:
                continue
            by_h.setdefault(int(r['h']), []).append(
                (r['station_id'], float(r['pred']), bool(r.get('own_history_missing')))
            )
        for h in range(1, 8):
            vd = (today_d + timedelta(days=h)).isoformat()
            picked = _pick_station_peak(by_h.get(h, []), station_id, chainage_km, stations)
            if picked is not None:
                peaks_by_day[vd] = (picked[0], h, picked[1], picked[2])

    return today_iso, peaks_by_day


def intraday_curve(station_id: str, day: str | None = None) -> dict:
    snapshot = station_research.snapshot()
    stations = snapshot['stations']
    st = stations.get(station_id)
    if not st:
        raise WorkspaceError(404, f'Không tìm thấy trạm {station_id}.')
    ch = st.get('chainage_km')
    if st.get('river_system') != 'CUA_TIEU_SONG_TIEN' or ch is None or not (1.5 <= float(ch) <= 38.0):
        return {
            'status': 'NOT_SUPPORTED',
            'station_id': station_id,
            'reason': 'Chỉ hỗ trợ tuyến Sông Tiền – Cửa Tiểu trong đoạn 1,85–37,39 km (Vàm Kênh → An Định).',
        }
    chainage_km = float(ch)
    today_iso, peaks_by_day = _resolve_stage1_peaks(station_id, chainage_km, stations)
    available_days = sorted(peaks_by_day)
    if not available_days:
        return {'status': 'NOT_AVAILABLE', 'station_id': station_id, 'reason': 'Chưa có dự báo đỉnh ngày để dựng sóng 2 giờ.'}
    target_day = day or (today_iso if today_iso in peaks_by_day else available_days[0])
    if target_day not in peaks_by_day:
        raise WorkspaceError(422, f'Ngày {target_day} nằm ngoài cửa sổ dự báo ({available_days[0]}..{available_days[-1]}).')

    manifest, model = _model_bundle()
    hourly, daily_tide = _tide_series()
    stage1_peak, horizon, peak_source, own_missing = peaks_by_day[target_day]
    tmax, trange, tmin = daily_tide.get(target_day, (0.0, 1.0, 0.0))
    d_obj = date.fromisoformat(target_day)
    doy_ang = 2 * math.pi * d_obj.timetuple().tm_yday / 365.25
    feat_names = manifest['features']

    rows = []
    tides = []
    for hr in ODD_HOURS:
        dt = datetime(d_obj.year, d_obj.month, d_obj.day, hr)
        t_cur = _tide_at(hourly, dt)
        t_lag2 = _tide_at(hourly, dt - timedelta(hours=2), t_cur)
        t_lag4 = _tide_at(hourly, dt - timedelta(hours=4), t_lag2)
        t_lag6 = _tide_at(hourly, dt - timedelta(hours=6), t_lag4)
        t_lead2 = _tide_at(hourly, dt + timedelta(hours=2), t_cur)
        h_ang = 2 * math.pi * hr / 24.0
        fmap = {
            'tide_t': t_cur, 'tide_norm_day': (t_cur - tmin) / max(trange, 1.0), 'dtide_2h': t_cur - t_lag2,
            'hour_sin': math.sin(h_ang), 'hour_cos': math.cos(h_ang), 'chainage_km': chainage_km,
            'tide_lag2': t_lag2, 'tide_lag4': t_lag4, 'tide_lag6': t_lag6,
            'dtide_lead2': t_lead2 - t_cur, 'tide_range_day': trange, 'tide_max_day': tmax,
            's_max_level': stage1_peak, 'sin_doy': math.sin(doy_ang), 'cos_doy': math.cos(doy_ang),
        }
        rows.append([fmap[k] for k in feat_names])
        tides.append(t_cur)

    ratios = np.clip(model.predict(np.asarray(rows, dtype=float)), 0.0, 1.0)
    points = []
    fw_hours = []
    for hr, r_hat, t_cm in zip(ODD_HOURS, ratios, tides):
        sal = round(stage1_peak * float(r_hat), 2)
        if sal < 1.0:
            fw_hours.append(hr)
        points.append({
            'hour': hr, 'time': f'{hr:02d}:00', 'ratio': round(float(r_hat), 4),
            'salinity_g_L': sal, 'ec_mS_m': round(sal / 0.0064, 1), 'tide_cm': round(float(t_cm), 1),
        })

    is_direct = station_id in DIRECT_STATIONS
    v23 = manifest.get('validation_2023', {})
    return {
        'status': 'AVAILABLE',
        'station_id': station_id,
        'station_name': st.get('name', station_id),
        'chainage_km': round(chainage_km, 3),
        'mode': 'DIRECT_TRAINED' if is_direct else 'CHAINAGE_INTERPOLATED',
        'label': 'Dự báo sóng 2h (theo triều FES)' if is_direct else 'Dự báo sóng 2h (nội suy tuyến)',
        'peak_source': peak_source,
        'today': today_iso,
        'issue_date': today_iso,
        'own_history_missing': own_missing,
        'target_day': target_day,
        'horizon': horizon,
        'available_days': available_days,
        'stage1_peak_g_L': round(stage1_peak, 2),
        'points': points,
        'freshwater_hours': fw_hours,
        'freshwater_windows': _freshwater_windows(fw_hours),
        'validation_2023': {
            'oracle_saline_mae_g_L': (v23.get('oracle_saline') or {}).get('salinity_2h_MAE'),
            'end_to_end_d1_mae_g_L': ((v23.get('end_to_end_all_2023') or {}).get('1') or {}).get('salinity_2h_MAE'),
            'loso_hoabinh_mae_g_L': ((manifest.get('loso_hoabinh_2023') or {}).get('saline_2023') or {}).get('salinity_2h_MAE'),
        },
        'honesty_note': (
            'Đường cong mặn 2 giờ ước tính theo pha triều thiên văn FES2022b (tham khảo), không phải số đo cảm biến thời gian thực.'
            if is_direct else
            'Hình sóng 2 giờ nội suy theo khoảng cách sông giữa Vàm Kênh – Hòa Bình – An Định (chưa có đo 2 giờ kiểm chứng tại trạm).'
        ),
    }
