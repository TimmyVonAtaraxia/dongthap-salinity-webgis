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
from backend.repositories import meteo_etl
from backend.services import map_factors
from backend.services import station_research as research
from backend.services.workspace import WorkspaceError

PRIMARY_CONFIG, COMPARE_CONFIG = 'M3', 'M1'     # one constant to change if the supervisor prefers M1
HOURLY_MAX_DAYS, SPAN_MAX_DAYS = 14, 3700
VN = timezone(timedelta(hours=7))
GROUPS = (('SALINITY', 'Độ mặn · EC'), ('HYDRO_TIDE', 'Thủy văn · triều'), ('METEO', 'Khí tượng'))
STATISTICS = ('at_07h', 'daily_max')
RESOLUTIONS = ('auto', 'hour', 'day', 'week', 'month')
FES_POINT = {'CUA_TIEU_SONG_TIEN': 'FES_CUA_TIEU', 'HAM_LUONG': 'FES_HAM_LUONG', 'CUA_DAI': 'FES_CUA_DAI'}
SALINITY_ROWS = {'at_07h': ('fixed_time_07h',), 'daily_max': ('tidal_peak_am', 'tidal_peak_pm')}
RESTRICTED_REASON = 'Nguồn chưa có quyền công bố; chỉ nhân viên đăng nhập xem được.'
METEO_CODES = ('TAN_CHAU', 'MY_THUAN', 'MY_THO', 'HOA_BINH', 'VAM_GIONG', 'LONG_HAI', 'RACH_MUONG', 'VAM_KENH')
METEO_FALLBACK = 'MY_THO'
HYDRO_POINTS = (('KRATIE', 'Kratie (MRC)'), ('TAN_CHAU', 'Tân Châu (MRC)'), ('MY_THUAN', 'Mỹ Thuận (MRC)'))
HOURLY_SERIES = ('q_tanchau', 'q_mythuan', 'sea_level_vungtau')


def _spec(id, group, label, unit, kind, public, source, licence, loader, key=None, lagged=False, mouth=False, native='day', model_key=None):
    return dict(id=id, group=group, label=label, unit=unit, kind=kind, public=public, source=source, licence=licence, loader=loader,
                key=key, lagged=lagged, mouth=mouth, native=native, model_key=model_key)


