"""Per-station data page: salinity/EC, hydrology-tide and meteorology on one date axis, with model-input flags.

Read-only. Nothing is trained or fitted here, no value is invented: a day without a number is None with status NO_DATA, never 0.
Rights are decided here, for JSON and CSV alike: a variable the caller may not see is listed as withheld and carries no points.
"""
import csv
import gzip
import io
import math
import os
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path

from backend.domain import publication
from backend.repositories import meteo_etl, salinity_warehouse
from backend.services import map_factors, openmeteo_live, research_forecast
from backend.services import station_research as research
from backend.services.workspace import WorkspaceError

PRIMARY_CONFIG, COMPARE_CONFIG = 'M3', 'M1'     # one constant to change if the supervisor prefers M1
HOURLY_MAX_DAYS, SPAN_MAX_DAYS = 14, 3700
VN = timezone(timedelta(hours=7))
GROUPS = (('SALINITY', 'Độ mặn · EC'), ('HYDRO_TIDE', 'Thủy văn · triều'), ('METEO', 'Khí tượng'))
RESOLUTIONS = ('auto', 'hour', 'day', 'week', 'month')
FES_POINT = {'CUA_TIEU_SONG_TIEN': 'FES_CUA_TIEU', 'HAM_LUONG': 'FES_HAM_LUONG', 'CUA_DAI': 'FES_CUA_DAI'}
SALINITY_ROWS = {'at_07h': ('fixed_time_07h',), 'daily_max': ('tidal_peak_am', 'tidal_peak_pm'),
                 # Sông Tiền analysis only: highest value reported by the 2024 'Thông báo mặn' notices (own series, never merged).
                 'bulletin_max': ('max_to_morning',),
                 # internal staging supplement (data/derived/staging_supplement_20261210), each its own series
                 'app_daily_max': ('app_daily_max',), 'period_max': ('period_max',), 'campaign_sample': ('campaign_sample',),
                 'app_instant': ('app_instant',), 'sampled_daily_max': ('sampled_daily_max',)}
STATISTICS = tuple(SALINITY_ROWS)
STATISTIC_LABELS = {'at_07h': 'Lúc 07h', 'daily_max': 'Cực đại ngày (đỉnh triều)', 'bulletin_max': 'Cực đại theo bản tin',
                    'app_daily_max': 'Cực đại ngày theo app ĐBSCL V2 (chưa xác minh)', 'period_max': 'Cực đại kỳ theo bản tin',
                    'campaign_sample': 'Mẫu đợt khảo sát', 'app_instant': 'Số đọc tức thời theo app MEKONG (gần 07h nhất trong ngày)',
                    'sampled_daily_max': 'Lớn nhất trong các mốc app MEKONG đã thu thập'}
# what one plotted value means, so a single sample is never read as a daily max or mean
STATISTIC_MEANING = {
    'at_07h': 'Một số đo lúc 07h theo bản tin.',
    'daily_max': 'Giá trị lớn hơn của hai đỉnh triều sáng/chiều theo bản tin.',
    'bulletin_max': 'Giá trị cao nhất bản tin ghi cho khoảng đo của bản tin (có thể khác ngày lịch).',
    'app_daily_max': 'Cực đại cả ngày đọc từ biểu đồ app ĐBSCL V2 (cảm biến liên tục); giờ đỉnh không ghi.',
    'period_max': 'Cực đại trong kỳ bản tin (nhiều ngày); ngày hiển thị là ngày cuối kỳ.',
    'campaign_sample': 'Một mẫu đợt khảo sát; chỉ biết ngày lấy mẫu, không biết giờ. Không phải cực đại hay trung bình ngày.',
    'app_instant': 'Một số đọc tức thời của app MEKONG; theo ngày lấy mốc gần 07:00 nhất và ghi giờ đo thực tế.',
    'sampled_daily_max': 'Lớn nhất trong ít nhất hai mốc thu thập cùng ngày; số mẫu và độ phủ giờ lưu trong kho, không phải cực đại cả ngày.',
}
RF_TARGET_BY_STATISTIC = {'at_07h': 'h07', 'daily_max': 'peak2'}   # no RF is trained on the notices' max
HELD_FORECAST_TAG = 'Giữ số đo cuối (mô hình chưa vượt)'
RESTRICTED_REASON = 'Nguồn chưa có quyền công bố; chỉ nhân viên đăng nhập xem được.'
METEO_CODES = ('TAN_CHAU', 'MY_THUAN', 'MY_THO', 'HOA_BINH', 'VAM_GIONG', 'LONG_HAI', 'RACH_MUONG', 'VAM_KENH')
METEO_ALIASES = {'MYTHO': 'MY_THO', 'MYTHUAN': 'MY_THUAN', 'TANCHAU': 'TAN_CHAU'}
METEO_FALLBACK = 'MY_THO'
HYDRO_POINTS = (('KRATIE', 'Kratie (MRC)'), ('TAN_CHAU', 'Tân Châu (MRC)'), ('MY_THUAN', 'Mỹ Thuận (MRC)'))
HOURLY_SERIES = ('q_tanchau', 'q_mythuan', 'sea_level_vungtau')
DIRECT_V2_MODEL_VERSION = 'DIRECT_DAILY_V2'
ROOT = Path(__file__).resolve().parents[2]
LIVE_EC_FILE = ROOT / 'data/live/ec_live_2026_27.csv'
LIVE_AGG_TO_STAT = {
    'spot_07h': 'fixed_time_07h',
    'fixed_time_07h': 'fixed_time_07h',
    'tidal_peak_am': 'tidal_peak_am',
    'tidal_peak_pm': 'tidal_peak_pm',
    'max_to_morning': 'max_to_morning',
}
_LIVE_SOURCES = frozenset(('tiengiang', 'tiengiang_manual', ''))


@lru_cache(maxsize=4)
def _load_live_ec(path_str: str, mtime_ns: int) -> dict[str, list[dict]]:
    del mtime_ns
    path = Path(path_str)
    latest_by_key: dict[tuple[str, str, str], dict] = {}
    with path.open(encoding='utf-8-sig', newline='') as f:
        for row in csv.DictReader(f):
            if (row.get('source_id') or '').strip() not in _LIVE_SOURCES:
                continue
            stat = LIVE_AGG_TO_STAT.get((row.get('aggregation') or '').strip())
            day = (row.get('observation_date') or '').strip()
            station = (row.get('station') or '').strip()
            ec = _finite(row.get('ec_mS_m'))
            if not stat or not day or not station or ec is None:
                continue
            latest_by_key[(station, day, stat)] = {
                'day': day,
                'statistic': stat,
                'value_native': round(ec * 0.0064, 4),
                'value_ec_mS_m_in_ec_unified': round(ec, 3),
                'source_dataset': 'tiengiang_live_2026_27',
                'rights_class': 'INTERNAL',
            }
    by_station: dict[str, list[dict]] = defaultdict(list)
    for (station, _, _), item in latest_by_key.items():
        by_station[station].append(item)
    return dict(by_station)


def _live_salinity_rows(station_id: str) -> list[dict]:
    path = Path(os.environ.get('WEBGIS_EC_LIVE_FILE') or LIVE_EC_FILE)
    if not path.is_file():
        return []
    try:
        mtime_ns = path.stat().st_mtime_ns
    except OSError:
        return []
    return _load_live_ec(str(path), mtime_ns).get(station_id, [])


def live_station_meta(station_id: str) -> tuple[int, str | None]:
    rows = _live_salinity_rows(station_id)
    if not rows:
        return 0, None
    return len(rows), max(r['day'] for r in rows)


# Reference-only supplement variables whose chart is withheld; values stay in the history table and CSV.
CHART_HIDDEN = {
    'app_water_level': 'Tạm ẩn biểu đồ: app MEKONG ghi mực nước theo hai hệ cao độ khác nhau (có dòng ghi cao độ quốc gia, có dòng không ghi), '
                       'vẽ chung một đường sẽ tạo bước nhảy giả. Số đo, giờ và nguồn vẫn có trong bảng lịch sử và CSV.',
}


def _spec(id, group, label, unit, kind, public, source, licence, loader, key=None, lagged=False, mouth=False, native='day', model_key=None,
          direct_daily_v2_input=False, scientific_group='REFERENCE'):
    return dict(id=id, group=group, label=label, unit=unit, kind=kind, public=public, source=source, licence=licence, loader=loader,
                key=key, lagged=lagged, mouth=mouth, native=native, model_key=model_key,
                direct_daily_v2_input=direct_daily_v2_input, scientific_group=scientific_group)


