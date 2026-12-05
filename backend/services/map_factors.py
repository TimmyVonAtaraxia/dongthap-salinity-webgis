"""What a model configuration actually reads for one station and one target day. Read-only display, no inference."""
import gzip
import hashlib
import json
import math
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path

from backend.services import research_forecast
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
    data = research.snapshot()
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
    items = []
    for mouth in (POINTS if by_mouth else (None,)):
        for key, label in variables:
            column = f'{mouth}:{key}' if mouth else key

            def value_on(when):
                stored = when + timedelta(days=1) if key in LAGGED else when
                return table.get(stored.isoformat(), {}).get(column)

            window = [[(centre + timedelta(days=i)).isoformat(), value_on(centre + timedelta(days=i))] for i in range(-15, 16)]
            items.append(dict(key=key, label=label, point=POINTS.get(mouth), value=value_on(centre) if allowed else None,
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
    return dict(feature=feature, title=title, unit=unit, date=day, status=status, items=items,
                note='Giá trị tại điểm hoặc ô lưới đại diện, không phải trường không gian.')


def _temperature(day, internal):
    try:
        centre = date.fromisoformat(day)
    except ValueError as exc:
        raise WorkspaceError(422, 'date must be YYYY-MM-DD.') from exc
    first, last = (centre - timedelta(days=15)).isoformat(), (centre + timedelta(days=15)).isoformat()
    items = []
    for series_id, point in (('temp_mytho', 'Mỹ Tho'), ('temp_tanchau', 'Tân Châu')):
        data = research.series_data(series_id, internal, first, last)
        points = {stamp[:10]: value for stamp, value in data['points']}
        items.append(dict(key=series_id, label='Trung bình ngày', point=f'{point} (Open-Meteo)', value=points.get(day),
                          series=[[(centre + timedelta(days=i)).isoformat(), points.get((centre + timedelta(days=i)).isoformat())]
                                  for i in range(-15, 16)]))
    return dict(feature='temperature', title='Nhiệt độ không khí (Open-Meteo, mô hình lưới)', unit='°C', date=day,
                status='AVAILABLE' if any(i['value'] is not None for i in items) else 'NO_DATA', items=items,
                note='Không phải biến đầu vào của bất kỳ cấu hình M1–M5 nào.')
