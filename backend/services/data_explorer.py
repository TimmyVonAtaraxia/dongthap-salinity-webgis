"""Self-Service Data Explorer: shared multi-station clean dataset, metadata dictionary, and CSV/Excel exports.

Reuses the cleaned & standardized PostgreSQL/PostGIS + Open-Meteo + FES2022b + salinity pipeline
so irrigation engineers, students, and researchers can query, filter, and download clean tabular data
without touching internal-only pilot staging or restricted MRC raw columns for public visitors.
"""
from __future__ import annotations

import csv
from datetime import date, datetime, timedelta, timezone
import io

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

from backend.services import map_factors, station_page
from backend.services import station_research as research
from backend.services.workspace import WorkspaceError

MAX_STATIONS = 15
MAX_SPAN_DAYS = 1100
MAX_EXPORT_ROWS = 20000
VN = timezone(timedelta(hours=7))

PRESETS = [
    {
        'id': 'song_tien_key',
        'label': '8 trạm trọng điểm Sông Tiền',
        'station_ids': ['VAM_KENH', 'LONG_HAI', 'VAM_GIONG', 'HOADINH', 'TAN_MY_CHANH', 'MYTHO', 'CAU_TRUONG_CHINH_TRI', 'CHOLACH'],
    },
    {
        'id': 'daily_forecast_3',
        'label': '3 trạm dự báo ngày',
        'station_ids': ['VAM_KENH', 'VAM_GIONG', 'RACH_MUONG'],
    },
    {
        'id': 'song_tien_all',
        'label': 'Toàn bộ trạm dọc Sông Tiền',
        'station_ids': [],  # resolved dynamically from snapshot
    },
]