SPECS = [
    _spec('salinity', 'SALINITY', 'Độ mặn thực đo', 'g/L', 'MEASURED', True, 'theo từng nguồn quan trắc', 'theo từng nguồn', 'salinity',
          model_key='y0', direct_daily_v2_input=True, scientific_group='DIRECT_DAILY_V2_INPUT'),
    _spec('ec', 'SALINITY', 'EC quy đổi từ độ mặn (0,0064 g/L trên 1 mS/m)', 'mS/m', 'DERIVED', True, 'theo từng nguồn quan trắc', 'theo từng nguồn',
          'salinity', scientific_group='DIRECT_DAILY_V2_INPUT'),
    # staging supplement: app MEKONG water level / pH, internal only, shown only at stations that have them
    _spec('app_salinity_marks', 'SALINITY', 'Độ mặn theo mốc giờ app MEKONG', 'g/L', 'MEASURED', False,
          'App MEKONG (Rynan), đọc tooltip', 'quyền tái phân phối chưa rõ; chỉ dùng nội bộ', 'supplement', key='salinity', native='hour'),
    _spec('app_water_level', 'HYDRO_TIDE', 'Mực nước theo app MEKONG (hệ cao độ theo từng dòng)', 'cm', 'MEASURED', False,
          'App MEKONG (Rynan), đọc tooltip', 'quyền tái phân phối chưa rõ; chỉ dùng nội bộ', 'supplement', key='water_level', native='hour'),
    _spec('app_ph', 'SALINITY', 'pH theo app MEKONG', 'pH', 'MEASURED', False,
          'App MEKONG (Rynan), đọc tooltip', 'quyền tái phân phối chưa rõ; chỉ dùng nội bộ', 'supplement', key='ph', native='hour'),
    _spec('rf_salinity', 'SALINITY', 'Độ mặn dự báo RF (DIRECT_DAILY_V2)', 'g/L', 'MODEL', True, 'Mô hình Random Forest DIRECT_DAILY_V2 (h=1)',
          'Nội bộ nghiên cứu (chỉ số hiển thị)', 'rf_direct_v2', scientific_group='MODEL_OUTPUT'),
    _spec('tide_max', 'HYDRO_TIDE', 'Triều thiên văn cao nhất ngày', 'cm', 'MODEL', True, 'FES2022b · ô ngoài {mouth}',
          'FES (chỉ giá trị dẫn xuất theo ngày)', 'fes_daily', key='tide_max', mouth=True, model_key='tide_max',
          direct_daily_v2_input=True, scientific_group='DIRECT_DAILY_V2_INPUT'),
    _spec('tide_range', 'HYDRO_TIDE', 'Biên độ triều thiên văn ngày', 'cm', 'MODEL', True, 'FES2022b · ô ngoài {mouth}',
          'FES (chỉ giá trị dẫn xuất theo ngày)', 'fes_daily', key='tide_range', mouth=True, model_key='tide_range',
          direct_daily_v2_input=True, scientific_group='DIRECT_DAILY_V2_INPUT'),
    _spec('tide_hourly', 'HYDRO_TIDE', 'Triều thiên văn theo giờ', 'cm', 'MODEL', False, 'FES2022b · ô ngoài {mouth}', 'giấy phép atlas FES',
          'fes_hourly', native='hour', scientific_group='HYDRO_REFERENCE'),
    _spec('q_kratie', 'HYDRO_TIDE', 'Lưu lượng Kratie', 'm³/s', 'MEASURED', False, 'MRC Kratie', 'điều khoản MRC chưa xác minh', 'driver',
          key='q1', lagged=True, model_key='q1', scientific_group='HYDRO_REFERENCE'),
    _spec('wl_tanchau', 'HYDRO_TIDE', 'Mực nước Tân Châu', 'm', 'MEASURED', False, 'MRC Tân Châu', 'điều khoản MRC chưa xác minh', 'driver',
          key='wl1', lagged=True, model_key='wl1', scientific_group='HYDRO_REFERENCE'),
    _spec('q_tanchau', 'HYDRO_TIDE', None, None, None, False, None, None, 'series', key='q_tanchau', native='hour', scientific_group='HYDRO_REFERENCE'),
    _spec('q_mythuan', 'HYDRO_TIDE', None, None, None, False, None, None, 'series', key='q_mythuan', native='hour', scientific_group='HYDRO_REFERENCE'),
    _spec('wl_mythuan', 'HYDRO_TIDE', None, None, None, False, None, None, 'series', key='wl_mythuan', scientific_group='HYDRO_REFERENCE'),
    _spec('sea_level_vungtau', 'HYDRO_TIDE', None, None, None, False, None, None, 'series', key='sea_level_vungtau', native='hour',
          scientific_group='HYDRO_REFERENCE'),
    _spec('onshore', 'METEO', 'Gió hướng vào bờ (ERA5 cửa sông)', 'm/s', 'REANALYSIS', True, 'ERA5 tái phân tích · ô ngoài {mouth}', 'CC BY 4.0',
          'driver', key='onshore1', lagged=True, mouth=True, model_key='onshore1', scientific_group='METEO_REFERENCE'),
    _spec('along', 'METEO', 'Gió dọc bờ (ERA5 cửa sông)', 'm/s', 'REANALYSIS', True, 'ERA5 tái phân tích · ô ngoài {mouth}', 'CC BY 4.0',
          'driver', key='along1', lagged=True, mouth=True, model_key='along1', scientific_group='METEO_REFERENCE'),
    _spec('msl', 'METEO', 'Khí áp mực biển', 'hPa', 'REANALYSIS', True, 'ERA5 tái phân tích · ô ngoài {mouth}', 'CC BY 4.0',
          'driver', key='msl1', lagged=True, mouth=True, model_key='msl1', scientific_group='METEO_REFERENCE'),
    _spec('rain', 'METEO', 'Mưa ngày (ô Mỹ Tho)', 'mm', 'REANALYSIS', True, 'Open-Meteo · ô lưới Mỹ Tho', 'CC BY 4.0',
          'driver', key='rain1', lagged=True, model_key='rain1', scientific_group='METEO_REFERENCE'),
    _spec('meteo_precip', 'METEO', 'Lượng mưa ngày (Open-Meteo theo tọa độ)', 'mm', 'GRID', True, 'Open-Meteo · ô lưới {cell}',
          'CC BY 4.0 (Open-Meteo)', 'meteo_station', key='precip_sum_mm', scientific_group='METEO_REFERENCE'),
    _spec('meteo_temp', 'METEO', 'Nhiệt độ TB ngày (Open-Meteo theo tọa độ)', '°C', 'GRID', True, 'Open-Meteo · ô lưới {cell}',
          'CC BY 4.0 (Open-Meteo)', 'meteo_station', key='temp_mean_c', scientific_group='METEO_REFERENCE'),
    _spec('meteo_rh', 'METEO', 'Độ ẩm tương đối TB ngày (Open-Meteo)', '%', 'GRID', True, 'Open-Meteo · ô lưới {cell}',
          'CC BY 4.0 (Open-Meteo)', 'meteo_station', key='rh_mean_pct', scientific_group='METEO_REFERENCE'),
    _spec('meteo_wind_speed', 'METEO', 'Tốc độ gió TB ngày (Open-Meteo)', 'm/s', 'GRID', True, 'Open-Meteo · ô lưới {cell}',
          'CC BY 4.0 (Open-Meteo)', 'meteo_station', key='wind_speed_mean_ms', scientific_group='METEO_REFERENCE'),
    _spec('meteo_wind_dir', 'METEO', 'Hướng gió chủ đạo (Open-Meteo)', '°', 'GRID', True, 'Open-Meteo · ô lưới {cell}',
          'CC BY 4.0 (Open-Meteo)', 'meteo_station', key='wind_dir_dominant_deg', scientific_group='METEO_REFERENCE'),
    _spec('meteo_onshore_wind', 'METEO', 'Gió hướng vào bờ (Open-Meteo theo tọa độ)', 'm/s', 'GRID', True, 'Open-Meteo · ô lưới {cell}',
          'CC BY 4.0 (Open-Meteo)', 'meteo_station', key='onshore_wind_mean_ms', scientific_group='METEO_REFERENCE'),
    _spec('meteo_et0', 'METEO', 'Bốc hơi tham chiếu ET0 (Open-Meteo)', 'mm', 'GRID', True, 'Open-Meteo · ô lưới {cell}',
          'CC BY 4.0 (Open-Meteo)', 'meteo_station', key='et0_sum_mm', scientific_group='METEO_REFERENCE'),
    _spec('temp_mytho', 'METEO', None, None, None, True, None, None, 'series', key='temp_mytho', scientific_group='METEO_REFERENCE'),
    _spec('rain_tanchau', 'METEO', None, None, None, True, None, None, 'series', key='rain_tanchau', scientific_group='METEO_REFERENCE'),
    _spec('temp_tanchau', 'METEO', None, None, None, True, None, None, 'series', key='temp_tanchau', scientific_group='METEO_REFERENCE'),
]
BY_ID = {s['id']: s for s in SPECS}


# ------------------------------------------------------------------ pure helpers
def resolve_resolution(requested, span_days, hourly_available):
    if requested != 'auto':
        return 'day' if requested == 'hour' and not hourly_available else requested
    if span_days <= 2 and hourly_available:
        return 'hour'
    return 'day' if span_days <= 62 else 'week'


def csv_filename(station_id, date_from, date_to, resolution):
    return f'{station_id}_{date_from}_{date_to}_{resolution}.csv'


def _period(day, resolution):
    if resolution == 'week':
        return (date.fromisoformat(day) - timedelta(days=date.fromisoformat(day).weekday())).isoformat()
    if resolution == 'month':
        return day[:7] + '-01'
    return day


def aggregate(points, resolution, withheld=()):
    """points: (day, value|None[, source]) in day order -> one dict per period. A day without a value never counts as 0."""
    out, order = {}, []
    for point in points:
        day, value = point[0], point[1]
        source = point[2] if len(point) > 2 else None
        key = _period(day, resolution)
        if key not in out:
            out[key] = dict(time=key, values=[], sources=set(), held=False)
            order.append(key)
        slot = out[key]
        if value is not None and math.isfinite(value):
            slot['values'].append(value)
            if source:
                slot['sources'].add(source)
        elif day in withheld:
            slot['held'] = True
    result = []
    for key in order:
        slot = out[key]
        values = slot['values']
        status = 'OK' if values else 'WITHHELD' if slot['held'] else 'NO_DATA'
        mean = sum(values) / len(values) if values else None
        result.append(dict(time=key, value=mean, mean=mean, max=max(values) if values else None, n_days=len(values), status=status,
                           source='; '.join(sorted(slot['sources'])) or None))
    return result


def _days(date_from, date_to):
    first, last = date.fromisoformat(date_from), date.fromisoformat(date_to)
    return [(first + timedelta(days=i)).isoformat() for i in range((last - first).days + 1)]


def _finite(value):
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


# ------------------------------------------------------------------ loaders (cached, read-only)
def _series_meta(series_id):
    return next((s for s in research.snapshot().get('series', []) if s['id'] == series_id), None)


@lru_cache(maxsize=8)
def _read_series(path, mtime):
    """-> {day: [(stamp 'YYYY-MM-DDTHH:MM', value)]} from a time,value gzip (hourly or daily)."""
    days = defaultdict(list)
    for line in gzip.decompress(Path(path).read_bytes()).decode('utf-8').splitlines()[1:]:
        stamp, _, value = line.partition(',')
        number = _finite(value)
        if number is not None:
            days[stamp[:10]].append((stamp[:16] if len(stamp) > 10 else stamp, number))
    return dict(days)


def _series_days(series_id):
    meta = _series_meta(series_id)
    if meta is None:
        raise WorkspaceError(503, dict(code='STATION_PAGE_SERIES_MISSING', fallback='NONE', message=series_id))
    path = research._dir() / meta['file']       # covered by the manifest checksum verified in station_research._load
    return _read_series(str(path), path.stat().st_mtime_ns)


@lru_cache(maxsize=2)
def _read_fes(path, mtime):
    days = defaultdict(lambda: defaultdict(list))
    with open(path, encoding='utf-8-sig', newline='') as stream:
        for row in csv.DictReader(stream):
            number = _finite(row['value'])
            if number is not None and row['parameter'] == 'astronomical_tide':
                days[row['station_id']][row['observation_time'][:10]].append((row['observation_time'][:16], number))
    return {k: dict(v) for k, v in days.items()}


def _fes_days(point):
    path = research.ROOT / 'data/external/fes2022b_mouths_20261129/hourly_tide.csv'
    try:
        return _read_fes(str(path), path.stat().st_mtime_ns).get(point, {})
    except OSError as exc:
        raise WorkspaceError(503, dict(code='STATION_PAGE_TIDE_UNAVAILABLE', fallback='NONE', message=type(exc).__name__)) from exc


# ------------------------------------------------------------------ station context
def _station(station_id):
    station = research.snapshot()['stations'].get(station_id)
    if station is None:
        raise WorkspaceError(404, 'Không có trạm này trong danh mục nghiên cứu.')
    return station