SPECS = [
    _spec('salinity', 'SALINITY', 'Độ mặn', 'g/L', 'MEASURED', True, 'theo từng nguồn quan trắc', 'theo từng nguồn', 'salinity', model_key='y0'),
    _spec('ec', 'SALINITY', 'EC quy đổi từ độ mặn (0,0064 g/L trên 1 mS/m)', 'mS/m', 'DERIVED', True, 'theo từng nguồn quan trắc', 'theo từng nguồn', 'salinity'),
    _spec('tide_max', 'HYDRO_TIDE', 'Triều thiên văn cao nhất ngày', 'cm', 'MODEL', True, 'FES2022b · ô ngoài {mouth}', 'FES (chỉ giá trị dẫn xuất theo ngày)', 'driver',
          key='tide_max', mouth=True, model_key='tide_max'),
    _spec('tide_range', 'HYDRO_TIDE', 'Biên độ triều thiên văn ngày', 'cm', 'MODEL', True, 'FES2022b · ô ngoài {mouth}', 'FES (chỉ giá trị dẫn xuất theo ngày)', 'driver',
          key='tide_range', mouth=True, model_key='tide_range'),
    _spec('tide_hourly', 'HYDRO_TIDE', 'Triều thiên văn theo giờ', 'cm', 'MODEL', False, 'FES2022b · ô ngoài {mouth}', 'giấy phép atlas FES', 'fes_hourly', native='hour'),
    _spec('q_kratie', 'HYDRO_TIDE', 'Lưu lượng Kratie', 'm³/s', 'MEASURED', False, 'MRC Kratie', 'điều khoản MRC chưa xác minh', 'driver', key='q1', lagged=True, model_key='q1'),
    _spec('wl_tanchau', 'HYDRO_TIDE', 'Mực nước Tân Châu', 'm', 'MEASURED', False, 'MRC Tân Châu', 'điều khoản MRC chưa xác minh', 'driver', key='wl1', lagged=True, model_key='wl1'),
    _spec('q_tanchau', 'HYDRO_TIDE', None, None, None, False, None, None, 'series', key='q_tanchau', native='hour'),
    _spec('q_mythuan', 'HYDRO_TIDE', None, None, None, False, None, None, 'series', key='q_mythuan', native='hour'),
    _spec('wl_mythuan', 'HYDRO_TIDE', None, None, None, False, None, None, 'series', key='wl_mythuan'),
    _spec('sea_level_vungtau', 'HYDRO_TIDE', None, None, None, False, None, None, 'series', key='sea_level_vungtau', native='hour'),
    _spec('onshore', 'METEO', 'Gió hướng vào bờ', 'm/s', 'REANALYSIS', True, 'ERA5 tái phân tích · ô ngoài {mouth}', 'CC BY 4.0', 'driver', key='onshore1', lagged=True, mouth=True, model_key='onshore1'),
    _spec('along', 'METEO', 'Gió dọc bờ', 'm/s', 'REANALYSIS', True, 'ERA5 tái phân tích · ô ngoài {mouth}', 'CC BY 4.0', 'driver', key='along1', lagged=True, mouth=True, model_key='along1'),
    _spec('msl', 'METEO', 'Khí áp mực biển', 'hPa', 'REANALYSIS', True, 'ERA5 tái phân tích · ô ngoài {mouth}', 'CC BY 4.0', 'driver', key='msl1', lagged=True, mouth=True, model_key='msl1'),
    _spec('rain', 'METEO', 'Mưa ngày (ô Mỹ Tho)', 'mm', 'REANALYSIS', True, 'Open-Meteo · ô lưới Mỹ Tho', 'CC BY 4.0', 'driver', key='rain1', lagged=True, model_key='rain1'),
    _spec('temp_mytho', 'METEO', None, None, None, True, None, None, 'series', key='temp_mytho'),
    _spec('rain_tanchau', 'METEO', None, None, None, True, None, None, 'series', key='rain_tanchau'),
    _spec('temp_tanchau', 'METEO', None, None, None, True, None, None, 'series', key='temp_tanchau'),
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


def _meteo_cell(station_id):
    return station_id if station_id in METEO_CODES else METEO_FALLBACK


def mapping(station):
    key, label, proxy = _mouth(station)
    cell = _meteo_cell(station['station_id'])
    cells, location = _meteo_cells(), station.get('location') or {}
    distance = None
    if cell in cells and location.get('lat') is not None:
        distance = round(research._haversine((location['lon'], location['lat']), (cells[cell][1], cells[cell][0])), 2)
    return dict(
        mouth=dict(key=key, label=label, proxy=proxy, fes_point=FES_POINT[key], kind='MODEL', distance_km=station.get('chainage_km'),
                   distance_basis='dọc sông tới cửa' if station.get('chainage_km') is not None else None,
                   note='Trạm chưa thuộc một cửa riêng nên dùng ô cửa Tiểu làm đại diện.' if proxy else None),
        hydro=[dict(key=k, label=v, kind='MEASURED') for k, v in HYDRO_POINTS],
        meteo=dict(cell=cell, kind='GRID', own_cell=cell == station['station_id'], distance_km=distance,
                   note=None if cell == station['station_id'] else 'Trạm không có ô lưới riêng nên dùng ô Mỹ Tho.'))


def _meta(spec, station, internal):
    mouth_key, mouth_label, _ = _mouth(station)
    item = dict(id=spec['id'], group=spec['group'], label=spec['label'], unit=spec['unit'], kind=spec['kind'], source=spec['source'],
                licence=spec['licence'], resolution=spec['native'], model_key=spec['model_key'], public=spec['public'])
    first = last = None
    if spec['loader'] == 'series':
        meta = _series_meta(spec['key'])
        if meta is None:
            return None
        item.update(label=meta['label'], unit=meta['unit'], kind=meta['kind'], source=meta['source'], licence=meta['licence'],
                    public=meta['rights_class'] == 'PUBLIC')
        first, last = meta['first'], meta['last']
    elif spec['loader'] == 'salinity':
        first, last = station.get('first'), station.get('last')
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
        item['source'] = item['source'].replace('{mouth}', mouth_label)
    item.update(first=first, last=last, accessible=internal or item['public'], availability='SNAPSHOT', statistics=_statistics(spec))
    return item


def _statistics(spec):
    if spec['loader'] == 'salinity':
        return list(STATISTICS)
    if spec['loader'] == 'series' and spec['native'] == 'hour':
        return ['daily_mean', 'daily_max']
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
                         role='INPUT' if (m1 or m3) else 'REFERENCE_ONLY'))
    return rows