DATA_DICTIONARY = [
    {'key': 'bucket_date', 'label_vi': 'Ngày / Mốc thời gian', 'unit': 'YYYY-MM-DD', 'group': 'basic', 'source': 'Trục thời gian liên tục (UTC+7)', 'licence': 'Công khai', 'public': True, 'description': 'Ngày (hoặc ngày đầu tuần/đầu tháng khi tổng hợp qua DATE_TRUNC).'},
    {'key': 'station_id', 'label_vi': 'Mã trạm', 'unit': '—', 'group': 'basic', 'source': 'Danh mục trạm nghiên cứu', 'licence': 'Công khai', 'public': True, 'description': 'Mã định danh chuẩn hóa của trạm quan trắc.'},
    {'key': 'station_name', 'label_vi': 'Tên trạm', 'unit': '—', 'group': 'basic', 'source': 'Danh mục trạm nghiên cứu', 'licence': 'Công khai', 'public': True, 'description': 'Tên tiếng Việt của trạm quan trắc.'},
    {'key': 'river_system', 'label_vi': 'Hệ sông', 'unit': '—', 'group': 'basic', 'source': 'Liên kết tuyến GRIT', 'licence': 'Công khai', 'public': True, 'description': 'Cửa Tiểu – Sông Tiền, Hàm Luông, hoặc Cửa Đại.'},
    {'key': 'branch', 'label_vi': 'Nhánh sông / Kênh', 'unit': '—', 'group': 'basic', 'source': 'Danh mục trạm', 'licence': 'Công khai', 'public': True, 'description': 'Tên nhánh sông hoặc tuyến kênh đặt trạm.'},
    {'key': 'chainage_km', 'label_vi': 'Khoảng cách từ cửa biển', 'unit': 'km', 'group': 'basic', 'source': 'GRIT + tọa độ v5', 'licence': 'Công khai', 'public': True, 'description': 'Khoảng cách dọc sông tính từ cửa biển ngược lên thượng lưu.'},
    {'key': 'lat', 'label_vi': 'Vĩ độ', 'unit': '°N', 'group': 'basic', 'source': 'WGS84', 'licence': 'Công khai', 'public': True, 'description': 'Vĩ độ trạm (WGS84).'},
    {'key': 'lon', 'label_vi': 'Kinh độ', 'unit': '°E', 'group': 'basic', 'source': 'WGS84', 'licence': 'Công khai', 'public': True, 'description': 'Kinh độ trạm (WGS84).'},
    {'key': 'resolution', 'label_vi': 'Độ phân giải', 'unit': '—', 'group': 'basic', 'source': 'Truy vấn', 'licence': 'Công khai', 'public': True, 'description': 'day (ngày), week (tuần), hoặc month (tháng).'},
    {'key': 'salinity_obs_avg_g_l', 'label_vi': 'Độ mặn đo', 'unit': 'g/L', 'group': 'salinity', 'source': 'Bản tin Tiền Giang / MRC / NCHMF / ODM', 'licence': 'Công khai (giá trị hiển thị)', 'public': True, 'description': 'Độ mặn thực đo trung bình trong mốc; để trống nếu ngày thiếu bản tin, tuyệt đối không bịa 0.'},
    {'key': 'salinity_obs_time', 'label_vi': 'Giờ đo', 'unit': '—', 'group': 'salinity', 'source': 'Theo nguồn', 'licence': 'Công khai', 'public': True, 'description': 'Giờ lấy mẫu theo kiểu số đo đã chọn.'},
    {'key': 'salinity_obs_source', 'label_vi': 'Nguồn', 'unit': '—', 'group': 'salinity', 'source': 'Theo nguồn', 'licence': 'Công khai', 'public': True, 'description': 'Nơi công bố số liệu.'},
    {'key': 'salinity_obs_max_g_l', 'label_vi': 'Độ mặn thực đo (Max)', 'unit': 'g/L', 'group': 'salinity', 'source': 'Bản tin Tiền Giang / MRC / NCHMF / ODM', 'licence': 'Công khai (giá trị hiển thị)', 'public': True, 'description': 'Độ mặn thực đo cực đại trong mốc (ở mức ngày trùng với TB).'},
    {'key': 'ec_obs_avg_mS_m', 'label_vi': 'EC thực đo quy đổi (TB)', 'unit': 'mS/m', 'group': 'salinity', 'source': 'Quy đổi 0,0064 g/L trên 1 mS/m', 'licence': 'Công khai', 'public': True, 'description': 'Độ dẫn điện tương ứng từ độ mặn thực đo (1 g/L ≈ 156,25 mS/m).'},
    {'key': 'salinity_obs_days', 'label_vi': 'Số ngày có đo mặn', 'unit': 'ngày', 'group': 'salinity', 'source': 'Đếm số ngày thực đo', 'licence': 'Công khai', 'public': True, 'description': 'Số ngày thực sự có bản tin đo mặn trong mốc.'},
    {'key': 'salinity_rf_avg_g_l', 'label_vi': 'Dự báo RF (TB)', 'unit': 'g/L', 'group': 'rf', 'source': 'Random Forest DIRECT_DAILY_V2 / M3', 'licence': 'Công khai (giá trị hiển thị)', 'public': True, 'description': 'Độ mặn dự báo trung bình từ mô hình RF, tách riêng hoàn toàn khỏi cột thực đo.'},
    {'key': 'salinity_rf_max_g_l', 'label_vi': 'Dự báo RF (Max)', 'unit': 'g/L', 'group': 'rf', 'source': 'Random Forest DIRECT_DAILY_V2 / M3', 'licence': 'Công khai (giá trị hiển thị)', 'public': True, 'description': 'Độ mặn dự báo RF cực đại trong mốc.'},
    {'key': 'salinity_source_flag', 'label_vi': 'Cờ nguồn độ mặn', 'unit': '—', 'group': 'provenance', 'source': 'Hệ thống kiểm định', 'licence': 'Công khai', 'public': True, 'description': 'OBSERVED_AND_RF / OBSERVED_ONLY / RF_FORECAST_ONLY / NO_SALINITY_DATA.'},
    {'key': 'rf_model_flag', 'label_vi': 'Phiên bản mô hình RF', 'unit': '—', 'group': 'provenance', 'source': 'Registry mô hình', 'licence': 'Công khai', 'public': True, 'description': 'DIRECT_DAILY_V2_RF, RF_M3_HINDCAST, v.v.'},
    {'key': 'tide_max_avg_cm', 'label_vi': 'Triều thiên văn đỉnh (TB)', 'unit': 'cm', 'group': 'tide', 'source': 'FES2022b', 'licence': 'AVISO FES (dẫn xuất ngày)', 'public': True, 'description': 'Trung bình đỉnh triều thiên văn ngày trong mốc (2015–2027).'},
    {'key': 'tide_max_peak_cm', 'label_vi': 'Triều thiên văn đỉnh (Max)', 'unit': 'cm', 'group': 'tide', 'source': 'FES2022b', 'licence': 'AVISO FES (dẫn xuất ngày)', 'public': True, 'description': 'Đỉnh triều thiên văn cao nhất trong mốc.'},
    {'key': 'tide_range_avg_cm', 'label_vi': 'Biên độ triều (TB)', 'unit': 'cm', 'group': 'tide', 'source': 'FES2022b', 'licence': 'AVISO FES (dẫn xuất ngày)', 'public': True, 'description': 'Chênh lệch triều cao nhất – thấp nhất trung bình ngày.'},
    {'key': 'tide_range_peak_cm', 'label_vi': 'Biên độ triều (Max)', 'unit': 'cm', 'group': 'tide', 'source': 'FES2022b', 'licence': 'AVISO FES (dẫn xuất ngày)', 'public': True, 'description': 'Biên độ triều lớn nhất trong mốc.'},
    {'key': 'tide_source', 'label_vi': 'Nguồn triều', 'unit': '—', 'group': 'provenance', 'source': 'FES2022b', 'licence': 'Công khai', 'public': True, 'description': 'Mã nguồn triều thiên văn.'},
    {'key': 'precip_total_mm', 'label_vi': 'Tổng lượng mưa', 'unit': 'mm', 'group': 'meteo', 'source': 'Open-Meteo / ERA5', 'licence': 'CC BY 4.0', 'public': True, 'description': 'Tổng lượng mưa trong mốc (ngày/tuần/tháng).'},
    {'key': 'precip_max_mm', 'label_vi': 'Mưa ngày lớn nhất', 'unit': 'mm', 'group': 'meteo', 'source': 'Open-Meteo / ERA5', 'licence': 'CC BY 4.0', 'public': True, 'description': 'Lượng mưa ngày cực đại trong mốc.'},
    {'key': 'temp_avg_c', 'label_vi': 'Nhiệt độ (TB)', 'unit': '°C', 'group': 'meteo', 'source': 'Open-Meteo / ERA5', 'licence': 'CC BY 4.0', 'public': True, 'description': 'Nhiệt độ không khí 2m trung bình.'},
    {'key': 'temp_max_c', 'label_vi': 'Nhiệt độ (Max)', 'unit': '°C', 'group': 'meteo', 'source': 'Open-Meteo / ERA5', 'licence': 'CC BY 4.0', 'public': True, 'description': 'Nhiệt độ không khí 2m cao nhất.'},
    {'key': 'rh_avg_pct', 'label_vi': 'Độ ẩm tương đối (TB)', 'unit': '%', 'group': 'meteo', 'source': 'Open-Meteo / ERA5', 'licence': 'CC BY 4.0', 'public': True, 'description': 'Độ ẩm không khí 2m trung bình.'},
    {'key': 'rh_max_pct', 'label_vi': 'Độ ẩm tương đối (Max)', 'unit': '%', 'group': 'meteo', 'source': 'Open-Meteo / ERA5', 'licence': 'CC BY 4.0', 'public': True, 'description': 'Độ ẩm không khí 2m cao nhất.'},
    {'key': 'wind_speed_avg_ms', 'label_vi': 'Tốc độ gió (TB)', 'unit': 'm/s', 'group': 'meteo', 'source': 'Open-Meteo / ERA5', 'licence': 'CC BY 4.0', 'public': True, 'description': 'Tốc độ gió 10m trung bình.'},
    {'key': 'wind_speed_max_ms', 'label_vi': 'Tốc độ gió (Max)', 'unit': 'm/s', 'group': 'meteo', 'source': 'Open-Meteo / ERA5', 'licence': 'CC BY 4.0', 'public': True, 'description': 'Tốc độ gió 10m lớn nhất.'},
    {'key': 'wind_dir_deg', 'label_vi': 'Hướng gió chủ đạo', 'unit': '°', 'group': 'meteo', 'source': 'Open-Meteo / ERA5', 'licence': 'CC BY 4.0', 'public': True, 'description': 'Hướng gió thổi TỪ (0° Bắc, 90° Đông, 180° Nam, 270° Tây).'},
    {'key': 'onshore_wind_avg_ms', 'label_vi': 'Gió hướng vào bờ (TB)', 'unit': 'm/s', 'group': 'meteo', 'source': 'Chiếu trục 115° (Open-Meteo)', 'licence': 'CC BY 4.0', 'public': True, 'description': 'Thành phần gió thổi từ biển vào cửa sông (+ đẩy vào, − thổi ra).'},
    {'key': 'onshore_wind_max_ms', 'label_vi': 'Gió hướng vào bờ (Max)', 'unit': 'm/s', 'group': 'meteo', 'source': 'Chiếu trục 115° (Open-Meteo)', 'licence': 'CC BY 4.0', 'public': True, 'description': 'Thành phần gió hướng vào bờ lớn nhất trong mốc.'},
    {'key': 'et0_total_mm', 'label_vi': 'Tổng bốc hơi ET0', 'unit': 'mm', 'group': 'meteo', 'source': 'Open-Meteo FAO ET0', 'licence': 'CC BY 4.0', 'public': True, 'description': 'Tổng lượng bốc hơi tham chiếu FAO trong mốc.'},
    {'key': 'et0_max_mm', 'label_vi': 'Bốc hơi ET0 (Max ngày)', 'unit': 'mm', 'group': 'meteo', 'source': 'Open-Meteo FAO ET0', 'licence': 'CC BY 4.0', 'public': True, 'description': 'Bốc hơi tham chiếu ngày cao nhất trong mốc.'},
    {'key': 'msl_avg_hpa', 'label_vi': 'Khí áp mực biển (TB)', 'unit': 'hPa', 'group': 'meteo', 'source': 'Open-Meteo / ERA5', 'licence': 'CC BY 4.0', 'public': True, 'description': 'Áp suất khí quyển mực biển trung bình.'},
    {'key': 'meteo_source_flag', 'label_vi': 'Nguồn khí tượng', 'unit': '—', 'group': 'provenance', 'source': 'PostgreSQL meteo_etl / CSV', 'licence': 'CC BY 4.0', 'public': True, 'description': 'OPENMETEO_ERA5 / OPENMETEO_FORECAST_SNAPSHOT / OPENMETEO_ARCHIVE_CSV.'},
    {'key': 'q_kratie_m3_s', 'label_vi': 'Lưu lượng Kratie (nội bộ)', 'unit': 'm³/s', 'group': 'hydro_internal', 'source': 'MRC Kratie', 'licence': 'Nội bộ (cần đăng nhập)', 'public': False, 'description': 'Lưu lượng sông Mê Kông tại Kratie; chỉ hiển thị cho tài khoản nhân viên.'},
    {'key': 'wl_tanchau_m', 'label_vi': 'Mực nước Tân Châu (nội bộ)', 'unit': 'm', 'group': 'hydro_internal', 'source': 'MRC Tân Châu', 'licence': 'Nội bộ (cần đăng nhập)', 'public': False, 'description': 'Mực nước sông Tiền tại Tân Châu; chỉ hiển thị cho tài khoản nhân viên.'},
]