def _mouth(station):
    system = station.get('river_system') or ''
    key = system if system in map_factors.MOUTH_LABEL else map_factors.PROXY
    return key, map_factors.MOUTH_LABEL[key], system not in map_factors.MOUTH_LABEL


def _meteo_cells():
    try:
        from scripts.etl_meteo.config import DEFAULT_STATIONS
        return {s.station_code: (s.lat, s.lon) for s in DEFAULT_STATIONS}
    except Exception:       # the map of cells is a nicety; the page still works without distances
        return {}


def resolve_meteo_cell(station_or_id) -> tuple[str, bool, float | None]:
    """Resolve (station_code_in_meteo_etl, is_own_cell, distance_km) for any station."""
    if isinstance(station_or_id, str):
        station = research.snapshot()['stations'].get(station_or_id) or {'station_id': station_or_id}
    else:
        station = station_or_id or {}
    station_id = station.get('station_id', '')
    canonical = METEO_ALIASES.get(station_id, station_id)
    cells = _meteo_cells()
    location = station.get('location') or {}
    lat, lon = _finite(location.get('lat')), _finite(location.get('lon'))
    if canonical in METEO_CODES:
        dist = None
        if canonical in cells and lat is not None and lon is not None:
            dist = round(research._haversine((lon, lat), (cells[canonical][1], cells[canonical][0])), 2)
        return canonical, True, dist
    if lat is not None and lon is not None and cells:
        best_code, best_dist = min(
            ((code, research._haversine((lon, lat), (clon, clat))) for code, (clat, clon) in cells.items() if code != 'CUA_TIEU_OFFSHORE'),
            key=lambda item: item[1],
        )
        return best_code, False, round(best_dist, 2)
    return METEO_FALLBACK, False, None


def _meteo_cell(station_id):
    return resolve_meteo_cell(station_id)[0]


def mapping(station):
    key, label, proxy = _mouth(station)
    cell, own_cell, distance = resolve_meteo_cell(station)
    note = None if own_cell else (
        f'Dùng ô lưới Open-Meteo gần nhất ({cell}, cách {distance} km); thời tiết hiện tại kéo theo tọa độ trạm.'
        if distance is not None else f'Trạm không có ô lưới riêng nên dùng ô {cell}.'
    )
    return dict(
        mouth=dict(key=key, label=label, proxy=proxy, fes_point=FES_POINT[key], kind='MODEL', distance_km=station.get('chainage_km'),
                   distance_basis='dọc sông tới cửa' if station.get('chainage_km') is not None else None,
                   note='Trạm chưa thuộc một cửa riêng nên dùng ô cửa Tiểu làm đại diện.' if proxy else None),
        hydro=[dict(key=k, label=v, kind='MEASURED') for k, v in HYDRO_POINTS],
        meteo=dict(cell=cell, kind='GRID', own_cell=own_cell, distance_km=distance, note=note))


def _use_postgres_warehouse() -> bool:
    return (
        os.getenv('WEBGIS_RESEARCH_MODE', 'snapshot').lower() == 'postgres'
        and not os.getenv('WEBGIS_EC_LIVE_FILE')
        and not os.getenv('WEBGIS_STATION_RESEARCH_DIR')
    )


@lru_cache(maxsize=4)
def _fes_daily_map_file(point: str) -> dict[str, dict[str, float]]:
    """Compute daily tide_max and tide_range (cm) from FES2022b hourly astronomical tide (2015..2027)."""
    days = _fes_days(point)
    out = {}
    for day, pts in days.items():
        vals = [v for _, v in pts]
        if vals:
            hi, lo = max(vals), min(vals)
            out[day] = {'tide_max': round(hi, 3), 'tide_range': round(hi - lo, 3)}
    return out


def _fes_daily_map(point: str) -> dict[str, dict[str, float]]:
    if _use_postgres_warehouse():
        try:
            return salinity_warehouse.fes_daily_map(point)
        except salinity_warehouse.SalinityWarehouseUnavailable:
            pass
    return _fes_daily_map_file(point)


def _rf_daily_map(station_id: str, statistic: str = 'at_07h', internal: bool = False) -> dict[str, tuple[float, str]]:
    """{day: (g/L, tag)}: past days are model hindcasts, forecast days are the values the map shows."""
    out = _rf_model_daily_map(station_id, statistic)
    kind = RF_TARGET_BY_STATISTIC.get(statistic)
    if kind is None:
        return out
    from backend.services import map_drawer, trained_daily
    try:
        f7 = map_drawer.forecast7(station_id, internal, (kind,))
        ahead = f7['days']
        active_origin = f7['origin']
    except (WorkspaceError, ValueError, OSError):
        today = _today().isoformat()      # gate unreadable: show no forecast rather than the ungated one
        return {day: value for day, value in out.items() if day <= today}
    out = {day: value for day, value in out.items() if not str(value[1]).startswith('DIRECT_DAILY_V2_RF_D+')}
    if ahead and active_origin:
        bundle = trained_daily.bundle() or {}
        stored_origin = max(
            (
                r['origin']
                for r in bundle.get('future', {}).get('records', [])
                if r.get('station_id') == station_id and r.get('family') == 'RF' and r.get('target_type') == kind
            ),
            default=None,
        )
        if stored_origin and stored_origin < active_origin:
            try:
                archived, _ = map_drawer._evaluate_origin(
                    station_id, stored_origin, kind, internal, abort_on_meteo_missing=False,
                )
            except (WorkspaceError, ValueError, OSError):
                archived = []
            first_ahead = ahead[0]['date']
            for item in archived or ():
                day = item['date']
                if day < first_ahead and day not in out and item['value'] is not None:
                    tag = HELD_FORECAST_TAG if item['source'] == 'PERSISTENCE' else 'DIRECT_DAILY_V2_RF_ARCHIVE'
                    out[day] = (item['value'], tag)
    for lead, item in enumerate(ahead, 1):
        day = item['date']
        if item['value'] is None:
            out.pop(day, None)
        elif item['source'] == 'PERSISTENCE':
            out[day] = (item['value'], HELD_FORECAST_TAG)
        else:
            out[day] = (item['value'], f'DIRECT_DAILY_V2_RF_D+{lead}')
    return out


def _rf_model_daily_map(station_id: str, statistic: str = 'at_07h') -> dict[str, tuple[float, str]]:
    """Return {day: (salinity_g_l, model_tag)} for RF predictions (historical h=1 + future D+1..D+7)."""
    target_kind = RF_TARGET_BY_STATISTIC.get(statistic)
    out: dict[str, tuple[float, str]] = {}
    if target_kind is None:
        return out
    if _use_postgres_warehouse():
        try:
            return salinity_warehouse.rf_daily_map(station_id, target_kind)
        except salinity_warehouse.SalinityWarehouseUnavailable:
            pass
    # 1. Hindcast M3/M1 fallback (for historical stations/days before DIRECT_DAILY_V2)
    by_day: dict[str, dict[str, float]] = defaultdict(dict)
    for row in research_forecast.hindcast_rows():
        if row.get('station_id') == station_id and row.get('target_type') == target_kind and row.get('model') == 'RF' and row.get('h') == '1':
            val = _finite(row.get('pred'))
            if val is not None:
                by_day[row['target_date']][row.get('config', '')] = val
    for day, cfgs in by_day.items():
        if 'M3' in cfgs:
            out[day] = (round(cfgs['M3'], 4), 'RF_M3_HINDCAST')
        elif 'M1' in cfgs:
            out[day] = (round(cfgs['M1'], 4), 'RF_M1_HINDCAST')
    # 2. DIRECT_DAILY_V2 trained_daily historical + future takes priority
    try:
        from backend.services import trained_daily
        data = trained_daily.bundle()
        if data:
            for (typ, fam, lead, day), rows in data['index'].items():
                if typ == target_kind and fam == 'RF' and lead == 1:
                    for row in rows:
                        if row.get('station_id') == station_id:
                            val = _finite(row.get('pred'))
                            if val is not None:
                                out[day] = (round(val, 4), 'DIRECT_DAILY_V2_RF')
            future_best: dict[str, tuple[int, float]] = {}
            for row in data.get('future', {}).get('records', []):
                if row.get('station_id') == station_id and row.get('target_type') == target_kind and row.get('family') == 'RF':
                    lead = int(row.get('h', 0) or 0)
                    val = _finite(row.get('pred'))
                    day = row.get('valid_date')
                    if 1 <= lead <= 7 and val is not None and day:
                        prev = future_best.get(day)
                        if prev is None or lead < prev[0]:
                            future_best[day] = (lead, round(val, 4))
            for day, (lead, val) in future_best.items():
                if day not in out:
                    out[day] = (val, f'DIRECT_DAILY_V2_RF_D+{lead}')
    except Exception:
        pass
    return out


def _active_direct_v2_meteo_ids() -> set[str]:
    try:
        from backend.services import trained_daily
        data = trained_daily.bundle()
        if data and data['manifest'].get('settings', {}).get('meteo_features'):
            return {'meteo_precip', 'meteo_temp', 'meteo_wind_speed', 'meteo_onshore_wind', 'meteo_et0', 'msl'}
    except Exception:
        pass
    return set()


