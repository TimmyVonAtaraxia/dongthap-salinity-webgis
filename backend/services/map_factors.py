"""What a model configuration actually reads for one station and one target day. Read-only display, no inference."""
import gzip
import hashlib
import json
import math
import os
from datetime import date, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

from backend.repositories import meteo_etl
from backend.services import openmeteo_live, research_forecast
from backend.services import station_research as research
from backend.services.workspace import WorkspaceError

# mouth assignment of the registered coverage protocol
MOUTH_LABEL = {'CUA_TIEU_SONG_TIEN': 'cửa Tiểu', 'HAM_LUONG': 'cửa Hàm Luông', 'CUA_DAI': 'cửa Đại'}
PROXY = 'CUA_TIEU_SONG_TIEN'
# key, group, label, unit, kind, which date it describes, publishable
FACTORS = [
    ('tide_max', 'SEA', 'Triều thiên văn cao nhất', 'cm', 'dẫn xuất', 'target', True),
    ('tide_range', 'SEA', 'Biên độ triều thiên văn', 'cm', 'dẫn xuất', 'target', True),
    ('onshore1', 'SEA', 'Gió hướng vào bờ (ngày trước)', 'm/s', 'dẫn xuất', 'issue', True),
    ('along1', 'SEA', 'Gió dọc bờ (ngày trước)', 'm/s', 'dẫn xuất', 'issue', True),
    ('onshore3', 'SEA', 'Gió hướng vào bờ trung bình 3 ngày', 'm/s', 'dẫn xuất', 'issue', True),
    ('along3', 'SEA', 'Gió dọc bờ trung bình 3 ngày', 'm/s', 'dẫn xuất', 'issue', True),
    ('msl1', 'SEA', 'Khí áp mực biển (ngày trước)', 'hPa', 'dẫn xuất', 'issue', True),
    ('msl3', 'SEA', 'Khí áp trung bình 3 ngày', 'hPa', 'dẫn xuất', 'issue', True),
    ('q1', 'UPSTREAM', 'Lưu lượng Kratie (ngày trước)', 'm³/s', 'gốc', 'issue', False),
    ('q7', 'UPSTREAM', 'Lưu lượng Kratie trung bình 7 ngày', 'm³/s', 'dẫn xuất', 'issue', False),
    ('q30', 'UPSTREAM', 'Lưu lượng Kratie trung bình 30 ngày', 'm³/s', 'dẫn xuất', 'issue', False),
    ('wl1', 'UPSTREAM', 'Mực nước Tân Châu (ngày trước)', 'm', 'gốc', 'issue', False),
    ('wl7', 'UPSTREAM', 'Mực nước Tân Châu trung bình 7 ngày', 'm', 'dẫn xuất', 'issue', False),
    ('rain1', 'LOCAL', 'Mưa Mỹ Tho (ngày trước, mô hình lưới)', 'mm', 'gốc', 'issue', True),
    ('rain7', 'LOCAL', 'Tổng mưa 7 ngày', 'mm', 'dẫn xuất', 'issue', True),
]
DAILY_KEY = {'onshore1': 'onshore1', 'along1': 'along1', 'msl1': 'msl1', 'onshore3': 'onshore3', 'along3': 'along3', 'msl3': 'msl3'}


@lru_cache(maxsize=2)
def _read(folder, mtime):
    folder = Path(folder)
    try:
        manifest = json.loads((folder / 'drivers_manifest.json').read_text(encoding='utf-8'))
        payload = (folder / 'drivers.json.gz').read_bytes()
        if hashlib.sha256(payload).hexdigest() != manifest['files']['drivers.json.gz']:
            raise ValueError('checksum mismatch')
        return json.loads(gzip.decompress(payload)), manifest['configs']
    except (OSError, ValueError, KeyError) as exc:
        raise WorkspaceError(503, dict(code='DRIVERS_UNAVAILABLE', fallback='NONE')) from exc