# File headers and the one-sentence notes of the 'Ghi chú' sheet; other columns use the dictionary text.
NOTES = {
    'bucket_date': 'Ngày đo, giờ Việt Nam.',
    'station_name': 'Nơi đo.',
    'salinity_obs_avg_g_l': 'Số gam muối trong 1 lít nước; ô trống là không có số đo, không phải bằng 0.',
    'salinity_obs_time': 'Giờ lấy mẫu theo nguồn.',
    'salinity_obs_source': 'Nơi công bố số liệu.',
}
SOURCE_NAMES = (('tiengiang', 'Bản tin Tiền Giang'), ('nambo', 'Bản tin Nam Bộ'), ('nchmf', 'Bản tin Nam Bộ'), ('mrc', 'MRC'), ('odm', 'Open Development Mekong'), ('ria2', 'RIA2'), ('bulletins', 'Bản tin lưu trữ'), ('new_data_search', 'Tư liệu bổ sung 10/2026'), ('esia', 'Báo cáo ĐTM'))


def source_name(raw: str | None) -> str | None:
    if not raw:
        return None
    names = [next((name for key, name in SOURCE_NAMES if key in part.lower()), part) for part in raw.split('; ')]
    return '; '.join(dict.fromkeys(names))


SHORT_HEADERS = {
    'bucket_date': 'Ngày', 'station_name': 'Trạm', 'salinity_obs_avg_g_l': 'Độ mặn đo (g/L)', 'salinity_obs_time': 'Giờ đo',
    'salinity_obs_source': 'Nguồn', 'ec_obs_avg_mS_m': 'EC (mS/m)', 'tide_max_peak_cm': 'Đỉnh triều (m)', 'precip_total_mm': 'Mưa (mm)',
    'temp_avg_c': 'Nhiệt độ (°C)', 'tide_range_peak_cm': 'Biên độ triều (m)',
    'rh_avg_pct': 'Độ ẩm (%)', 'et0_total_mm': 'Bốc hơi (mm)', 'wind_dir_deg': 'Hướng gió (°)', 'wind_speed_avg_ms': 'Tốc độ gió (m/s)',
}