def _meta(spec, station, internal, active_meteo_ids: set[str] | None = None):
    mouth_key, mouth_label, _ = _mouth(station)
    cell, _, _ = resolve_meteo_cell(station)
    active_meteo = spec['loader'] == 'meteo_station' and spec['id'] in (active_meteo_ids or set())
    is_v2_input = bool(spec['direct_daily_v2_input'] or active_meteo)
    sci_group = 'DIRECT_DAILY_V2_INPUT' if active_meteo else spec['scientific_group']
    item = dict(id=spec['id'], group=spec['group'], label=spec['label'], unit=spec['unit'], kind=spec['kind'], source=spec['source'],
                licence=spec['licence'], resolution=spec['native'], model_key=spec['model_key'], public=spec['public'],
                direct_daily_v2_input=is_v2_input, scientific_group=sci_group)
    if spec['id'] in CHART_HIDDEN:
        item['chart_hidden'] = CHART_HIDDEN[spec['id']]
    first = last = None
    if spec['loader'] == 'series':
        meta = _series_meta(spec['key'])
        if meta is None:
            return None
        item.update(label=meta['label'], unit=meta['unit'], kind=meta['kind'], source=meta['source'], licence=meta['licence'],
                    public=meta['rights_class'] == 'PUBLIC')
        first, last = meta['first'], meta['last']
    elif spec['loader'] == 'salinity':
        _, live_last = live_station_meta(station['station_id'])
        first = station.get('first')
        last = max((d for d in (station.get('last'), live_last) if d), default=None)
    elif spec['loader'] == 'supplement':
        days = sorted(_supplement_param_days(station['station_id'], spec['key'], True)[0])
        first, last = (days[0], days[-1]) if days else (None, None)
    elif spec['loader'] == 'rf_direct_v2':
        days = sorted(_rf_daily_map(station['station_id'], 'at_07h'))
        first, last = (days[0], days[-1]) if days else (None, None)
    elif spec['loader'] == 'fes_daily':
        days = sorted(_fes_daily_map(FES_POINT[mouth_key]))
        first, last = (days[0], days[-1]) if days else (None, None)
    elif spec['loader'] == 'meteo_station':
        arch = openmeteo_live.load_archive_daily().get(cell, {})
        days = sorted(arch)
        first, last = (days[0], days[-1]) if days else (None, None)
    elif spec['loader'] == 'driver':
        table = map_factors._drivers()[0]
        column = f'{mouth_key}:{spec["key"]}' if spec['mouth'] else spec['key']
        have = sorted(d for d, row in table.items() if row.get(column) is not None)
        if have:
            shift = timedelta(days=1 if spec['lagged'] else 0)
            first, last = (date.fromisoformat(have[0]) - shift).isoformat(), (date.fromisoformat(have[-1]) - shift).isoformat()
    elif spec['loader'] == 'fes_hourly':
        days = sorted(_fes_days(FES_POINT[mouth_key]))
        first, last = (days[0], days[-1]) if days else (None, None)
    if item['source']:
        item['source'] = item['source'].replace('{mouth}', mouth_label).replace('{cell}', cell)
    item.update(first=first, last=last, accessible=internal or item['public'], availability='SNAPSHOT', statistics=_statistics(spec, station))
    if spec['loader'] == 'salinity':
        item['statistic_labels'] = {k: STATISTIC_LABELS[k] for k in item['statistics']}
    return item


def _station_statistics(station_id):
    present = {r['statistic'] for r in research.snapshot()['by_unit'].get(station_id, [])}
    present |= {r['statistic'] for r in _live_salinity_rows(station_id)}
    found = [k for k, stats in SALINITY_ROWS.items() if present & set(stats)]
    return found or ['at_07h', 'daily_max']


def _statistics(spec, station=None):
    if spec['loader'] == 'salinity':
        return _station_statistics(station['station_id']) if station else list(STATISTICS)
    if spec['loader'] == 'series' and spec['native'] == 'hour':
        return ['daily_mean', 'daily_max']
    if spec['loader'] == 'supplement':
        return ['app_instant']
    return ['daily_value'] if spec['native'] == 'day' else ['hourly']


def _model_flag(configs, key, config):
    return bool(key) and key in configs[config]


def model_inputs(items, configs):
    rows = []
    for item in items:
        key = item['model_key']
        m1, m3 = _model_flag(configs, key, COMPARE_CONFIG), _model_flag(configs, key, PRIMARY_CONFIG)
        rows.append(dict(id=item['id'], group=item['group'], label=item['label'], unit=item['unit'], model_key=key,
                         **{COMPARE_CONFIG: m1, PRIMARY_CONFIG: m3}, serving=m3 if PRIMARY_CONFIG == 'M3' else m1,
                         direct_daily_v2_input=item.get('direct_daily_v2_input', False),
                         scientific_group=item.get('scientific_group', 'REFERENCE'),
                         role='INPUT' if (m1 or m3 or item.get('direct_daily_v2_input')) else 'REFERENCE_ONLY'))
    return rows


def _direct_daily_v2_meta(station, active_meteo_ids: set[str] | None = None):
    has_meteo = bool(active_meteo_ids)
    inputs = [
        {'key': 'latest / lag1 / lag3 / lag7 / mean14', 'label': 'Độ mặn thực đo lịch sử tại trạm & tuổi số đo', 'group': 'SALINITY'},
        {'key': 'sea_value / land_value', 'label': 'Độ mặn trạm lân cận phía biển và thượng lưu cùng tuyến', 'group': 'SALINITY'},
        {'key': 'chainage', 'label': f"Khoảng cách dọc sông từ cửa ({station.get('chainage_km') if station.get('chainage_km') is not None else '—'} km)", 'group': 'SPATIAL'},
        {'key': 'tide_max / tide_range', 'label': 'Triều thiên văn FES2022b (đỉnh triều & biên độ ngày)', 'group': 'HYDRO_TIDE'},
        {'key': 'sin_doy / cos_doy', 'label': 'Chu kỳ mùa vụ theo ngày trong năm', 'group': 'CALENDAR'},
    ]
    if has_meteo:
        inputs.extend([
            {'key': 'meteo_wind_max / meteo_onshore_mean / meteo_onshore_3d / meteo_msl', 'label': 'Gió cực đại, gió vào bờ (1 ngày & TB 3 ngày) và khí áp mực biển (Open-Meteo tại cửa sông)', 'group': 'METEO'},
            {'key': 'meteo_rain_7d / meteo_temp_mean / meteo_et0_7d', 'label': 'Tổng mưa 7 ngày, nhiệt độ TB và bốc hơi ET0 7 ngày (Open-Meteo theo tọa độ trạm)', 'group': 'METEO'},
        ])
        ref_only = [
            {'id': 'meteo_rh', 'label': 'Độ ẩm tương đối (Open-Meteo)', 'unit': '%'},
            {'id': 'meteo_wind_dir', 'label': 'Hướng gió thô theo độ (Open-Meteo)', 'unit': '°'},
        ]
        note = ('Mô hình dự báo độ mặn sử dụng chuỗi độ mặn thực đo, thủy triều, khoảng cách tới cửa sông và khí tượng Open-Meteo '
                '(huấn luyện trên Historical Forecast ≤ ngày phát, vận hành đồng bộ bằng Open-Meteo Forecast API để không bị trễ ERA5 5 ngày). '
                'Độ ẩm tương đối, hướng gió theo độ và các chuỗi tái phân tích ERA5 chỉ giữ để đối chiếu thêm.')
    else:
        ref_only = [
            {'id': 'meteo_precip', 'label': 'Lượng mưa ngày (Open-Meteo)', 'unit': 'mm'},
            {'id': 'meteo_temp', 'label': 'Nhiệt độ TB ngày (Open-Meteo)', 'unit': '°C'},
            {'id': 'meteo_rh', 'label': 'Độ ẩm tương đối (Open-Meteo)', 'unit': '%'},
            {'id': 'meteo_wind_speed', 'label': 'Tốc độ gió (Open-Meteo)', 'unit': 'm/s'},
            {'id': 'meteo_wind_dir', 'label': 'Hướng gió (Open-Meteo)', 'unit': '°'},
            {'id': 'meteo_onshore_wind', 'label': 'Gió hướng vào bờ (Open-Meteo)', 'unit': 'm/s'},
            {'id': 'meteo_et0', 'label': 'Bốc hơi tham chiếu ET0 (Open-Meteo)', 'unit': 'mm'},
        ]
        note = 'Nhóm khí tượng Open-Meteo kéo theo tọa độ (lat, lon) chỉ dùng để đối chiếu, phân tích và nghiên cứu mở rộng; KHÔNG nằm trong tập đặc trưng đầu vào của mô hình RF DIRECT_DAILY_V2.'
    return {
        'version': DIRECT_V2_MODEL_VERSION,
        'family': 'RF',
        'inputs': inputs,
        'meteo_reference_only': ref_only,
        'note': note,
    }


def page(station_id, internal):
    station = _station(station_id)
    active_meteo_ids = _active_direct_v2_meteo_ids()
    specs = [s for s in SPECS if s['loader'] in ('salinity', 'supplement')] if station.get('supplement') else \
        [s for s in SPECS if s['loader'] != 'supplement']
    items = [m for m in (_meta(spec, station, internal, active_meteo_ids) for spec in specs) if m]
    configs = map_factors._drivers()[1]
    location = station.get('location') or {}
    _, live_last = live_station_meta(station_id)
    effective_last = max((d for d in (station.get('last'), live_last) if d), default=None)
    groups = [dict(key=key, label=label, variables=[i for i in items if i['group'] == key]) for key, label in GROUPS]
    v2_meta = _direct_daily_v2_meta(station, active_meteo_ids)
    return dict(
        station=dict(station_id=station_id, name=station['name'], branch=station.get('branch'), river_system=station.get('river_system'),
                     chainage_km=station.get('chainage_km'), lat=location.get('lat'), lon=location.get('lon'),
                     coordinate_quality=location.get('coordinate_quality'), coordinate_basis=location.get('basis'),
                     first=station.get('first'), last=effective_last, data_through=effective_last,
                     catalog_version=research.snapshot()['catalog']['version'],
                     supplement=bool(station.get('supplement')), supplement_note=station.get('supplement_note'),
                     region_scope=station.get('region_scope'), province_doc=station.get('province_doc'),
                     linked_station=station.get('linked_station'),
                     sources=sorted({x['source_dataset'] for x in station.get('series') or []})),
        mapping=mapping(station), groups=groups, internal_access=internal,
        model_inputs=dict(primary=PRIMARY_CONFIG, compare=COMPARE_CONFIG, baseline='persistence', target='h07',
                          rows=model_inputs(items, configs),
                          direct_daily_v2=v2_meta,
                          note=v2_meta['note']))


def _merge_live_rows_pg(
    chosen: dict[str, tuple[float, str]],
    held: set[str],
    live_rows: list[dict],
    allowed_stats: tuple[str, ...],
    statistic: str,
    field: str,
    internal: bool,
) -> None:
    if not live_rows:
        return
    per_day: dict[str, list[dict]] = defaultdict(list)
    for row in live_rows:
        if row['statistic'] not in allowed_stats:
            continue
        value = row.get(field)
        if value is None:
            continue
        day = row['day']
        if not (internal or publication.observation_is_public(row)):
            if day not in chosen:
                held.add(day)
            continue
        per_day[day].append((value, row['source_dataset']))
    for day, entries in per_day.items():
        if statistic in ('daily_max', 'bulletin_max'):
            best_val, best_src = max(entries, key=lambda item: item[0])
            existing = chosen.get(day)
            if existing is None or best_val > existing[0]:
                chosen[day] = (best_val, best_src)
        elif day not in chosen or chosen[day][1] == 'tiengiang_live_2026_27':
            best_val, best_src = entries[-1]
            chosen[day] = (best_val, best_src)
        held.discard(day)