def _drivers():
    folder = research_forecast.HINDCAST_DIR
    try:
        mtime = (folder / 'drivers_manifest.json').stat().st_mtime_ns
    except OSError as exc:
        raise WorkspaceError(503, dict(code='DRIVERS_UNAVAILABLE', fallback='NONE')) from exc
    return _read(str(folder), mtime)


def factors(station_id, day, config, h, observation_type, internal):
    try:
        target = date.fromisoformat(day)
    except ValueError as exc:
        raise WorkspaceError(422, 'date must be YYYY-MM-DD.') from exc
    if config not in research.CONFIGS or h not in (1, 3, 7) or observation_type not in research.MODEL_TARGET:
        raise WorkspaceError(422, 'config, h or observation_type is not supported.')
    data = research.base_snapshot()
    station = data['stations'].get(station_id)
    if station is None:
        raise WorkspaceError(404, 'Không có trạm này trong danh mục nghiên cứu.')
    table, configs = _drivers()
    used = set(configs[config])
    issue = target - timedelta(days=h)
    system = station['river_system'] or ''
    mouth = system if system in MOUTH_LABEL else PROXY
    proxy = system not in MOUTH_LABEL
    row = table.get(issue.isoformat(), {})
    # tide is read at the target day (the day before for the morning maximum), everything else at the issue day
    tide_day = target - timedelta(days=1) if observation_type == 'max_to_morning' else target
    tide_row = table.get(tide_day.isoformat(), {})

    items = []
    for key, group, label, unit, kind, which, public in FACTORS:
        mouth_specific = key.startswith(('tide', 'onshore', 'along', 'msl'))
        source_row = tide_row if key.startswith('tide') else row
        value = source_row.get(f'{mouth}:{key}' if mouth_specific else key)
        shown = value if internal or public else None
        items.append(dict(key=key, group=group, label=label, unit=unit, kind=kind, used=key in used, value=shown,
                          date=(tide_day if key.startswith('tide') else issue).isoformat(),
                          status='MISSING' if value is None else 'WITHHELD' if shown is None else 'AVAILABLE'))

    observed = research._daily_values(data, observation_type)

    def reading(unit_id, when):
        found = observed.get(when.isoformat(), {}).get(unit_id)
        if not found:
            return None, 'MISSING'
        ec, public = found
        return (round(ec * research.TO_G_L, 3), 'AVAILABLE') if internal or public else (None, 'WITHHELD')

    history = []
    for back, label in ((0, 'Độ mặn ngày phát hành (y0)'), (1, 'Một ngày trước'), (2, 'Hai ngày trước')):
        value, status = reading(station_id, issue - timedelta(days=back))
        history.append(dict(key=f'y{back}', group='STATION', label=label, unit='g/L', kind='gốc', used=f'y{back}' in used,
                            value=value, date=(issue - timedelta(days=back)).isoformat(), status=status))
    last = max((d for d, v in observed.items() if station_id in v and d <= issue.isoformat()), default=None)
    history.append(dict(key='age', group='STATION', label='Tuổi số đo gần nhất tại trạm', unit='ngày', kind='dẫn xuất',
                        used=False, value=(issue - date.fromisoformat(last)).days if last else None,
                        date=issue.isoformat(), status='AVAILABLE' if last else 'MISSING'))
    history.append(dict(key='chainage', group='STATION', label='Khoảng cách dọc sông từ cửa', unit='km', kind='tĩnh',
                        used='chainage' in used, value=station['chainage_km'], date=None,
                        status='AVAILABLE' if station['chainage_km'] is not None else 'MISSING'))
    if system and station['chainage_km'] is not None:
        others = [(s['chainage_km'], u, s) for u, s in data['stations'].items()
                  if u != station_id and s['river_system'] == system and s['chainage_km'] is not None
                  and u in observed.get(issue.isoformat(), {})]
        for key, label, pick in (('sea_value', 'Trạm lân cận phía biển', max([o for o in others if o[0] < station['chainage_km']], default=None, key=lambda o: o[0])),
                                 ('land_value', 'Trạm lân cận phía thượng lưu', min([o for o in others if o[0] > station['chainage_km']], default=None, key=lambda o: o[0]))):
            if pick:
                value, status = reading(pick[1], issue)
                history.append(dict(key=key, group='STATION', label=f'{label}: {pick[2]["name"]} (quan trắc cùng ngày)',
                                    unit='g/L', kind='gốc', used=key in used, value=value, date=issue.isoformat(), status=status))
    return dict(station_id=station_id, name=station['name'], target_date=day, issue_date=issue.isoformat(), horizon=h,
                config=config, mouth=MOUTH_LABEL[mouth], mouth_is_regional_proxy=proxy, factors=history + items,
                notes=['Chỉ các dòng "đang dùng" là biến đầu vào của cấu hình đang chọn.',
                       'Nhiệt độ không phải biến đầu vào của bất kỳ cấu hình M1–M5 nào.',
                       'Giá trị khí tượng, lưu lượng là tại một điểm hoặc ô lưới đại diện, không phải trường không gian.',
                       'Tương quan trong mô hình không chứng minh quan hệ nhân quả.'])