def header(column: dict) -> str:
    if column['key'] in SHORT_HEADERS:
        return SHORT_HEADERS[column['key']]
    unit = 'm' if column['key'].endswith('_cm') else column['unit']
    return column['label_vi'] if unit in ('—', 'YYYY-MM-DD') else f"{column['label_vi']} ({unit})"


def file_value(row: dict, key: str):
    value = row.get(key)
    return round(value / 100, 2) if key.endswith('_cm') and value is not None else value


def _resolved_presets(stations_map: dict) -> list[dict]:
    tien_all = [
        sid for sid, _ in sorted(
            ((s['station_id'], s['chainage_km']) for s in stations_map.values()
             if s.get('river_system') == 'CUA_TIEU_SONG_TIEN' and s.get('chainage_km') is not None),
            key=lambda kv: kv[1],
        )
    ]
    out = []
    for p in PRESETS:
        ids = tien_all if p['id'] == 'song_tien_all' else [sid for sid in p['station_ids'] if sid in stations_map]
        out.append({'id': p['id'], 'label': p['label'], 'station_ids': ids})
    return out


def catalog(internal: bool) -> dict:
    snap = research.snapshot()
    stations_map = snap['stations']
    rf_ids, intraday_ids = research._readiness_sets()

    station_items = []
    for s in stations_map.values():
        sid = s['station_id']
        cell, own_cell, dist = station_page.resolve_meteo_cell(s)
        live_count, live_last = station_page.live_station_meta(sid)
        effective_last = max((d for d in (s.get('last'), live_last) if d), default=None)
        flags = research.station_readiness_flags(s, rf_ids, intraday_ids)
        station_items.append({
            'station_id': sid,
            'name': s['name'],
            'river_system': s.get('river_system'),
            'branch': s.get('branch'),
            'chainage_km': s.get('chainage_km'),
            'days': int(s.get('days') or 0) + live_count,
            'rows': (s.get('rows', 0) or 0) + live_count,
            'public_rows': (s.get('public_rows', 0) or 0) + live_count,
            'first': s.get('first'),
            'last': effective_last,
            'supplement': bool(s.get('supplement')),
            **flags,
            'meteo_cell': cell,
            'meteo_own_cell': own_cell,
            'meteo_distance_km': dist,
        })
    station_items.sort(
        key=lambda s: (
            0 if s['presentation_ready'] else 1,
            0 if s.get('river_system') == 'CUA_TIEU_SONG_TIEN' else 1,
            float(s['chainage_km']) if s.get('chainage_km') is not None else 9999.0,
            -s['days'],
            s.get('name', ''),
        )
    )

    def_from, def_to = station_page.default_continuous_window('VAM_KENH', 180)
    visible_cols = [c for c in DATA_DICTIONARY if internal or c['public']]
    return {
        'stations': station_items,
        'presets': _resolved_presets(stations_map),
        'columns': visible_cols,
        'all_columns_count': len(DATA_DICTIONARY),
        'withheld_columns': [] if internal else [c['key'] for c in DATA_DICTIONARY if not c['public']],
        'default_station_ids': ['VAM_KENH', 'VAM_GIONG', 'HOADINH'],
        'default_date_from': def_from,
        'default_date_to': def_to,
        'internal_access': internal,
        'limits': {'max_stations': MAX_STATIONS, 'max_span_days': MAX_SPAN_DAYS, 'max_export_rows': MAX_EXPORT_ROWS},
        'policy_note': (
            'Kho dữ liệu mở cho phép xem và tải CSV/Excel toàn bộ chuỗi ngày liên tục (độ mặn hiển thị, EC quy đổi, RF, triều FES2022b, khí tượng Open-Meteo). '
            'Các cột MRC gốc (lưu lượng Kratie, mực nước Tân Châu) và tệp staging pilot nội bộ giữ riêng theo chính sách bản quyền.'
        ),
    }