# ------------------------------------------------------------------ values
def _salinity_days_with_backend(station_id, internal, statistic, field):
    allowed_stats = SALINITY_ROWS[statistic]
    if _use_postgres_warehouse():
        try:
            chosen, held = salinity_warehouse.salinity_days(station_id, internal, allowed_stats, statistic, field)
            _merge_live_rows_pg(chosen, held, _live_salinity_rows(station_id), allowed_stats, statistic, field, internal)
            return chosen, held, 'POSTGRESQL_RLS'
        except salinity_warehouse.SalinityWarehouseUnavailable:
            pass
    held, chosen = set(), {}
    for is_live, rows in ((False, research.snapshot()['by_unit'].get(station_id, [])), (True, _live_salinity_rows(station_id))):
        for row in rows:
            if row['statistic'] not in allowed_stats:
                continue
            if row.get('supplement') and row.get('parameter') != 'salinity':
                continue   # supplement water level / pH share the 'app_instant' statistic
            value = row.get(field) if is_live else research._number(row[field])
            if value is None:
                continue
            day = row['day']
            if not (internal or publication.observation_is_public(row)):
                held.add(day)
                continue
            current = chosen.get(day)
            if statistic in ('daily_max', 'bulletin_max'):
                better = current is None or value > current[0]
            elif statistic == 'app_instant':
                gap = _from_07h(row.get('observation_time_local'))
                if current is None or gap < current[2]:
                    chosen[day] = (value, _timed_source(row), gap, row.get('value_note'))
                continue
            else:
                better = current is None or (not is_live and row['source_dataset'] < current[1])
            if better:
                chosen[day] = (value, row['source_dataset'], None, row.get('value_note'))
    return ({d: (v[0], f'{v[1]} · {v[3]}' if v[3] else v[1]) for d, v in chosen.items()},
            {d for d in held if d not in chosen},
            'SNAPSHOT_FILE')


def _salinity_days(station_id, internal, statistic, field):
    chosen, held, _ = _salinity_days_with_backend(station_id, internal, statistic, field)
    return chosen, held


def _timed_source(row):
    clock = (row.get('observation_time_local') or '')[:5]
    return f"{row['source_dataset']} · đo lúc {clock}" if clock else row['source_dataset']


def _supplement_marks(station_id, parameter):
    """All supplement readings of one parameter as ('YYYY-MM-DDTHH:MM', value), in time order (internal only)."""
    marks = []
    for row in research.snapshot()['by_unit'].get(station_id, []):
        if row.get('supplement') and row['parameter'] == parameter and row.get('observation_time_local'):
            value = research._number(row['value_native'])
            if value is not None:
                marks.append((f"{row['day']}T{row['observation_time_local'][:5]}", value))
    return sorted(set(marks))


def _from_07h(clock):
    """Minutes between an 'HH:MM' reading and 07:00 (unknown time sorts last)."""
    try:
        hours, minutes = (int(x) for x in (clock or '')[:5].split(':'))
    except ValueError:
        return 24 * 60
    return abs(hours * 60 + minutes - 7 * 60)


def _supplement_param_days(station_id, parameter, internal):
    """Staging-supplement water level / pH: {day: (value, source)} (reading closest to 07:00), withheld days."""
    chosen, held = {}, set()
    for row in research.snapshot()['by_unit'].get(station_id, []):
        if not row.get('supplement') or row['parameter'] != parameter:
            continue
        value = research._number(row['value_native'])
        if value is None:
            continue
        if not (internal or publication.observation_is_public(row)):
            held.add(row['day'])
            continue
        gap = _from_07h(row.get('observation_time_local'))
        if row['day'] not in chosen or gap < chosen[row['day']][2]:
            chosen[row['day']] = (value, _timed_source(row), gap)
    return {d: v[:2] for d, v in chosen.items()}, held - set(chosen)


def _meteo_daily_merged(cell: str, date_from: str, date_to: str) -> dict[str, dict]:
    """Return continuous daily meteorology keyed by ISO date from archive CSV + PostgreSQL + live Open-Meteo."""
    merged = dict(openmeteo_live.load_archive_daily().get(cell, {}))
    if os.getenv('WEBGIS_RESEARCH_MODE', 'snapshot').lower() == 'postgres':
        try:
            pg_rows = meteo_etl.daily_window_for_map([cell], date.fromisoformat(date_from), date.fromisoformat(date_to)).get(cell, {})
            for day, row in pg_rows.items():
                merged[day] = {**merged.get(day, {}), **row, 'day': day}
        except meteo_etl.MeteoEtlUnavailableError:
            pass
    today_vn = _today()
    win_start = (today_vn - timedelta(days=3)).isoformat()
    win_end = (today_vn + timedelta(days=10)).isoformat()
    if date_to >= win_start and date_from <= win_end:
        for day, row in openmeteo_live.fetch_station_forecast_daily(cell).items():
            merged[day] = {**row, **merged.get(day, {}), 'day': day}
    return merged


def _daily(spec, station, internal, statistic, days):
    """-> ({day: (value, source)}, withheld_days, statistic_label) for the requested days."""
    mouth_key = _mouth(station)[0]
    cell, _, _ = resolve_meteo_cell(station)
    source = (spec['source'] or '').replace('{mouth}', _mouth(station)[1]).replace('{cell}', cell)
    first, last = days[0], days[-1]
    if spec['loader'] == 'salinity':
        field = 'value_native' if spec['id'] == 'salinity' else 'value_ec_mS_m_in_ec_unified'
        found, held = _salinity_days(station['station_id'], internal, statistic, field)
        return {d: v for d, v in found.items() if first <= d <= last}, {d for d in held if first <= d <= last}, statistic
    if spec['loader'] == 'supplement':
        found, held = _supplement_param_days(station['station_id'], spec['key'], internal)
        return {d: v for d, v in found.items() if first <= d <= last}, {d for d in held if first <= d <= last}, 'app_instant'
    if spec['loader'] == 'rf_direct_v2':
        rf = _rf_daily_map(station['station_id'], statistic, internal)
        return {d: (rf[d][0], rf[d][1]) for d in days if d in rf}, set(), statistic
    if spec['loader'] == 'fes_daily':
        tide = _fes_daily_map(FES_POINT[mouth_key])
        key = spec['key']
        out = {d: (round(tide[d][key], 3), source) for d in days if d in tide and key in tide[d]}
        return out, set(), 'daily_value'
    if spec['loader'] == 'meteo_station':
        merged = _meteo_daily_merged(cell, first, last)
        col = spec['key']
        out = {}
        for day in days:
            row = merged.get(day)
            val = _finite((row or {}).get(col))
            if val is not None:
                out[day] = (round(val, 3), row.get('source_code') or source)
        return out, set(), 'daily_value'
    if spec['loader'] == 'driver':
        table = map_factors._drivers()[0]
        column = f'{mouth_key}:{spec["key"]}' if spec['mouth'] else spec['key']
        out = {}
        for day in days:
            stored = (date.fromisoformat(day) + timedelta(days=1)).isoformat() if spec['lagged'] else day
            value = _finite(table.get(stored, {}).get(column))
            if value is not None:
                out[day] = (round(value, 4), source)
        return out, set(), 'daily_value'
    if spec['loader'] in ('series', 'fes_hourly'):
        data, source = (_series_days(spec['key']), _series_meta(spec['key'])['source']) if spec['loader'] == 'series' else (_fes_days(FES_POINT[mouth_key]), source)
        out = {}
        for day in days:
            values = [v for _, v in data.get(day, [])]
            if values:
                pick = max(values) if statistic == 'daily_max' else sum(values) / len(values)
                out[day] = (round(pick, 4), source)
        label = ('daily_max' if statistic == 'daily_max' else 'daily_mean') if spec['native'] == 'hour' else 'daily_value'
        return out, set(), label
    return {}, set(), 'daily_value'


def _hourly(spec, station, days):
    if spec['loader'] == 'supplement':
        wanted = set(days)
        return [m for m in _supplement_marks(station['station_id'], spec['key']) if m[0][:10] in wanted], spec['source']
    if spec['loader'] == 'series':
        data, source = _series_days(spec['key']), _series_meta(spec['key'])['source']
    else:
        data, source = _fes_days(FES_POINT[_mouth(station)[0]]), spec['source'].replace('{mouth}', _mouth(station)[1])
    return [(stamp, value) for day in days for stamp, value in data.get(day, [])], source


def _check_vars(raw):
    names = [s['id'] for s in SPECS if s['id'] != 'tide_hourly'] if raw == 'all' else [n for n in (raw or 'salinity').split(',') if n]
    unknown = [n for n in names if n not in BY_ID]
    if unknown:
        raise WorkspaceError(422, f'Biến không có trong trang trạm: {", ".join(unknown)}.')
    return list(dict.fromkeys(names))


def series(station_id, internal, vars_, date_from, date_to, resolution='auto', statistic='at_07h'):
    station = _station(station_id)
    names = _check_vars(vars_)
    if statistic not in STATISTICS or resolution not in RESOLUTIONS:
        raise WorkspaceError(422, 'statistic hoặc resolution không được hỗ trợ.')
    if date_to < date_from:
        raise WorkspaceError(422, 'date_to phải sau hoặc bằng date_from.')
    days = _days(date_from, date_to)
    if len(days) > SPAN_MAX_DAYS:
        raise WorkspaceError(422, f'Khoảng ngày tối đa {SPAN_MAX_DAYS} ngày.')
    metas = {n: _meta(BY_ID[n], station, internal) for n in names}
    hourly_ok = any(m and m['accessible'] and BY_ID[n]['native'] == 'hour' for n, m in metas.items())
    applied = resolve_resolution(resolution, len(days), hourly_ok)
    if applied == 'hour' and len(days) > HOURLY_MAX_DAYS:
        raise WorkspaceError(422, f'Độ phân giải giờ chỉ cho khoảng tối đa {HOURLY_MAX_DAYS} ngày.')
    out, held_vars = [], []
    for name in names:
        spec, meta = BY_ID[name], metas[name]
        if meta is None:
            raise WorkspaceError(503, dict(code='STATION_PAGE_SERIES_MISSING', fallback='NONE', message=name))
        entry = dict(meta, withheld=False, reason=None, points=[])
        if not meta['accessible']:
            entry.update(withheld=True, reason=RESTRICTED_REASON, status='WITHHELD')
            held_vars.append(dict(id=name, label=meta['label'], reason=RESTRICTED_REASON))
            out.append(entry)
            continue
        if applied == 'hour' and spec['native'] == 'hour':
            points, source = _hourly(spec, station, days)
            entry.update(statistic='hourly', resolution='hour', source=source,
                         points=[dict(time=f'{stamp}+07:00', value=round(value, 4), status='OK', source=source) for stamp, value in points])
        else:
            found, held, label = _daily(spec, station, internal, statistic, days)
            raw = [(d, found[d][0] if d in found else None, found[d][1] if d in found else None) for d in days]
            level = 'day' if applied in ('hour', 'day') else applied
            entry.update(statistic=label, resolution=level, points=aggregate(raw, level, held),
                         statistic_meaning=STATISTIC_MEANING.get(label))
            if held:
                entry['withheld_days'] = len(held)
        values = [p for p in entry['points'] if p['status'] == 'OK']
        entry['status'] = 'OK' if values else ('WITHHELD' if any(p['status'] == 'WITHHELD' for p in entry['points']) else 'NO_DATA')
        out.append(entry)
    result = dict(station_id=station_id, name=station['name'], date_from=date_from, date_to=date_to, resolution=applied,
                  resolution_requested=resolution, statistic=statistic, variables=out, withheld=held_vars)
    result['rows'] = long_rows(result)
    return result