# ------------------------------------------------------------------ one quantity around one day (map feature panel)
POINTS = {'CUA_TIEU_SONG_TIEN': 'Ô triều/khí tượng ngoài cửa Tiểu (10,25 B · 106,75 Đ)',
          'HAM_LUONG': 'Ô ngoài cửa Hàm Luông (10,0 B · 106,75 Đ)'}
FEATURES = {
    'tide': ('Thủy triều thiên văn (FES2022b, không gồm nước dâng)', 'cm', True,
             [('tide_max', 'Cao nhất ngày'), ('tide_range', 'Biên độ ngày')], True),
    'wind': ('Gió ven biển ERA5 (tái phân tích, trung bình ngày)', 'm/s', True,
             [('onshore1', 'Thành phần vào bờ'), ('along1', 'Thành phần dọc bờ')], True),
    'pressure': ('Khí áp mực biển ERA5', 'hPa', True, [('msl1', 'Trung bình ngày'), ('msl3', 'Trung bình 3 ngày')], True),
    'discharge': ('Lưu lượng Kratie (MRC)', 'm³/s', False, [('q1', 'Ngày'), ('q7', 'TB 7 ngày'), ('q30', 'TB 30 ngày')], False),
    'water_level': ('Mực nước Tân Châu (MRC, hệ cao độ của trạm)', 'm', False, [('wl1', 'Ngày'), ('wl7', 'TB 7 ngày')], False),
    'rain': ('Mưa Mỹ Tho (Open-Meteo, mô hình lưới)', 'mm', True, [('rain1', 'Ngày'), ('rain7', 'Tổng 7 ngày')], False),
}
# drivers rows are issue-date inputs: the "previous day" value stored on day d describes day d-1
LAGGED = ('onshore1', 'along1', 'msl1', 'onshore3', 'along3', 'msl3', 'q1', 'q7', 'q30', 'wl1', 'wl7', 'rain1', 'rain7')
_ONSHORE_RAD = math.radians(117.0)
_ALONG_RAD = math.radians(27.0)
_METEO_TITLES = {
    'wind': 'Gió ven biển Cửa Tiểu (Open-Meteo · meteo_etl, không phải ERA5)',
    'pressure': 'Khí áp mực biển Cửa Tiểu (Open-Meteo · meteo_etl, không phải ERA5)',
    'rain': 'Mưa Mỹ Tho (Open-Meteo · meteo_etl)',
}


def _finite(val):
    if val is None:
        return None
    try:
        out = float(val)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def _meteo_window(station_codes, start_day, end_day):
    if os.getenv('WEBGIS_RESEARCH_MODE', 'snapshot').lower() != 'postgres':
        return {}
    try:
        return meteo_etl.daily_window_for_map(list(station_codes), start_day, end_day)
    except meteo_etl.MeteoEtlUnavailableError:
        return {}