def page(station_id, internal):
    station = _station(station_id)
    items = [m for m in (_meta(spec, station, internal) for spec in SPECS) if m]
    configs = map_factors._drivers()[1]
    location = station.get('location') or {}
    groups = [dict(key=key, label=label, variables=[i for i in items if i['group'] == key]) for key, label in GROUPS]
    return dict(
        station=dict(station_id=station_id, name=station['name'], branch=station.get('branch'), river_system=station.get('river_system'),
                     chainage_km=station.get('chainage_km'), lat=location.get('lat'), lon=location.get('lon'),
                     coordinate_quality=location.get('coordinate_quality'), coordinate_basis=location.get('basis'),
                     first=station.get('first'), last=station.get('last'), data_through=station.get('last'),
                     catalog_version=research.snapshot()['catalog']['version']),
        mapping=mapping(station), groups=groups, internal_access=internal,
        model_inputs=dict(primary=PRIMARY_CONFIG, compare=COMPARE_CONFIG, baseline='persistence', target='h07',
                          rows=model_inputs(items, configs),
                          note='Chỉ các dòng INPUT là biến đầu vào của cấu hình nêu; biến còn lại chỉ để đối chiếu. Tương quan không chứng minh nhân quả.'))


# ------------------------------------------------------------------ values
def _salinity_days(station_id, internal, statistic, field):
    held, chosen = set(), {}
    for row in research.snapshot()['by_unit'].get(station_id, []):
        if row['statistic'] not in SALINITY_ROWS[statistic]:
            continue
        value = research._number(row[field])
        if value is None:
            continue
        day = row['day']
        if not (internal or publication.observation_is_public(row)):
            held.add(day)
            continue
        current = chosen.get(day)
        better = current is None or (value > current[0] if statistic == 'daily_max' else row['source_dataset'] < current[1])
        if better:
            chosen[day] = (value, row['source_dataset'])
    return {d: v for d, v in chosen.items()}, {d for d in held if d not in chosen}


def _daily(spec, station, internal, statistic, days):
    """-> ({day: (value, source)}, withheld_days, statistic_label) for the requested days."""
    mouth_key = _mouth(station)[0]
    source = (spec['source'] or '').replace('{mouth}', _mouth(station)[1])
    first, last = days[0], days[-1]
    if spec['loader'] == 'salinity':
        field = 'value_native' if spec['id'] == 'salinity' else 'value_ec_mS_m_in_ec_unified'
        found, held = _salinity_days(station['station_id'], internal, statistic, field)
        return {d: v for d, v in found.items() if first <= d <= last}, {d for d in held if first <= d <= last}, statistic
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
            entry.update(statistic=label, resolution=level, points=aggregate(raw, level, held))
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
        return _item(spec['id'], meta['label'], meta['unit'], value, day + ('T07:00+07:00' if label == 'at_07h' else ''), source, meta['kind'], 'AVAILABLE',
                     'SNAPSHOT', statistic=label)
    return _item(spec['id'], meta['label'], meta['unit'], None, None, None, meta['kind'], 'WITHHELD' if held else 'NO_DATA', 'NONE')