def long_rows(result):
    rows = []
    for variable in result['variables']:
        if variable['withheld']:
            continue
        for point in variable['points']:
            base = dict(variable=variable['id'], unit=variable['unit'], source=point.get('source') or variable['source'],
                        kind=variable['kind'], licence=variable['licence'], status=point['status'])
            if variable['resolution'] in ('hour', 'day'):
                rows.append(dict(base, time_local=point['time'], value=point['value'], statistic=variable['statistic'], n_days=1 if point['value'] is not None else 0))
            else:
                for stat, key in (('mean', 'mean'), ('max', 'max')):
                    rows.append(dict(base, time_local=point['time'], value=point[key], statistic=f'{variable["resolution"]}_{stat}', n_days=point['n_days']))
    return rows


CSV_COLUMNS = ('time_local', 'variable', 'value', 'unit', 'statistic', 'source', 'kind', 'licence', 'status', 'n_days')


def series_csv(result, internal):
    out = io.StringIO()
    held = result['withheld']
    out.write('# Cột bị giữ lại: ' + ('; '.join(f'{h["id"]} ({h["label"]}) - {h["reason"]}' for h in held) if held else 'không có') + '\n')
    partly = [(v['id'], v['withheld_days']) for v in result['variables'] if v.get('withheld_days')]
    if partly:
        out.write('# Ngày bị giữ lại vì nguồn chưa công bố: ' + '; '.join(f'{i}: {n} ngày' for i, n in partly) + '\n')
    out.write(f'# Trạm {result["station_id"]} · {result["date_from"]} đến {result["date_to"]} · độ phân giải {result["resolution"]} · kiểu số liệu {result["statistic"]}\n')
    out.write('# Ô trống = không có số liệu (status NO_DATA), không phải 0. Giờ địa phương UTC+7.\n')
    writer = csv.writer(out, lineterminator='\n')
    writer.writerow(CSV_COLUMNS)
    for row in result['rows']:
        value = '' if row['value'] is None else repr(round(row['value'], 4))
        writer.writerow([row['time_local'], row['variable'], value, row['unit'], row['statistic'], row['source'] or '', row['kind'], row['licence'], row['status'], row['n_days']])
    return out.getvalue()


# ------------------------------------------------------------------ latest
def _today():
    return datetime.now(VN).date()


def _item(spec_id, label, unit, value, time, source, kind, status, availability, **extra):
    return dict(variable=spec_id, label=label, unit=unit, value=value if status == 'AVAILABLE' else None, time=time if status == 'AVAILABLE' else None,
                source=source if status == 'AVAILABLE' else None, kind=kind, status=status, availability=availability, **extra)


def _latest_daily(spec, station, internal, statistic, today, lookback):
    meta = _meta(spec, station, internal)
    if meta is None:
        return None
    if not meta['accessible']:
        return _item(spec['id'], meta['label'], meta['unit'], None, None, None, meta['kind'], 'WITHHELD', 'NONE', reason=RESTRICTED_REASON)
    days = _days((today - timedelta(days=lookback)).isoformat(), today.isoformat())
    found, held, label = _daily(spec, station, internal, statistic, days)
    if found:
        day = max(found)
        value, source = found[day]
        clock = source.rsplit('đo lúc ', 1)[1] if label == 'app_instant' and 'đo lúc ' in (source or '') else None
        stamp = day + ('T07:00+07:00' if label == 'at_07h' else f'T{clock}+07:00' if clock else '')
        return _item(spec['id'], meta['label'], meta['unit'], value, stamp, source, meta['kind'], 'AVAILABLE',
                     'SNAPSHOT', statistic=label)
    return _item(spec['id'], meta['label'], meta['unit'], None, None, None, meta['kind'], 'WITHHELD' if held else 'NO_DATA', 'NONE')


def _live_meteo(station, today):
    if os.getenv('WEBGIS_RESEARCH_MODE', 'snapshot').lower() != 'postgres':
        return None
    code = resolve_meteo_cell(station)[0]
    try:
        rows = meteo_etl.daily_window_for_map([code], today - timedelta(days=10), today).get(code, {})
    except meteo_etl.MeteoEtlUnavailableError as exc:
        raise WorkspaceError(503, dict(code='METEO_ETL_UNAVAILABLE', fallback='NONE')) from exc
    return rows


def _meteo_latest(station, internal, today):
    location = station.get('location') or {}
    lat, lon = _finite(location.get('lat')), _finite(location.get('lon'))
    live_api = openmeteo_live.fetch_live_weather(lat, lon)
    pg_rows = _live_meteo(station, today)
    cell, _, _ = resolve_meteo_cell(station)
    archive = openmeteo_live.load_archive_daily().get(cell, {})

    fields = (
        ('meteo_temp', 'Nhiệt độ', '°C', 'temp_c', 'temp_mean_c'),
        ('meteo_rh', 'Độ ẩm tương đối', '%', 'rh_pct', 'rh_mean_pct'),
        ('meteo_precip', 'Lượng mưa ngày', 'mm', 'precip_mm', 'precip_sum_mm'),
        ('meteo_wind_speed', 'Tốc độ gió', 'm/s', 'wind_speed_ms', 'wind_speed_mean_ms'),
        ('meteo_wind_dir', 'Hướng gió', '°', 'wind_dir_deg', 'wind_dir_dominant_deg'),
        ('meteo_onshore_wind', 'Gió hướng vào bờ', 'm/s', 'onshore_wind_ms', 'onshore_wind_mean_ms'),
        ('meteo_et0', 'Bốc hơi tham chiếu ET0', 'mm', 'et0_mm', 'et0_sum_mm'),
        ('msl', 'Khí áp mực biển', 'hPa', 'pressure_hpa', 'msl_pressure_mean_hpa'),
    )
    active_meteo_ids = _active_direct_v2_meteo_ids()
    items = []
    for var_id, label, unit, api_key, col in fields:
        is_v2_input = var_id in active_meteo_ids
        sci_group = 'DIRECT_DAILY_V2_INPUT' if is_v2_input else 'METEO_REFERENCE'
        live_val = _finite((live_api or {}).get(api_key))
        if live_val is not None:
            items.append(_item(
                var_id, label, unit, round(live_val, 3),
                live_api.get('current_time') or live_api.get('today_date') or today.isoformat(),
                live_api['source'], 'GRID', 'AVAILABLE', 'LIVE',
                direct_daily_v2_input=is_v2_input, scientific_group=sci_group,
            ))
            continue

        # Fallback 1: PostgreSQL meteo_etl
        if pg_rows:
            day = max((d for d, r in pg_rows.items() if _finite(r.get(col)) is not None), default=None)
            if day is not None:
                source = map_factors._meteo_source_info(pg_rows[day])[2]
                items.append(_item(
                    var_id, label, unit, round(_finite(pg_rows[day][col]), 3), day, source,
                    'GRID', 'AVAILABLE', 'SNAPSHOT',
                    direct_daily_v2_input=is_v2_input, scientific_group=sci_group,
                ))
                continue

        # Fallback 2: Open-Meteo archive CSV for cell
        arch_day = max((d for d, r in archive.items() if d <= today.isoformat() and _finite(r.get(col)) is not None), default=None)
        if arch_day is not None:
            items.append(_item(
                var_id, label, unit, round(_finite(archive[arch_day][col]), 3), arch_day,
                f'Open-Meteo Archive CSV ({cell})', 'GRID', 'AVAILABLE', 'SNAPSHOT',
                direct_daily_v2_input=is_v2_input, scientific_group=sci_group,
            ))
            continue

        items.append(_item(
            var_id, label, unit, None, None, None, 'GRID', 'NO_DATA', 'NONE',
            direct_daily_v2_input=is_v2_input, scientific_group=sci_group,
        ))
    return items


def _rf_today_cached(station_id: str, today_iso: str) -> dict | None:
    """Today's DIRECT_DAILY_V2 value (h=1 from yesterday) after the persistence gate.

    Not memoised here: trained_daily caches the inference itself, and a failed read must not stick for the day."""
    try:
        from backend.services import trained_daily
        if not trained_daily.bundle():
            return None
        today_d = date.fromisoformat(today_iso)
        yesterday_iso = (today_d - timedelta(days=1)).isoformat()
        for kind in ('h07', 'peak2', 'morning'):
            vals, meta = trained_daily.reference_values(today_iso, yesterday_iso, kind, 'RF')
            ec = _finite(vals.get(station_id))
            if ec is None:
                continue
            decision = ((meta.get('gate') or {}).get('stations') or {}).get(station_id) or {}
            persistence = decision.get('source') == 'PERSISTENCE'
            return {
                'value': round(ec * 0.0064, 3),
                'time': today_iso,
                'source': (f"Giữ số đo cuối (persistence) — mô hình RF chưa vượt persistence ở trạm này ({kind}, D+1)"
                           if persistence else f"Mô hình RF DIRECT_DAILY_V2 ({kind}, mốc {yesterday_iso} → D+1)"),
                'target_type': kind,
                'horizon': 1,
                'value_source': decision.get('source') or 'MODEL',
                'gate_reason': decision.get('reason'),
                'status_note': meta.get('status'),
            }
    except Exception:
        return None
    return None


def _tide_latest(station, internal, today):
    mouth_key, mouth_label, _ = _mouth(station)
    items = [_latest_daily(BY_ID[i], station, internal, 'at_07h', today, 3) for i in ('tide_max', 'tide_range')]
    hourly_spec = BY_ID['tide_hourly']
    if internal:
        points, source = _hourly(hourly_spec, station, [today.isoformat()])
        items.append(_item('tide_hourly', hourly_spec['label'], 'cm', points[-1][1] if points else None, points[-1][0] + '+07:00' if points else None, source,
                           'MODEL', 'AVAILABLE' if points else 'NO_DATA', 'SNAPSHOT' if points else 'NONE',
                           hourly=[[f'{t}+07:00', round(v, 2)] for t, v in points],
                           direct_daily_v2_input=False, scientific_group='HYDRO_REFERENCE'))
    else:
        items.append(_item('tide_hourly', hourly_spec['label'], 'cm', None, None, None, 'MODEL', 'WITHHELD', 'NONE',
                           reason=RESTRICTED_REASON, direct_daily_v2_input=False, scientific_group='HYDRO_REFERENCE'))
    for spec_id in ('q_kratie', 'wl_tanchau'):
        items.append(_latest_daily(BY_ID[spec_id], station, internal, 'at_07h', today, 400))
    return [i for i in items if i]