def _meteo_wind_components(row):
    if not row:
        return None, None
    u = _finite(row.get('wind_u_mean_ms'))
    v = _finite(row.get('wind_v_mean_ms'))
    if u is None or v is None:
        return None, None
    onshore = round(-(u * math.sin(_ONSHORE_RAD) + v * math.cos(_ONSHORE_RAD)), 4)
    along = round(u * math.sin(_ALONG_RAD) + v * math.cos(_ALONG_RAD), 4)
    return onshore, along


def _meteo_rolling_mean(station_rows, when, field, days):
    vals = []
    for offset in range(days - 1, -1, -1):
        row = station_rows.get((when - timedelta(days=offset)).isoformat())
        val = _finite(row.get(field)) if row else None
        if val is None:
            return None
        vals.append(val)
    return round(sum(vals) / days, 4)


def _meteo_rolling_sum(station_rows, when, field, days):
    vals = []
    for offset in range(days - 1, -1, -1):
        row = station_rows.get((when - timedelta(days=offset)).isoformat())
        val = _finite(row.get(field)) if row else None
        if val is None:
            return None
        vals.append(val)
    return round(sum(vals), 4)


def _meteo_source_info(row):
    source_code = row.get('source_code') or 'OPENMETEO_FORECAST_SNAPSHOT'
    issue_date = row.get('issue_date')
    if source_code == 'OPENMETEO_ERA5':
        label = 'Open-Meteo Archive (ERA5 · meteo_etl)'
    elif source_code == 'OPENMETEO_FORECAST_PAST':
        label = 'Open-Meteo Forecast (past_days · meteo_etl)'
    else:
        label = f'Open-Meteo Forecast (ảnh chụp ngày {issue_date} · meteo_etl)' if issue_date else 'Open-Meteo Forecast (ảnh chụp · meteo_etl)'
    return source_code, issue_date, label


def _meteo_note(base_note, day, source_info):
    source_code, _, label = source_info
    if source_code == 'OPENMETEO_ERA5':
        return f'{base_note} Nguồn ngày {day}: {label}.'
    if source_code == 'OPENMETEO_FORECAST_PAST':
        return f'{base_note} Nguồn ngày {day}: {label} (phân tích ngắn hạn Open-Meteo, không phải tái phân tích ERA5).'
    return f'{base_note} Nguồn ngày {day}: {label} (dự báo thời tiết Open-Meteo, không phải tái phân tích ERA5 và không tự đưa vào mô hình độ mặn đã khóa).'


