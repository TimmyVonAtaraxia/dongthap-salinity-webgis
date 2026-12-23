"""Independent Sông Tiền salinity analysis: monthly T1-T12 dynamics and longitudinal chainage profiles.

Read-only analytics over verified station observations, RF predictions, and optional Tier 2 river-axis reference.
Never invents missing months or extrapolates outside observed anchors.
"""
from __future__ import annotations

from collections import defaultdict
import csv
from functools import lru_cache
from pathlib import Path

from backend.paths import DATA_ROOT
from backend.services import spatial_simulation, station_page
from backend.services import station_research as research
from backend.services.workspace import WorkspaceError

ROOT = DATA_ROOT
TIEN_SYSTEM = 'CUA_TIEU_SONG_TIEN'
THRESHOLDS_G_L = (1.0, 4.0)
DEFAULT_TREND_STATIONS = (
    'VAM_KENH', 'LONG_HAI', 'VAM_GIONG', 'HOADINH',
    'TAN_MY_CHANH', 'MYTHO', 'CAU_TRUONG_CHINH_TRI', 'CHOLACH',
)
AVAILABLE_YEARS = ('all', '2026', '2025', '2024', '2023', '2022', '2021')
TREND_STATISTICS = ('at_07h', 'daily_max', 'bulletin_max', 'app_daily_max')
# the page offers two kinds only; the notices' max is folded into the two-peak max (unified display convention)
TREND_MENU = ('at_07h', 'daily_max')
STATISTIC_LABELS = {
    'at_07h': 'Độ mặn 07h',
    'daily_max': 'Cực đại 2 đỉnh (gồm cực đại theo bản tin)',
    'bulletin_max': 'Cực đại theo bản tin',
    'app_daily_max': 'Cực đại ngày theo app ĐBSCL V2 (chưa xác minh)',
}
MONTH_AGG_LABEL = {
    'bulletin_max': 'Cực đại lớn nhất ghi nhận trong tháng',
    'app_daily_max': 'Cực đại lớn nhất ghi nhận trong tháng (app)',
}
RF_STATUS = {
    'at_07h': ('AVAILABLE', 'RF dự báo đúng đại lượng độ mặn 07h (h07).'),
    'daily_max': ('AVAILABLE', 'RF dự báo đúng đại lượng cực đại ngày theo đỉnh triều (peak2).'),
    'bulletin_max': ('NOT_TRAINED', 'Chưa có mô hình RF cho cực đại theo bản tin; chỉ hiển thị số đo.'),
    'app_daily_max': ('NOT_TRAINED', 'Chưa có mô hình RF cho cực đại ngày theo app (cảm biến liên tục); chỉ hiển thị số đọc từ app.'),
}
NOTICES_DATASET = 'tiengiang_dry_notices_20261129'
# same operator notices fetched 10/12/2026 for 2022, 2023, 2025 and 2026 (internal only)
NOTICE_DATASETS = frozenset({NOTICES_DATASET, 'tiengiang_gap_notices_20261210'})
NOTICE_WINDOWS_FILE = ROOT / 'data/derived/tiengiang_notice_windows_20261210/notice_windows.csv'
SOURCE_LABELS = {
    NOTICES_DATASET: 'Thông báo mặn – Cty KTCTTL Tiền Giang',
    'tiengiang_dry_bulletins_20261129': 'Bản tin mặn – Cty KTCTTL Tiền Giang',
    'tiengiang_live_2026_27': 'Bản tin mặn – Cty KTCTTL Tiền Giang (thu thập 2026–27)',
    'tiengiang_gap_notices_20261210': 'Thông báo mặn – Cty KTCTTL Tiền Giang (bổ sung 10/12/2026)',
    'tiengiang_gap_bulletins_20261210': 'Bản tin mặn – Cty KTCTTL Tiền Giang (bổ sung 10/12/2026)',
    'app_dbscl_v2_hist_20261208': 'App Thủy Lợi ĐBSCL V2 (SIWRR) – đọc tooltip biểu đồ',
    'app_dbscl_v2_batch2_20261208': 'App Thủy Lợi ĐBSCL V2 (SIWRR) – đọc lại tooltip (đợt 2)',
}


def _fmt_day(iso: str) -> str:
    return f'{iso[8:10]}/{iso[5:7]}/{iso[:4]}' if iso else ''


@lru_cache(maxsize=2)
def _notice_windows(path_str: str, mtime_ns: int) -> dict[str, dict]:
    with open(path_str, encoding='utf-8', newline='') as stream:
        return {row['reporting_date']: row for row in csv.DictReader(stream)}