def _supplement_latest(station, internal, today):
    """Staging-supplement point: its own latest readings only; no RF, no FES tide, weather only from its own coordinates."""
    station_id = station['station_id']
    stat = _station_statistics(station_id)[0]
    items = []
    for spec_id, statistic, label in (('salinity', stat, f'Độ mặn gần nhất ({STATISTIC_LABELS[stat]})'),
                                      ('app_ph', 'app_instant', 'pH gần nhất (app MEKONG)')):
        item = _latest_daily(BY_ID[spec_id], station, internal, statistic, today, 4000)
        if not item or (item.get('status') == 'NO_DATA' and spec_id != 'salinity'):
            continue
        item['label'] = label
        if item.get('time'):
            item['age_days'] = (today - date.fromisoformat(item['time'][:10])).days
        items.append(item)
    location = station.get('location') or {}
    meteo_items = _meteo_latest(station, internal, today) if location else []
    groups = [dict(key='SALINITY', label=GROUPS[0][1], items=items)]
    if meteo_items:
        groups.append(dict(key='METEO', label=GROUPS[2][1], items=meteo_items))
    first = items[0] if items else {}
    note = ('Điểm bổ sung nội bộ: chỉ hiện số đo của chính điểm này; không có mô hình RF, không ghép triều FES'
            + ('' if location else ' và không ghép khí tượng vì điểm chưa có tọa độ') + '.')
    return dict(
        station_id=station_id, name=station['name'], today=today.isoformat(), groups=groups, mapping=None,
        near_realtime_summary=dict(today=today.isoformat(), chainage_km=None, lat=location.get('lat'), lon=location.get('lon'),
                                   latest_observed_salinity_date=(first.get('time') or '')[:10] or None,
                                   latest_observed_salinity_g_l=first.get('value'), latest_observed_age_days=first.get('age_days'),
                                   latest_observed_statistic=stat, rf_today_g_l=None, rf_model_version=None,
                                   weather_availability='NONE' if not meteo_items else 'ARCHIVE_FALLBACK', honesty_note=note),
        note=note, supplement=True)


def latest(station_id, internal):
    station = _station(station_id)
    today = _today()
    if station.get('supplement'):
        return _supplement_latest(station, internal, today)
    salinity = [_latest_daily(BY_ID[i], station, internal, stat, today, 1500) for i, stat in (('salinity', 'at_07h'), ('salinity', 'daily_max'), ('ec', 'at_07h'))]
    for item, label in zip(salinity, ('Độ mặn thực đo gần nhất (07h)', 'Độ mặn cực đại ngày gần nhất', 'EC quy đổi gần nhất (07h)')):
        item['label'] = label
        item['direct_daily_v2_input'] = True
        item['scientific_group'] = 'DIRECT_DAILY_V2_INPUT'
        if item.get('time'):
            obs_day = date.fromisoformat(item['time'][:10])
            item['age_days'] = (today - obs_day).days

    rf_today = _rf_today_cached(station_id, today.isoformat())
    if rf_today is not None:
        rf_item = _item(
            'rf_today', 'Dự báo RF DIRECT_DAILY_V2 hôm nay', 'g/L',
            rf_today['value'], rf_today['time'], rf_today['source'],
            'MODEL', 'AVAILABLE', 'SNAPSHOT',
            direct_daily_v2_input=False, scientific_group='MODEL_OUTPUT',
            target_type=rf_today['target_type'], horizon=rf_today['horizon'],
        )
    else:
        rf_item = _item(
            'rf_today', 'Dự báo RF DIRECT_DAILY_V2 hôm nay', 'g/L',
            None, None, None, 'MODEL', 'NO_DATA', 'NONE',
            direct_daily_v2_input=False, scientific_group='MODEL_OUTPUT',
            reason='Trạm chưa nằm trong tập huấn luyện DIRECT_DAILY_V2.',
        )
    salinity.insert(0, rf_item)

    tide_items = _tide_latest(station, internal, today)
    for item in tide_items:
        if item['variable'] in ('tide_max', 'tide_range'):
            item['direct_daily_v2_input'] = True
            item['scientific_group'] = 'DIRECT_DAILY_V2_INPUT'
        else:
            item['direct_daily_v2_input'] = False
            item['scientific_group'] = 'HYDRO_REFERENCE'

    meteo_items = _meteo_latest(station, internal, today)
    groups = [dict(key='SALINITY', label=GROUPS[0][1], items=salinity),
              dict(key='HYDRO_TIDE', label=GROUPS[1][1], items=tide_items),
              dict(key='METEO', label=GROUPS[2][1], items=meteo_items)]

    obs_07 = salinity[1]
    location = station.get('location') or {}
    weather_live = any(m.get('availability') == 'LIVE' for m in meteo_items)
    return dict(
        station_id=station_id, name=station['name'], today=today.isoformat(),
        groups=groups, mapping=mapping(station),
        near_realtime_summary=dict(
            today=today.isoformat(),
            chainage_km=station.get('chainage_km'),
            lat=location.get('lat'),
            lon=location.get('lon'),
            latest_observed_salinity_date=obs_07.get('time')[:10] if obs_07.get('time') else None,
            latest_observed_salinity_g_l=obs_07.get('value'),
            latest_observed_age_days=obs_07.get('age_days'),
            rf_today_g_l=rf_today['value'] if rf_today else None,
            rf_model_version=DIRECT_V2_MODEL_VERSION,
            weather_availability='LIVE' if weather_live else 'ARCHIVE_FALLBACK',
            honesty_note=(
                'Không giả lập cảm biến độ mặn thời gian thực; độ mặn thực đo giữ đúng mốc ngày bản tin gần nhất, '
                'kết hợp thời tiết Open-Meteo theo tọa độ (lat, lon), triều thiên văn FES2022b trong ngày và dự báo RF DIRECT_DAILY_V2.'
            ),
        ),
        note='Mỗi giá trị ghi thời điểm của chính nó; nguồn chưa có số liệu thì hiện NO_DATA, không điền thay.',
    )


# ------------------------------------------------------------------ continuous wide dataset (Open-Meteo + FES2022b spine LEFT JOIN salinity & RF)
def _round_opt(val, digits=3):
    v = _finite(val)
    return round(v, digits) if v is not None else None


def _bucket_stats(values: list[float]) -> tuple[float | None, float | None, int]:
    if not values:
        return None, None, 0
    return round(sum(values) / len(values), 3), round(max(values), 3), len(values)


def _continuous_archive_buckets(cell: str, d_from: date, d_to: date, resolution: str) -> list[dict]:
    archive = _meteo_daily_merged(cell, d_from.isoformat(), d_to.isoformat())
    buckets: dict[str, dict] = {}
    order: list[str] = []
    cur = d_from
    while cur <= d_to:
        day_iso = cur.isoformat()
        bkey = _period(day_iso, resolution)
        if bkey not in buckets:
            buckets[bkey] = dict(
                bucket_date=bkey, total_days=0, meteo_days=0, sources=set(),
                precip=[], temp_mean=[], temp_max=[], rh=[], et0=[], wspd_mean=[], wspd_max=[], wdir=[], onshore=[], msl=[],
            )
            order.append(bkey)
        slot = buckets[bkey]
        slot['total_days'] += 1
        row = archive.get(day_iso)
        if row:
            slot['meteo_days'] += 1
            if row.get('source_code'):
                slot['sources'].add(row['source_code'])
            for field, target in (
                ('precip_sum_mm', 'precip'), ('temp_mean_c', 'temp_mean'), ('temp_max_c', 'temp_max'),
                ('rh_mean_pct', 'rh'), ('et0_sum_mm', 'et0'), ('wind_speed_mean_ms', 'wspd_mean'),
                ('wind_speed_max_ms', 'wspd_max'), ('wind_dir_dominant_deg', 'wdir'),
                ('onshore_wind_mean_ms', 'onshore'), ('msl_pressure_mean_hpa', 'msl'),
            ):
                val = _finite(row.get(field))
                if val is not None:
                    slot[target].append(val)
        cur += timedelta(days=1)

    out = []
    for bkey in order:
        s = buckets[bkey]
        out.append({
            'bucket_date': bkey,
            'total_days': s['total_days'],
            'meteo_days': s['meteo_days'],
            'meteo_source_flag': '+'.join(sorted(s['sources'])) if s['sources'] else None,
            'precip_avg_mm': round(sum(s['precip']) / len(s['precip']), 3) if s['precip'] else None,
            'precip_max_mm': round(max(s['precip']), 3) if s['precip'] else None,
            'precip_total_mm': round(sum(s['precip']), 3) if s['precip'] else None,
            'temp_avg_c': round(sum(s['temp_mean']) / len(s['temp_mean']), 3) if s['temp_mean'] else None,
            'temp_max_c': round(max(s['temp_max'] or s['temp_mean']), 3) if (s['temp_max'] or s['temp_mean']) else None,
            'rh_avg_pct': round(sum(s['rh']) / len(s['rh']), 2) if s['rh'] else None,
            'rh_max_pct': round(max(s['rh']), 2) if s['rh'] else None,
            'et0_avg_mm': round(sum(s['et0']) / len(s['et0']), 3) if s['et0'] else None,
            'et0_max_mm': round(max(s['et0']), 3) if s['et0'] else None,
            'et0_total_mm': round(sum(s['et0']), 3) if s['et0'] else None,
            'wind_speed_avg_ms': round(sum(s['wspd_mean']) / len(s['wspd_mean']), 3) if s['wspd_mean'] else None,
            'wind_speed_max_ms': round(max(s['wspd_max'] or s['wspd_mean']), 3) if (s['wspd_max'] or s['wspd_mean']) else None,
            'wind_dir_deg': round(sum(s['wdir']) / len(s['wdir']), 1) if s['wdir'] else None,
            'onshore_wind_avg_ms': round(sum(s['onshore']) / len(s['onshore']), 3) if s['onshore'] else None,
            'onshore_wind_max_ms': round(max(s['onshore']), 3) if s['onshore'] else None,
            'msl_avg_hpa': round(sum(s['msl']) / len(s['msl']), 2) if s['msl'] else None,
            'msl_max_hpa': round(max(s['msl']), 2) if s['msl'] else None,
        })
    return out


def default_continuous_window(station_id: str, span_days: int = 365) -> tuple[str, str]:
    cell = resolve_meteo_cell(station_id)[0]
    arch = openmeteo_live.load_archive_daily().get(cell, {})
    _, live_last = live_station_meta(station_id)
    candidates = [d for d in (max(arch) if arch else None, live_last) if d]
    today = _today()
    end_d = min(today, date.fromisoformat(max(candidates))) if candidates else today
    start_d = end_d - timedelta(days=span_days - 1)
    return start_d.isoformat(), end_d.isoformat()