def feature_day(feature, day, internal):
    if feature == 'temperature':
        return _temperature(day, internal)
    if feature not in FEATURES:
        raise WorkspaceError(422, 'feature is not supported.')
    try:
        centre = date.fromisoformat(day)
    except ValueError as exc:
        raise WorkspaceError(422, 'date must be YYYY-MM-DD.') from exc
    title, unit, public, variables, by_mouth = FEATURES[feature]
    table, _ = _drivers()
    allowed = internal or public
    live = {}
    if allowed and feature in ('wind', 'pressure', 'rain'):
        if feature == 'wind':
            live = _meteo_window(('CUA_TIEU_OFFSHORE',), centre - timedelta(days=15), centre + timedelta(days=15))
        elif feature == 'pressure':
            live = _meteo_window(('CUA_TIEU_OFFSHORE',), centre - timedelta(days=17), centre + timedelta(days=15))
        else:
            live = _meteo_window(('MY_THO',), centre - timedelta(days=21), centre + timedelta(days=15))

    centre_rows = []
    items = []
    for mouth in (POINTS if by_mouth else (None,)):
        for key, label in variables:
            column = f'{mouth}:{key}' if mouth else key

            def meteo_on(when):
                iso_when = when.isoformat()
                if feature == 'wind' and mouth == 'CUA_TIEU_SONG_TIEN':
                    row = live.get('CUA_TIEU_OFFSHORE', {}).get(iso_when)
                    onshore, along = _meteo_wind_components(row)
                    val = onshore if key == 'onshore1' else along if key == 'along1' else None
                    return val, (row if val is not None else None)
                if feature == 'pressure' and mouth == 'CUA_TIEU_SONG_TIEN':
                    st_rows = live.get('CUA_TIEU_OFFSHORE', {})
                    row = st_rows.get(iso_when)
                    if key == 'msl1':
                        val = _finite(row.get('msl_pressure_mean_hpa')) if row else None
                        return (round(val, 4) if val is not None else None), (row if val is not None else None)
                    if key == 'msl3':
                        val = _meteo_rolling_mean(st_rows, when, 'msl_pressure_mean_hpa', 3)
                        return val, (row if val is not None else None)
                if feature == 'rain':
                    st_rows = live.get('MY_THO', {})
                    row = st_rows.get(iso_when)
                    if key == 'rain1':
                        val = _finite(row.get('precip_sum_mm')) if row else None
                        return (round(val, 4) if val is not None else None), (row if val is not None else None)
                    if key == 'rain7':
                        val = _meteo_rolling_sum(st_rows, when, 'precip_sum_mm', 7)
                        return val, (row if val is not None else None)
                return None, None

            def value_on(when, record_centre=False):
                stored = when + timedelta(days=1) if key in LAGGED else when
                snap_val = table.get(stored.isoformat(), {}).get(column)
                if snap_val is not None:
                    return snap_val
                live_val, live_row = meteo_on(when)
                if record_centre and live_val is not None and live_row is not None:
                    centre_rows.append(live_row)
                return live_val

            window = [[(centre + timedelta(days=i)).isoformat(), value_on(centre + timedelta(days=i))] for i in range(-15, 16)]
            centre_val = value_on(centre, record_centre=True) if allowed else None
            items.append(dict(key=key, label=label, point=POINTS.get(mouth), value=centre_val,
                              series=window if allowed else []))
    if feature == 'wind' and allowed:
        # onshore (towards 297 deg) and alongshore (towards 27 deg) are orthogonal, so speed and direction follow
        for mouth in POINTS:
            row = {i['key']: i['value'] for i in items if i['point'] == POINTS[mouth]}
            on, along = row.get('onshore1'), row.get('along1')
            if on is None or along is None:
                continue
            toward = (297 + math.degrees(math.atan2(along, on))) % 360
            items.append(dict(key='speed', label='Tốc độ gió trung bình véc-tơ', point=POINTS[mouth],
                              value=round(math.hypot(on, along), 2), series=[]))
            items.append(dict(key='from', label='Hướng gió thổi từ (độ)', point=POINTS[mouth],
                              value=round((toward + 180) % 360), series=[], unit='°'))
    status = 'WITHHELD' if not allowed else 'AVAILABLE' if any(i['value'] is not None for i in items) else 'NO_DATA'
    note = 'Giá trị tại điểm hoặc ô lưới đại diện, không phải trường không gian.'
    payload = dict(feature=feature, title=title, unit=unit, date=day, status=status, items=items, note=note)
    if centre_rows:
        source_info = _meteo_source_info(centre_rows[0])
        source_code, issue_date, src_label = source_info
        if source_code != 'OPENMETEO_ERA5' and feature in _METEO_TITLES:
            payload['title'] = _METEO_TITLES[feature]
        payload['note'] = _meteo_note(note, day, source_info)
        payload['meteo_source'] = {
            'schema': 'meteo_etl',
            'source_code': source_code,
            'issue_date': issue_date,
            'label': src_label,
        }
    return payload