def _live_meteo(station_id, today):
    if os.getenv('WEBGIS_RESEARCH_MODE', 'snapshot').lower() != 'postgres':
        return None
    code = _meteo_cell(station_id)
    try:
        rows = meteo_etl.daily_window_for_map([code], today - timedelta(days=10), today).get(code, {})
    except meteo_etl.MeteoEtlUnavailableError as exc:
        raise WorkspaceError(503, dict(code='METEO_ETL_UNAVAILABLE', fallback='NONE')) from exc
    return rows


def _meteo_latest(station, internal, today):
    live = _live_meteo(station['station_id'], today)
    fields = (('rain', 'Mưa ngày', 'mm', 'precip_sum_mm'), ('temp', 'Nhiệt độ trung bình ngày', '°C', 'temp_mean_c'),
              ('msl', 'Khí áp mực biển', 'hPa', 'msl_pressure_mean_hpa'), ('wind_speed', 'Tốc độ gió trung bình ngày', 'm/s', 'wind_speed_mean_ms'))
    if live is not None:
        items = []
        for key, label, unit, column in fields:
            day = max((d for d, r in live.items() if _finite(r.get(column)) is not None), default=None)
            if day is None:
                items.append(_item(key, label, unit, None, None, None, 'GRID', 'NO_DATA', 'NONE'))
                continue
            source = map_factors._meteo_source_info(live[day])[2]
            items.append(_item(key, label, unit, round(_finite(live[day][column]), 3), day, source, 'GRID', 'AVAILABLE', 'LIVE'))
        return items
    out = [_latest_daily(BY_ID[i], station, internal, 'at_07h', today, 400) for i in ('rain', 'temp_mytho', 'msl')]
    return [i for i in out if i]


def _tide_latest(station, internal, today):
    mouth_key, mouth_label, _ = _mouth(station)
    items = [_latest_daily(BY_ID[i], station, internal, 'at_07h', today, 3) for i in ('tide_max', 'tide_range')]
    hourly_spec = BY_ID['tide_hourly']
    if internal:
        points, source = _hourly(hourly_spec, station, [today.isoformat()])
        items.append(_item('tide_hourly', hourly_spec['label'], 'cm', points[-1][1] if points else None, points[-1][0] + '+07:00' if points else None, source,
                           'MODEL', 'AVAILABLE' if points else 'NO_DATA', 'SNAPSHOT' if points else 'NONE',
                           hourly=[[f'{t}+07:00', round(v, 2)] for t, v in points]))
    else:
        items.append(_item('tide_hourly', hourly_spec['label'], 'cm', None, None, None, 'MODEL', 'WITHHELD', 'NONE', reason=RESTRICTED_REASON))
    for spec_id in ('q_kratie', 'wl_tanchau'):
        items.append(_latest_daily(BY_ID[spec_id], station, internal, 'at_07h', today, 400))
    return [i for i in items if i]


def latest(station_id, internal):
    station = _station(station_id)
    today = _today()
    salinity = [_latest_daily(BY_ID[i], station, internal, stat, today, 400) for i, stat in (('salinity', 'at_07h'), ('salinity', 'daily_max'), ('ec', 'at_07h'))]
    for item, label in zip(salinity, ('Độ mặn lúc 07h', 'Độ mặn cực đại ngày', 'EC quy đổi lúc 07h')):
        item['label'] = label
    groups = [dict(key='SALINITY', label=GROUPS[0][1], items=salinity),
              dict(key='HYDRO_TIDE', label=GROUPS[1][1], items=_tide_latest(station, internal, today)),
              dict(key='METEO', label=GROUPS[2][1], items=_meteo_latest(station, internal, today))]
    return dict(station_id=station_id, name=station['name'], today=today.isoformat(), groups=groups, mapping=mapping(station),
                note='Mỗi giá trị ghi thời điểm của chính nó; nguồn chưa có số liệu thì hiện NO_DATA, không điền thay.')