def continuous_dataset(station_id, internal, date_from=None, date_to=None, resolution='day', statistic='at_07h'):
    """Continuous Open-Meteo + FES2022b dataset LEFT JOINed with observed salinity (NULL if missing) and RF forecast."""
    station = _station(station_id)
    if statistic not in STATISTICS or resolution not in ('day', 'week', 'month'):
        raise WorkspaceError(422, 'statistic hoặc resolution không được hỗ trợ.')
    if not date_from or not date_to:
        def_from, def_to = default_continuous_window(station_id)
        date_from = date_from or def_from
        date_to = date_to or def_to
    try:
        d_from, d_to = date.fromisoformat(date_from), date.fromisoformat(date_to)
    except ValueError as exc:
        raise WorkspaceError(422, 'Ngày phải theo dạng YYYY-MM-DD.') from exc
    if d_to < d_from:
        raise WorkspaceError(422, 'date_to phải sau hoặc bằng date_from.')
    if (d_to - d_from).days + 1 > SPAN_MAX_DAYS:
        raise WorkspaceError(422, f'Khoảng ngày tối đa {SPAN_MAX_DAYS} ngày.')

    mouth_key, mouth_label, _ = _mouth(station)
    cell, own_cell, distance = resolve_meteo_cell(station)
    location = station.get('location') or {}

    engine = 'ARCHIVE_FALLBACK'
    meteo_buckets: list[dict]
    if os.getenv('WEBGIS_RESEARCH_MODE', 'snapshot').lower() == 'postgres':
        try:
            pg_buckets = meteo_etl.station_continuous_aggregated(cell, d_from, d_to, resolution)
            engine = 'POSTGRES_DATE_TRUNC'
            # Supplement pre-2024 or empty PG buckets cleanly with Open-Meteo archive CSV (no fabricated numbers)
            if any(b['meteo_days'] == 0 for b in pg_buckets):
                arch_map = {b['bucket_date']: b for b in _continuous_archive_buckets(cell, d_from, d_to, resolution)}
                meteo_buckets = [
                    arch_map[b['bucket_date']] if b['meteo_days'] == 0 and arch_map.get(b['bucket_date'], {}).get('meteo_days', 0) > 0 else b
                    for b in pg_buckets
                ]
            else:
                meteo_buckets = pg_buckets
        except meteo_etl.MeteoEtlUnavailableError:
            meteo_buckets = _continuous_archive_buckets(cell, d_from, d_to, resolution)
    else:
        meteo_buckets = _continuous_archive_buckets(cell, d_from, d_to, resolution)

    # Left-join continuous FES2022b tide, observed salinity, and RF predictions onto the continuous spine
    borrowed = bool(station.get('supplement'))   # supplement points: no FES mouth proxy; meteo only from own coordinates
    if borrowed and not location:
        meteo_buckets = [dict(b, **{k: None for k in b if k not in ('bucket_date', 'total_days', 'meteo_days', 'meteo_source_flag')},
                              meteo_days=0, meteo_source_flag=None) for b in meteo_buckets]
    tide_map = {} if borrowed else _fes_daily_map(FES_POINT[mouth_key])
    obs_map, held_days, sal_backend = _salinity_days_with_backend(station_id, internal, statistic, 'value_native')
    rf_map = _rf_daily_map(station_id, statistic, internal)

    tide_max_vals: dict[str, list[float]] = defaultdict(list)
    tide_rng_vals: dict[str, list[float]] = defaultdict(list)
    obs_vals: dict[str, list[float]] = defaultdict(list)
    obs_srcs: dict[str, set[str]] = defaultdict(set)
    obs_held_buckets: set[str] = set()
    rf_vals: dict[str, list[float]] = defaultdict(list)
    rf_tags: dict[str, set[str]] = defaultdict(set)

    cur = d_from
    while cur <= d_to:
        day_iso = cur.isoformat()
        bkey = _period(day_iso, resolution)
        t = tide_map.get(day_iso)
        if t:
            tide_max_vals[bkey].append(t['tide_max'])
            tide_rng_vals[bkey].append(t['tide_range'])
        if day_iso in obs_map:
            obs_vals[bkey].append(obs_map[day_iso][0])
            obs_srcs[bkey].add(obs_map[day_iso][1])
        elif day_iso in held_days:
            obs_held_buckets.add(bkey)
        if day_iso in rf_map:
            rf_vals[bkey].append(rf_map[day_iso][0])
            rf_tags[bkey].add(rf_map[day_iso][1])
        cur += timedelta(days=1)

    rows = []
    for mb in meteo_buckets:
        bkey = mb['bucket_date']
        tmax_avg, tmax_peak, _ = _bucket_stats(tide_max_vals.get(bkey, []))
        trng_avg, trng_peak, _ = _bucket_stats(tide_rng_vals.get(bkey, []))
        obs_avg, obs_max, obs_days = _bucket_stats(obs_vals.get(bkey, []))
        rf_avg, rf_max, rf_days = _bucket_stats(rf_vals.get(bkey, []))
        if obs_days > 0 and rf_days > 0:
            sal_flag = 'OBSERVED_AND_RF'
        elif obs_days > 0:
            sal_flag = 'OBSERVED_ONLY'
        elif bkey in obs_held_buckets:
            sal_flag = 'WITHHELD'
        elif rf_days > 0:
            sal_flag = 'RF_FORECAST_ONLY'
        else:
            sal_flag = 'NO_SALINITY_DATA'

        rows.append({
            'bucket_date': bkey,
            'total_days': mb['total_days'],
            'salinity_obs_avg_g_l': obs_avg,
            'salinity_obs_max_g_l': obs_max,
            'salinity_obs_days': obs_days,
            'salinity_obs_source': '; '.join(sorted(obs_srcs.get(bkey, ()))) or None,
            'salinity_rf_avg_g_l': rf_avg,
            'salinity_rf_max_g_l': rf_max,
            'salinity_rf_days': rf_days,
            'salinity_source_flag': sal_flag,
            'rf_model_flag': '+'.join(sorted(rf_tags.get(bkey, set()))) or None,
            'tide_max_avg_cm': tmax_avg,
            'tide_max_peak_cm': tmax_peak,
            'tide_range_avg_cm': trng_avg,
            'tide_range_peak_cm': trng_peak,
            'precip_total_mm': _round_opt(mb.get('precip_total_mm'), 2),
            'precip_max_mm': _round_opt(mb.get('precip_max_mm'), 2),
            'temp_avg_c': _round_opt(mb.get('temp_avg_c'), 2),
            'temp_max_c': _round_opt(mb.get('temp_max_c'), 2),
            'rh_avg_pct': _round_opt(mb.get('rh_avg_pct'), 1),
            'rh_max_pct': _round_opt(mb.get('rh_max_pct'), 1),
            'wind_speed_avg_ms': _round_opt(mb.get('wind_speed_avg_ms'), 2),
            'wind_speed_max_ms': _round_opt(mb.get('wind_speed_max_ms'), 2),
            'wind_dir_deg': _round_opt(mb.get('wind_dir_deg'), 1),
            'onshore_wind_avg_ms': _round_opt(mb.get('onshore_wind_avg_ms'), 2),
            'onshore_wind_max_ms': _round_opt(mb.get('onshore_wind_max_ms'), 2),
            'et0_total_mm': _round_opt(mb.get('et0_total_mm'), 2),
            'et0_max_mm': _round_opt(mb.get('et0_max_mm'), 2),
            'msl_avg_hpa': _round_opt(mb.get('msl_avg_hpa'), 2),
            'meteo_days': mb.get('meteo_days', 0),
            'meteo_source_flag': mb.get('meteo_source_flag'),
        })

    return {
        'station_id': station_id,
        'name': station['name'],
        'chainage_km': station.get('chainage_km'),
        'lat': location.get('lat'),
        'lon': location.get('lon'),
        'mouth_label': mouth_label,
        'meteo_cell': None if borrowed and not location else cell,
        'meteo_own_cell': own_cell,
        'meteo_distance_km': distance,
        'date_from': date_from,
        'date_to': date_to,
        'resolution': resolution,
        'statistic': statistic,
        'statistic_meaning': STATISTIC_MEANING.get(statistic),
        'aggregation_engine': engine,
        'salinity_backend': sal_backend,
        'summary': {
            'buckets': len(rows),
            'total_days': sum(r['total_days'] for r in rows),
            'observed_salinity_days': sum(r['salinity_obs_days'] for r in rows),
            'rf_forecast_days': sum(r['salinity_rf_days'] for r in rows),
            'meteo_days': sum(r['meteo_days'] for r in rows),
            'tide_buckets': sum(1 for r in rows if r['tide_max_avg_cm'] is not None),
        },
        'note': ('Điểm bổ sung nội bộ: chỉ hiện số đo của chính điểm này; không ghép triều FES, '
                 + ('không ghép khí tượng vì điểm không có tọa độ.' if not location else 'khí tượng theo ô lưới gần tọa độ gần đúng.'))
                if borrowed else 'Chuỗi ngày liên tục từ Open-Meteo & FES2022b, LEFT JOIN với độ mặn thực đo (giữ NULL/ô trống nếu thiếu bản tin) và cột dự báo RF tách riêng.',
        'rows': rows,
    }


CONTINUOUS_CSV_COLUMNS = (
    'bucket_date', 'station_id', 'station_name', 'chainage_km', 'resolution',
    'salinity_obs_avg_g_l', 'salinity_obs_max_g_l', 'salinity_obs_days', 'salinity_obs_source',
    'salinity_rf_avg_g_l', 'salinity_rf_max_g_l', 'salinity_source_flag', 'rf_model_flag',
    'tide_max_avg_cm', 'tide_max_peak_cm', 'tide_range_avg_cm', 'tide_range_peak_cm',
    'precip_total_mm', 'precip_max_mm', 'temp_avg_c', 'temp_max_c', 'rh_avg_pct', 'rh_max_pct',
    'wind_speed_avg_ms', 'wind_speed_max_ms', 'wind_dir_deg',
    'onshore_wind_avg_ms', 'onshore_wind_max_ms', 'et0_total_mm', 'et0_max_mm', 'msl_avg_hpa',
    'meteo_source_flag',
)


def continuous_dataset_csv_bytes(dataset: dict) -> bytes:
    """Serialize continuous wide station dataset as UTF-8 with BOM (utf-8-sig) for Excel compatibility."""
    out = io.StringIO()
    writer = csv.writer(out, lineterminator='\n')
    writer.writerow(CONTINUOUS_CSV_COLUMNS)
    sid = dataset['station_id']
    sname = dataset['name']
    km = '' if dataset.get('chainage_km') is None else dataset['chainage_km']
    res = dataset['resolution']
    for row in dataset['rows']:
        writer.writerow([
            row['bucket_date'], sid, sname, km, res,
            *('' if row.get(col) is None else row[col] for col in CONTINUOUS_CSV_COLUMNS[5:]),
        ])
    return out.getvalue().encode('utf-8-sig')