def _parse_station_ids(raw: str | None, stations_map: dict) -> list[str]:
    if not raw or not raw.strip():
        ids = ['VAM_KENH', 'VAM_GIONG', 'HOADINH']
    else:
        ids = list(dict.fromkeys(part.strip() for part in raw.split(',') if part.strip()))
    if not ids:
        raise WorkspaceError(422, 'Cần chọn ít nhất 1 trạm.')
    if len(ids) > MAX_STATIONS:
        raise WorkspaceError(422, f'Tối đa {MAX_STATIONS} trạm mỗi lần truy vấn.')
    unknown = [sid for sid in ids if sid not in stations_map]
    if unknown:
        raise WorkspaceError(404, f'Không tìm thấy trạm: {", ".join(unknown)}.')
    return ids


def _hydro_bucket_map(d_from: date, d_to: date, resolution: str) -> dict[str, dict[str, float | None]]:
    table = map_factors._drivers()[0]
    by_bucket: dict[str, dict[str, list[float]]] = {}
    cur = d_from
    while cur <= d_to:
        day_iso = cur.isoformat()
        bkey = station_page._period(day_iso, resolution)
        slot = by_bucket.setdefault(bkey, {'q1': [], 'wl1': []})
        stored = (cur + timedelta(days=1)).isoformat()  # drivers q1/wl1 are lagged 1 day
        row = table.get(stored, {})
        for key in ('q1', 'wl1'):
            val = station_page._finite(row.get(key))
            if val is not None:
                slot[key].append(val)
        cur += timedelta(days=1)
    return {
        bkey: {
            'q_kratie_m3_s': round(sum(s['q1']) / len(s['q1']), 2) if s['q1'] else None,
            'wl_tanchau_m': round(sum(s['wl1']) / len(s['wl1']), 3) if s['wl1'] else None,
        }
        for bkey, s in by_bucket.items()
    }