def _temperature(day, internal):
    try:
        centre = date.fromisoformat(day)
    except ValueError as exc:
        raise WorkspaceError(422, 'date must be YYYY-MM-DD.') from exc
    first, last = (centre - timedelta(days=15)).isoformat(), (centre + timedelta(days=15)).isoformat()
    live = _meteo_window(('MY_THO', 'TAN_CHAU'), centre - timedelta(days=15), centre + timedelta(days=15))
    centre_rows = []
    items = []
    for series_id, point, meteo_code in (('temp_mytho', 'Mỹ Tho', 'MY_THO'), ('temp_tanchau', 'Tân Châu', 'TAN_CHAU')):
        data = research.series_data(series_id, internal, first, last)
        points = {stamp[:10]: value for stamp, value in data['points']}
        st_rows = live.get(meteo_code, {})
        for i in range(-15, 16):
            iso_d = (centre + timedelta(days=i)).isoformat()
            if points.get(iso_d) is None:
                row = st_rows.get(iso_d)
                temp_val = _finite(row.get('temp_mean_c')) if row else None
                if temp_val is not None:
                    points[iso_d] = round(temp_val, 2)
                    if iso_d == day:
                        centre_rows.append(row)
        items.append(dict(key=series_id, label='Trung bình ngày', point=f'{point} (Open-Meteo)', value=points.get(day),
                          series=[[(centre + timedelta(days=i)).isoformat(), points.get((centre + timedelta(days=i)).isoformat())]
                                  for i in range(-15, 16)]))
    note = 'Không phải biến đầu vào của bất kỳ cấu hình M1–M5 nào.'
    payload = dict(feature='temperature', title='Nhiệt độ không khí (Open-Meteo, mô hình lưới)', unit='°C', date=day,
                   status='AVAILABLE' if any(i['value'] is not None for i in items) else 'NO_DATA', items=items, note=note)
    if centre_rows:
        source_info = _meteo_source_info(centre_rows[0])
        source_code, issue_date, src_label = source_info
        payload['note'] = _meteo_note(note, day, source_info)
        payload['meteo_source'] = {
            'schema': 'meteo_etl',
            'source_code': source_code,
            'issue_date': issue_date,
            'label': src_label,
        }
    return payload


def _temp_series_on(series_id, day):
    try:
        data = research.series_data(series_id, False, day, day)
    except WorkspaceError:
        return None
    for stamp, value in data.get('points', []):
        if stamp[:10] == day:
            return _finite(value)
    return None