def notice_window_label(day: str) -> tuple[str, str]:
    """(status, label) of the measuring window behind a notice value reported for `day`."""
    try:
        windows = _notice_windows(str(NOTICE_WINDOWS_FILE), NOTICE_WINDOWS_FILE.stat().st_mtime_ns)
    except OSError:
        windows = {}
    row = windows.get(day)
    if row and row['window_kind'] == 'WINDOW_STATED':
        return 'VERIFIED', (f"{row['window_start_clock']} {_fmt_day(row['window_start_date'])} – "
                            f"{row['window_end_clock']} {_fmt_day(row['window_end_date'])}")
    if row and row['window_kind'] == 'END_ONLY':
        return 'UNVERIFIED', f"Khoảng đo chưa xác minh (bản tin chỉ ghi “đến sáng ngày {_fmt_day(row['window_end_date'])}”)"
    return 'UNVERIFIED', 'Khoảng đo chưa xác minh'


def _supplement_row(station_id: str, day: str, dataset: str) -> dict | None:
    for row in research.snapshot()['by_unit'].get(station_id, []):
        if row.get('supplement') and row['day'] == day and row['source_dataset'] == dataset:
            return row
    return None


def _provenance(station_id: str, day: str | None, dataset: str | None) -> dict:
    empty = {'obs_max_day': None, 'obs_max_source': None, 'obs_max_window': None, 'obs_max_window_status': None,
             'obs_max_evidence': None, 'obs_max_quality': None}
    if not day:
        return empty
    out = dict(empty, obs_max_day=day, obs_max_source=SOURCE_LABELS.get(dataset, dataset))
    if dataset in NOTICE_DATASETS:
        status, label = notice_window_label(day)
        out.update(obs_max_window=label, obs_max_window_status=status)
    elif dataset and dataset.startswith('app_dbscl_v2_'):
        row = _supplement_row(station_id, day, dataset) or {}
        out.update(obs_max_window=f'Cả ngày {_fmt_day(day)} (app chỉ ghi ngày, không ghi giờ đỉnh)', obs_max_window_status='DAY_ONLY',
                   obs_max_evidence=row.get('evidence_ref'), obs_max_quality=row.get('quality_flag'))
    return out


def _tien_stations() -> list[dict]:
    stations = [
        s for s in research.snapshot()['stations'].values()
        if s.get('river_system') == TIEN_SYSTEM and s.get('chainage_km') is not None
    ]
    return sorted(stations, key=lambda s: float(s['chainage_km']))


def _filter_year(day_map: dict[str, tuple[float, str]], year: str) -> dict[str, tuple[float, str]]:
    if year == 'all':
        return day_map
    prefix = f'{year}-'
    return {d: v for d, v in day_map.items() if d.startswith(prefix)}


def _agg_values(vals: list[float]) -> tuple[float | None, float | None, int]:
    if not vals:
        return None, None, 0
    return round(max(vals), 3), round(sum(vals) / len(vals), 3), len(vals)


def _trend_days(station_id: str, internal: bool, statistic: str):
    """Observed days for the Tiền charts; for daily_max the notices' max joins the two tidal peaks, highest value per day."""
    days, held = station_page._salinity_days(station_id, internal, statistic, 'value_native')
    if statistic != 'daily_max':
        return days, held
    notice_days, notice_held = station_page._salinity_days(station_id, internal, 'bulletin_max', 'value_native')
    merged = dict(days)
    for day, (value, source) in notice_days.items():
        if day not in merged or value > merged[day][0]:
            merged[day] = (value, source)
    return merged, {d for d in held | notice_held if d not in merged}