def query_dataset(
    internal: bool,
    stations: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    resolution: str = 'day',
    statistic: str = 'at_07h',
    row_filter: str = 'all',
    limit: int = 100,
    offset: int = 0,
    for_export: bool = False,
) -> dict:
    if resolution not in ('day', 'week', 'month'):
        raise WorkspaceError(422, 'resolution phải là day, week hoặc month.')
    if statistic not in station_page.STATISTICS:
        raise WorkspaceError(422, 'statistic phải là at_07h hoặc daily_max.')
    if row_filter not in ('all', 'observed_only', 'ge_1gl', 'ge_4gl'):
        raise WorkspaceError(422, 'row_filter không hợp lệ.')

    snap = research.snapshot()
    stations_map = snap['stations']
    station_ids = _parse_station_ids(stations, stations_map)

    if not date_from or not date_to:
        def_from, def_to = station_page.default_continuous_window(station_ids[0], 180)
        date_from = date_from or def_from
        date_to = date_to or def_to
    try:
        d_from, d_to = date.fromisoformat(date_from), date.fromisoformat(date_to)
    except ValueError as exc:
        raise WorkspaceError(422, 'Ngày phải theo dạng YYYY-MM-DD.') from exc
    if d_to < d_from:
        raise WorkspaceError(422, 'date_to phải sau hoặc bằng date_from.')
    if (d_to - d_from).days + 1 > MAX_SPAN_DAYS:
        raise WorkspaceError(422, f'Khoảng ngày tối đa cho Kho dữ liệu là {MAX_SPAN_DAYS} ngày.')

    hydro_map = _hydro_bucket_map(d_from, d_to, resolution) if internal else {}

    all_rows: list[dict] = []
    engines: set[str] = set()
    for sid in station_ids:
        st_meta = stations_map[sid]
        ds = station_page.continuous_dataset(sid, internal, date_from, date_to, resolution, statistic)
        engines.add(ds['aggregation_engine'])
        for r in ds['rows']:
            obs_avg = r.get('salinity_obs_avg_g_l')
            obs_max = r.get('salinity_obs_max_g_l')
            rf_max = r.get('salinity_rf_max_g_l')
            if row_filter == 'observed_only' and r.get('salinity_obs_days', 0) <= 0:
                continue
            if row_filter == 'ge_1gl' and max(obs_max if obs_max is not None else -1.0, rf_max if rf_max is not None else -1.0) < 1.0:
                continue
            if row_filter == 'ge_4gl' and max(obs_max if obs_max is not None else -1.0, rf_max if rf_max is not None else -1.0) < 4.0:
                continue

            item = {
                'bucket_date': r['bucket_date'],
                'station_id': sid,
                'station_name': ds['name'],
                'river_system': st_meta.get('river_system'),
                'branch': st_meta.get('branch'),
                'chainage_km': ds.get('chainage_km'),
                'lat': ds.get('lat'),
                'lon': ds.get('lon'),
                'resolution': resolution,
                'salinity_obs_avg_g_l': obs_avg,
                'salinity_obs_time': None if obs_avg is None or resolution != 'day' else ('07:00' if statistic == 'at_07h' else 'Cao nhất trong ngày'),
                'salinity_obs_source': source_name(r.get('salinity_obs_source')),
                'salinity_obs_max_g_l': obs_max,
                'ec_obs_avg_mS_m': round(obs_avg / 0.0064, 1) if obs_avg is not None else None,
                'salinity_obs_days': r['salinity_obs_days'],
                'salinity_rf_avg_g_l': r['salinity_rf_avg_g_l'],
                'salinity_rf_max_g_l': rf_max,
                'salinity_source_flag': r['salinity_source_flag'],
                'rf_model_flag': r['rf_model_flag'],
                'tide_max_avg_cm': r['tide_max_avg_cm'],
                'tide_max_peak_cm': r['tide_max_peak_cm'],
                'tide_range_avg_cm': r['tide_range_avg_cm'],
                'tide_range_peak_cm': r['tide_range_peak_cm'],
                'tide_source': 'FES2022b' if r['tide_max_avg_cm'] is not None else None,
                'precip_total_mm': r['precip_total_mm'],
                'precip_max_mm': r['precip_max_mm'],
                'temp_avg_c': r['temp_avg_c'],
                'temp_max_c': r['temp_max_c'],
                'rh_avg_pct': r['rh_avg_pct'],
                'rh_max_pct': r['rh_max_pct'],
                'wind_speed_avg_ms': r['wind_speed_avg_ms'],
                'wind_speed_max_ms': r['wind_speed_max_ms'],
                'wind_dir_deg': r['wind_dir_deg'],
                'onshore_wind_avg_ms': r['onshore_wind_avg_ms'],
                'onshore_wind_max_ms': r['onshore_wind_max_ms'],
                'et0_total_mm': r['et0_total_mm'],
                'et0_max_mm': r['et0_max_mm'],
                'msl_avg_hpa': r['msl_avg_hpa'],
                'meteo_source_flag': r['meteo_source_flag'],
            }
            if internal:
                h = hydro_map.get(r['bucket_date'], {})
                item['q_kratie_m3_s'] = h.get('q_kratie_m3_s')
                item['wl_tanchau_m'] = h.get('wl_tanchau_m')
            all_rows.append(item)

    if for_export:
        all_rows.sort(key=lambda x: (x['station_id'], x['bucket_date']))
        if len(all_rows) > MAX_EXPORT_ROWS:
            all_rows = all_rows[:MAX_EXPORT_ROWS]
    else:
        all_rows.sort(
            key=lambda x: (
                x['bucket_date'],
                -(x['chainage_km'] if x['chainage_km'] is not None else 9999.0),
                x['station_id'],
            ),
            reverse=True,
        )

    total = len(all_rows)
    obs_rows = sum(1 for r in all_rows if r['salinity_obs_days'] > 0)
    rf_rows = sum(1 for r in all_rows if r['salinity_rf_avg_g_l'] is not None)
    meteo_rows = sum(1 for r in all_rows if r['meteo_source_flag'] is not None)
    obs_max_vals = [r['salinity_obs_max_g_l'] for r in all_rows if r['salinity_obs_max_g_l'] is not None]
    ge_1 = sum(1 for v in obs_max_vals if v >= 1.0)
    ge_4 = sum(1 for v in obs_max_vals if v >= 4.0)

    visible_cols = [c for c in DATA_DICTIONARY if internal or c['public']]
    rows_page = all_rows if for_export else all_rows[offset:offset + limit]

    return {
        'station_ids': station_ids,
        'date_from': date_from,
        'date_to': date_to,
        'resolution': resolution,
        'statistic': statistic,
        'row_filter': row_filter,
        'internal_access': internal,
        'aggregation_engine': 'POSTGRES_DATE_TRUNC' if 'POSTGRES_DATE_TRUNC' in engines else 'ARCHIVE_FALLBACK',
        'withheld_columns': [] if internal else [c['key'] for c in DATA_DICTIONARY if not c['public']],
        'columns': visible_cols,
        'total_rows': total,
        'offset': 0 if for_export else offset,
        'limit': total if for_export else limit,
        'summary': {
            'total_rows': total,
            'station_count': len(station_ids),
            'observed_rows': obs_rows,
            'observed_pct': round(100.0 * obs_rows / total, 1) if total else 0.0,
            'rf_rows': rf_rows,
            'meteo_rows': meteo_rows,
            'max_salinity_obs_g_l': max(obs_max_vals) if obs_max_vals else None,
            'rows_ge_1gl': ge_1,
            'rows_ge_4gl': ge_4,
        },
        'rows': rows_page,
    }