def meteo_day_overlay(day: str) -> dict:
    """Return one merged meteorology snapshot per point/station for map overlay."""
    try:
        target = date.fromisoformat(day)
    except ValueError as exc:
        raise WorkspaceError(422, 'date must be YYYY-MM-DD.') from exc

    raw_rows = []
    if os.getenv('WEBGIS_RESEARCH_MODE', 'snapshot').lower() == 'postgres':
        try:
            raw_rows = meteo_etl.map_day_stations(target)
        except meteo_etl.MeteoEtlUnavailableError:
            raw_rows = []

    stations = []
    for row in raw_rows:
        if not row or not row.get('source_code'):
            continue
        onshore, alongshore = _meteo_wind_components(row)
        if onshore is None:
            onshore = _finite(row.get('onshore_wind_mean_ms'))
        _, _, src_label = _meteo_source_info(row)
        stations.append({
            'station_code': row['station_code'],
            'station_name': row['station_name'],
            'lat': row['lat'],
            'lon': row['lon'],
            'axis_role': row['axis_role'],
            'coordinate_quality': row['coordinate_quality'],
            'source_code': row['source_code'],
            'issue_date': row.get('issue_date'),
            'source_label': src_label,
            'temp_mean_c': _finite(row.get('temp_mean_c')),
            'temp_max_c': _finite(row.get('temp_max_c')),
            'precip_sum_mm': _finite(row.get('precip_sum_mm')),
            'msl_pressure_mean_hpa': _finite(row.get('msl_pressure_mean_hpa')),
            'wind_speed_mean_ms': _finite(row.get('wind_speed_mean_ms')),
            'wind_speed_max_ms': _finite(row.get('wind_speed_max_ms')),
            'wind_dir_dominant_deg': _finite(row.get('wind_dir_dominant_deg')),
            'wind_u_ms': _finite(row.get('wind_u_mean_ms')),
            'wind_v_ms': _finite(row.get('wind_v_mean_ms')),
            'onshore_ms': onshore,
            'alongshore_ms': alongshore,
        })

    if not stations:
        today_vn = datetime.now(ZoneInfo('Asia/Ho_Chi_Minh')).date()
        if today_vn - timedelta(days=3) <= target <= today_vn + timedelta(days=10):
            live_by_day = openmeteo_live.fetch_map_forecast_daily()
            if live_by_day and day in live_by_day:
                stations = list(live_by_day[day])

    if not stations:
        table, _ = _drivers()
        lagged = table.get((target + timedelta(days=1)).isoformat(), {})
        on = _finite(lagged.get('CUA_TIEU_SONG_TIEN:onshore1'))
        al = _finite(lagged.get('CUA_TIEU_SONG_TIEN:along1'))
        msl = _finite(lagged.get('CUA_TIEU_SONG_TIEN:msl1'))
        rain = _finite(lagged.get('rain1'))
        t_mt = _temp_series_on('temp_mytho', day)
        t_tc = _temp_series_on('temp_tanchau', day)
        fallback_label = 'ERA5 / Open-Meteo (lịch sử)'
        if any(v is not None for v in (on, al, msl)):
            spd = round(math.hypot(on, al), 2) if on is not None and al is not None else None
            toward = (297 + math.degrees(math.atan2(al, on))) % 360 if on is not None and al is not None else None
            deg = round((toward + 180) % 360) if toward is not None else None
            u_val = round(-on * math.sin(_ONSHORE_RAD) + al * math.sin(_ALONG_RAD), 4) if on is not None and al is not None else None
            v_val = round(-on * math.cos(_ONSHORE_RAD) + al * math.cos(_ALONG_RAD), 4) if on is not None and al is not None else None
            stations.append({
                'station_code': 'CUA_TIEU_OFFSHORE',
                'station_name': 'Biên biển Cửa Tiểu',
                'lat': 10.25,
                'lon': 106.75,
                'axis_role': 'OFFSHORE',
                'coordinate_quality': 'REFERENCE_GRID',
                'source_code': 'ERA5_SNAPSHOT',
                'issue_date': None,
                'source_label': fallback_label,
                'temp_mean_c': None,
                'temp_max_c': None,
                'precip_sum_mm': None,
                'msl_pressure_mean_hpa': msl,
                'wind_speed_mean_ms': spd,
                'wind_speed_max_ms': None,
                'wind_dir_dominant_deg': deg,
                'wind_u_ms': u_val,
                'wind_v_ms': v_val,
                'onshore_ms': on,
                'alongshore_ms': al,
            })
        if rain is not None or t_mt is not None:
            stations.append({
                'station_code': 'MY_THO',
                'station_name': 'Mỹ Tho (MRC)',
                'lat': 10.35912163,
                'lon': 106.3529997,
                'axis_role': 'MIDSTREAM',
                'coordinate_quality': 'VERIFIED',
                'source_code': 'OPENMETEO_ARCHIVE',
                'issue_date': None,
                'source_label': fallback_label,
                'temp_mean_c': t_mt,
                'temp_max_c': None,
                'precip_sum_mm': rain,
                'msl_pressure_mean_hpa': None,
                'wind_speed_mean_ms': None,
                'wind_speed_max_ms': None,
                'wind_dir_dominant_deg': None,
                'onshore_ms': None,
                'alongshore_ms': None,
            })
        if t_tc is not None:
            stations.append({
                'station_code': 'TAN_CHAU',
                'station_name': 'Tân Châu (MRC)',
                'lat': 10.80062008,
                'lon': 105.2480164,
                'axis_role': 'UPSTREAM',
                'coordinate_quality': 'VERIFIED',
                'source_code': 'OPENMETEO_ARCHIVE',
                'issue_date': None,
                'source_label': fallback_label,
                'temp_mean_c': t_tc,
                'temp_max_c': None,
                'precip_sum_mm': None,
                'msl_pressure_mean_hpa': None,
                'wind_speed_mean_ms': None,
                'wind_speed_max_ms': None,
                'wind_dir_dominant_deg': None,
                'onshore_ms': None,
                'alongshore_ms': None,
            })

    if not stations:
        archive = openmeteo_live.load_archive_daily()
        for code, name, lat, lon, quality, role in openmeteo_live.MAP_METEO_STATIONS:
            row = archive.get(code, {}).get(day)
            if not row:
                continue
            w_mean = _finite(row.get('wind_speed_mean_ms'))
            w_dir = _finite(row.get('wind_dir_dominant_deg'))
            u_val, v_val, onshore, alongshore = openmeteo_live.wind_uv_and_components(w_mean, w_dir)
            stations.append({
                'station_code': code,
                'station_name': name,
                'lat': lat,
                'lon': lon,
                'axis_role': role,
                'coordinate_quality': quality,
                'source_code': row.get('source_code') or 'OPENMETEO_ARCHIVE_CSV',
                'issue_date': None,
                'source_label': 'Open-Meteo Archive (lịch sử)',
                'temp_mean_c': _finite(row.get('temp_mean_c')),
                'temp_max_c': _finite(row.get('temp_max_c')),
                'precip_sum_mm': _finite(row.get('precip_sum_mm')),
                'msl_pressure_mean_hpa': _finite(row.get('msl_pressure_mean_hpa')),
                'wind_speed_mean_ms': w_mean,
                'wind_speed_max_ms': _finite(row.get('wind_speed_max_ms')),
                'wind_dir_dominant_deg': w_dir,
                'wind_u_ms': u_val,
                'wind_v_ms': v_val,
                'onshore_ms': onshore,
                'alongshore_ms': alongshore,
            })

    by_code = {s['station_code']: s for s in stations}
    ct = by_code.get('CUA_TIEU_OFFSHORE')
    mt = by_code.get('MY_THO')
    lead = ct or mt or (stations[0] if stations else None)
    summary = {
        'wind_onshore_ms': ct.get('onshore_ms') if ct else None,
        'wind_alongshore_ms': ct.get('alongshore_ms') if ct else None,
        'wind_speed_ms': ct.get('wind_speed_mean_ms') if ct else (lead.get('wind_speed_mean_ms') if lead else None),
        'wind_speed_max_ms': ct.get('wind_speed_max_ms') if ct else None,
        'wind_dir_from_deg': ct.get('wind_dir_dominant_deg') if ct else (lead.get('wind_dir_dominant_deg') if lead else None),
        'wind_u_ms': ct.get('wind_u_ms') if ct else (lead.get('wind_u_ms') if lead else None),
        'wind_v_ms': ct.get('wind_v_ms') if ct else (lead.get('wind_v_ms') if lead else None),
        'msl_hpa': ct.get('msl_pressure_mean_hpa') if ct else None,
        'rain_mm': mt.get('precip_sum_mm') if mt else None,
        'temp_c': mt.get('temp_mean_c') if mt else None,
        'source_code': lead.get('source_code') if lead else None,
        'issue_date': lead.get('issue_date') if lead else None,
        'source_label': lead.get('source_label') if lead else None,
    }
    return {
        'date': day,
        'status': 'AVAILABLE' if stations else 'NO_DATA',
        'summary': summary,
        'stations': stations,
        'note': 'Giá trị khí tượng tại điểm/ô lưới đại diện (tách khỏi độ mặn dọc sông).',
    }