def monthly_trends(internal: bool, year: str = 'all', statistic: str = 'at_07h') -> dict:
    """Monthly salinity dynamics (T1..T12) across Sông Tiền stations with 1 g/L and 4 g/L thresholds."""
    if year not in AVAILABLE_YEARS:
        raise WorkspaceError(422, f'year phải thuộc {AVAILABLE_YEARS}.')
    if statistic not in TREND_STATISTICS:
        raise WorkspaceError(422, f'statistic phải thuộc {TREND_STATISTICS}.')

    stations_out = []
    for st in _tien_stations():
        sid = st['station_id']
        obs_all, held_all = _trend_days(sid, internal, statistic)
        obs = _filter_year(obs_all, year)
        rf = _filter_year(station_page._rf_daily_map(sid, statistic, internal), year)
        held = {d for d in held_all if year == 'all' or d.startswith(f'{year}-')}

        obs_by_m: dict[int, list[float]] = defaultdict(list)
        peak_by_m: dict[int, tuple[float, str, str]] = {}
        rf_by_m: dict[int, list[float]] = defaultdict(list)
        held_by_m: set[int] = set()
        for day, (val, dataset) in sorted(obs.items()):
            m = int(day[5:7])
            obs_by_m[m].append(val)
            if m not in peak_by_m or val > peak_by_m[m][0]:
                peak_by_m[m] = (val, day, dataset)
        for day, (val, _) in rf.items():
            rf_by_m[int(day[5:7])].append(val)
        for day in held:
            held_by_m.add(int(day[5:7]))

        months = []
        for m in range(1, 13):
            obs_max, obs_avg, obs_days = _agg_values(obs_by_m.get(m, []))
            rf_max, rf_avg, rf_days = _agg_values(rf_by_m.get(m, []))
            if obs_days > 0 and rf_days > 0:
                flag = 'OBSERVED_AND_RF'
            elif obs_days > 0:
                flag = 'OBSERVED_ONLY'
            elif m in held_by_m:
                flag = 'WITHHELD'
            elif rf_days > 0:
                flag = 'RF_FORECAST_ONLY'
            else:
                flag = 'NO_DATA'
            months.append({
                'month': m,
                'label': f'T{m}',
                'obs_max_g_l': obs_max,
                'obs_avg_g_l': obs_avg,
                'obs_days': obs_days,
                'rf_max_g_l': rf_max,
                'rf_avg_g_l': rf_avg,
                'rf_days': rf_days,
                'source_flag': flag,
                **_provenance(sid, *(peak_by_m[m][1:] if m in peak_by_m else (None, None))),
            })

        stations_out.append({
            'station_id': sid,
            'name': st['name'],
            'chainage_km': round(float(st['chainage_km']), 2),
            'has_observed': any(m['obs_days'] > 0 for m in months),
            'has_rf': any(m['rf_days'] > 0 for m in months),
            'months': months,
        })

    return {
        'river_system': TIEN_SYSTEM,
        'year': year,
        'available_years': list(AVAILABLE_YEARS),
        'statistic': statistic,
        'statistic_label': STATISTIC_LABELS[statistic],
        'month_aggregate_label': MONTH_AGG_LABEL.get(statistic, 'Cực đại tháng'),
        'available_statistics': [{'id': s, 'label': STATISTIC_LABELS[s]} for s in TREND_MENU],
        'rf_status': {'status': RF_STATUS[statistic][0], 'note': RF_STATUS[statistic][1],
                      'target': station_page.RF_TARGET_BY_STATISTIC.get(statistic)},
        'thresholds_g_l': list(THRESHOLDS_G_L),
        'default_station_ids': [sid for sid in DEFAULT_TREND_STATIONS if any(s['station_id'] == sid for s in stations_out)],
        'stations': stations_out,
        'note': 'Tổng hợp theo từng tháng (T1–T12) từ số đo bản tin thực tế và dự báo RF (nếu có); tháng không có số đo giữ NULL, không nội suy bịa số liệu.',
    }


def _crossing_km(points: list[tuple[float, float]], threshold: float) -> float | None:
    """Linearly interpolate mouth-to-inland chainage_km where salinity crosses below threshold."""
    if len(points) < 2:
        return None
    downward = []
    any_cross = []
    for (km0, v0), (km1, v1) in zip(points, points[1:]):
        if v0 == v1:
            continue
        if v0 >= threshold >= v1:
            ratio = (threshold - v0) / (v1 - v0)
            if 0.0 <= ratio <= 1.0:
                downward.append(round(km0 + ratio * (km1 - km0), 2))
        elif v0 <= threshold <= v1:
            ratio = (threshold - v0) / (v1 - v0)
            if 0.0 <= ratio <= 1.0:
                any_cross.append(round(km0 + ratio * (km1 - km0), 2))
    if downward:
        return max(downward)
    return max(any_cross) if any_cross else None