def pick_columns(payload: dict, columns: str | None) -> dict:
    """Keep only the requested columns, in catalogue order. Only columns already visible to this caller can be picked."""
    wanted = {key.strip() for key in (columns or '').split(',') if key.strip()}
    picked = [c for c in payload['columns'] if c['key'] in wanted]
    return dict(payload, columns=picked) if picked else payload


def export_csv_bytes(payload: dict) -> bytes:
    cols = [c['key'] for c in payload['columns']]
    out = io.StringIO()
    writer = csv.writer(out, lineterminator='\n')
    writer.writerow([header(c) for c in payload['columns']])
    for row in payload['rows']:
        writer.writerow(['' if row.get(col) is None else file_value(row, col) for col in cols])
    return out.getvalue().encode('utf-8-sig')


def export_xlsx_bytes(payload: dict) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = 'Số liệu'

    cols = payload['columns']
    keys = [c['key'] for c in cols]

    header_fill = PatternFill(start_color='E6F4F1', end_color='E6F4F1', fill_type='solid')
    header_font = Font(bold=True, color='0F4C5C')
    ws.append([header(c) for c in cols])
    for cell in ws[1]:
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal='center', vertical='center')

    for row in payload['rows']:
        ws.append([file_value(row, k) for k in keys])

    ws.freeze_panes = 'A2'
    ws.auto_filter.ref = ws.dimensions
    for col_idx, col_meta in enumerate(cols, start=1):
        col_letter = ws.cell(row=1, column=col_idx).column_letter
        width = max(len(header(col_meta)) + 3, 14)
        if col_meta['key'] in ('station_name', 'salinity_obs_source'):
            width = 24
        ws.column_dimensions[col_letter].width = min(width, 30)

    ws2 = wb.create_sheet(title='Ghi chú')
    ws2.append(['Cột', 'Nghĩa'])
    for cell in ws2[1]:
        cell.fill = header_fill
        cell.font = header_font
    for c in cols:
        ws2.append([header(c), NOTES.get(c['key'], c['description'])])
    ws2.column_dimensions['A'].width = 30
    ws2.column_dimensions['B'].width = 90

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