def _simulation_reference_curve(year: str, month: int) -> list[dict]:
    if year == 'all':
        return []
    ym = f'{year}-{month:02d}'
    try:
        frame = spatial_simulation.simulation_frame(ym)
    except Exception:
        return []
    samples: dict[float, float] = {}
    for feat in frame.get('river_segments') or []:
        p = feat.get('properties') or {}
        for km_axis, ec in (
            (p.get('chainage_start_km'), p.get('start_ec_mS_m')),
            (p.get('chainage_km'), p.get('ec_mS_m')),
            (p.get('chainage_end_km'), p.get('end_ec_mS_m')),
        ):
            if km_axis is not None and ec is not None and 0.0 <= float(km_axis) <= 175.0:
                mouth_km = round(175.0 - float(km_axis), 2)
                samples[mouth_km] = round(float(ec) * 0.0064, 3)
        for stop in p.get('ec_stops') or []:
            ks = p.get('chainage_start_km')
            ke = p.get('chainage_end_km')
            frac = stop.get('fraction')
            ec_s = stop.get('ec_mS_m')
            if ks is not None and ke is not None and frac is not None and ec_s is not None:
                axis_km = float(ks) + (float(ke) - float(ks)) * float(frac)
                mouth_km = round(175.0 - axis_km, 2)
                samples[mouth_km] = round(float(ec_s) * 0.0064, 3)
    return [{'chainage_km': km, 'salinity_g_l': val} for km, val in sorted(samples.items()) if km <= 90.0]


def longitudinal_profile(
    internal: bool,
    year: str = '2025',
    month: int = 3,
    metric: str = 'max',
    statistic: str = 'at_07h',
) -> dict:
    """Longitudinal Sông Tiền salinity profile along mouth-based chainage_km for a given year and month."""
    if year not in AVAILABLE_YEARS:
        raise WorkspaceError(422, f'year phải thuộc {AVAILABLE_YEARS}.')
    if not 1 <= month <= 12:
        raise WorkspaceError(422, 'month phải từ 1 đến 12.')
    if metric not in ('max', 'avg'):
        raise WorkspaceError(422, 'metric phải là max hoặc avg.')
    if statistic not in TREND_STATISTICS:
        raise WorkspaceError(422, f'statistic phải thuộc {TREND_STATISTICS}.')

    stations_out = []
    obs_points: list[tuple[float, float]] = []
    for st in _tien_stations():
        sid = st['station_id']
        km = round(float(st['chainage_km']), 2)
        obs = _filter_year(_trend_days(sid, internal, statistic)[0], year)
        rf = _filter_year(station_page._rf_daily_map(sid, statistic, internal), year)

        obs_vals = [val for day, (val, _) in obs.items() if int(day[5:7]) == month]
        rf_vals = [val for day, (val, _) in rf.items() if int(day[5:7]) == month]

        obs_max, obs_avg, obs_days = _agg_values(obs_vals)
        rf_max, rf_avg, rf_days = _agg_values(rf_vals)
        chosen_obs = obs_max if metric == 'max' else obs_avg
        if chosen_obs is not None:
            obs_points.append((km, chosen_obs))

        stations_out.append({
            'station_id': sid,
            'name': st['name'],
            'chainage_km': km,
            'obs_max_g_l': obs_max,
            'obs_avg_g_l': obs_avg,
            'obs_days': obs_days,
            'rf_max_g_l': rf_max,
            'rf_avg_g_l': rf_avg,
            'rf_days': rf_days,
        })

    km_4 = _crossing_km(obs_points, 4.0)
    km_1 = _crossing_km(obs_points, 1.0)
    peak_row = max((s for s in stations_out if (s['obs_max_g_l'] if metric == 'max' else s['obs_avg_g_l']) is not None),
                   key=lambda s: s['obs_max_g_l'] if metric == 'max' else s['obs_avg_g_l'],
                   default=None)

    return {
        'river_system': TIEN_SYSTEM,
        'year': year,
        'month': month,
        'month_label': f'Tháng {month}',
        'metric': metric,
        'statistic': statistic,
        'statistic_label': STATISTIC_LABELS[statistic],
        'rf_status': {'status': RF_STATUS[statistic][0], 'note': RF_STATUS[statistic][1],
                      'target': station_page.RF_TARGET_BY_STATISTIC.get(statistic)},
        'thresholds_g_l': list(THRESHOLDS_G_L),
        'stations': stations_out,
        'intrusion_km': {
            'threshold_4gl_km': km_4,
            'threshold_1gl_km': km_1,
        },
        'simulation_reference_curve': _simulation_reference_curve(year, month),
        'summary': {
            'observed_stations': len(obs_points),
            'total_stations': len(stations_out),
            'peak_station_id': peak_row['station_id'] if peak_row else None,
            'peak_station_name': peak_row['name'] if peak_row else None,
            'peak_salinity_g_l': (peak_row['obs_max_g_l'] if metric == 'max' else peak_row['obs_avg_g_l']) if peak_row else None,
        },
        'note': 'Mặt cắt dọc Sông Tiền tính từ cửa Tiểu (0 km) ngược lên thượng lưu (km). Ranh xâm nhập 1 g/L và 4 g/L nội suy tuyến tính giữa hai trạm thực đo kề nhau, không ngoại suy.',
    }
