"""Data for the map station drawer and the river-mouth tide layer. Read-only; reuses the serving run and FES atlas.

The 7-day values go through the same persistence gate as the map, unlike the raw model series on the station page.
Hourly tide stays staff-only (atlas licence); guests get the daily high and range, which are already public.
"""
from datetime import datetime, timedelta, timezone

from backend.services import station_page, trained_daily
from backend.services.workspace import WorkspaceError

VN = timezone(timedelta(hours=7))
MOUTHS = (('FES_CUA_TIEU', 'Cửa Tiểu', 106.783333, 10.216667), ('FES_CUA_DAI', 'Cửa Đại', 106.816667, 10.183333),
          ('FES_HAM_LUONG', 'Hàm Luông', 106.683333, 9.950000))


def _now():
    return datetime.now(VN)


def _public_values(station_id):
    found = []
    for statistic in ('at_07h', 'daily_max', 'bulletin_max'):
        for day, value in station_page._salinity_days(station_id, False, statistic, 'value_native')[0].items():
            found.append((day, value[0] if isinstance(value, (tuple, list)) else value))
    return found


def _is_public(value, origin, readings):
    """A held reading may only be shown to a guest when the same number is in a public reading of the last 30 days."""
    start = (datetime.fromisoformat(origin) - timedelta(days=30)).date().isoformat()
    return any(start <= day <= origin and number is not None and abs(number - value) < 0.01 for day, number in readings)


def _evaluate_origin(station_id, origin, kind, internal, *, abort_on_meteo_missing=False):
    days, readings = [], None
    _, window = trained_daily.forecast_window(origin)
    for day in window:
        values, meta = trained_daily.reference_values(day, origin, kind, 'RF')
        gate_station = ((meta.get('gate') or {}).get('stations') or {}).get(station_id) or {}
        meteo_missing = (
            meta.get('meteo_source') == 'MISSING'
            or station_id in (meta.get('meteo_missing_stations') or ())
            or gate_station.get('reason') in ('METEO_MISSING', 'METEO_MISSING_NO_BASELINE')
        )
        if abort_on_meteo_missing and meteo_missing:
            return None, True
        ec = values.get(station_id)
        source = gate_station.get('source')
        value = None if ec is None else round(float(ec) * 0.0064, 3)
        if value is not None and source == 'PERSISTENCE' and not internal:
            readings = _public_values(station_id) if readings is None else readings
            if not _is_public(value, origin, readings):
                value, source = None, 'WITHHELD'
        days.append(dict(date=day, value=value, source=source or ('MODEL' if value is not None else None)))
    return days, False


def forecast7(station_id, internal, kinds=('h07', 'peak2', 'morning')):
    station_page._station(station_id)
    data = trained_daily.bundle()
    records = [r for r in (data or {}).get('future', {}).get('records', [])
               if r.get('station_id') == station_id and r.get('family') == 'RF']
    empty = dict(station_id=station_id, kind=None, origin=None, days=[])
    if not records:
        return empty
    today_origin = trained_daily.today().isoformat()
    for kind in kinds:
        origins = [r['origin'] for r in records if r.get('target_type') == kind]
        if not origins:
            continue
        stored_origin = max(origins)
        origin, days = stored_origin, None
        if today_origin > stored_origin:
            try:
                live_days, meteo_missing = _evaluate_origin(
                    station_id, today_origin, kind, internal, abort_on_meteo_missing=True,
                )
            except (WorkspaceError, OSError, ValueError):
                live_days, meteo_missing = None, True
            if not meteo_missing and live_days is not None:
                origin, days = today_origin, live_days
        if days is None:
            days, _ = _evaluate_origin(station_id, stored_origin, kind, internal, abort_on_meteo_missing=False)
        # a caller asking for one kind needs the empty days too: they overwrite the ungated series
        if len(kinds) == 1 or any(d['value'] is not None for d in days):
            return dict(station_id=station_id, kind=kind, origin=origin, days=days)
    return empty


def tide_mouths(internal, moment=None):
    moment = (moment or _now()).astimezone(VN)
    today = moment.date().isoformat()
    stamp = moment.strftime('%Y-%m-%dT%H:00')
    later = (moment + timedelta(hours=1)).strftime('%Y-%m-%dT%H:00')
    points = []
    for code, name, lon, lat in MOUTHS:
        days = station_page._fes_days(code)
        hours = dict(days.get(today, []))
        if not hours:
            raise WorkspaceError(503, dict(code='TIDE_MOUTHS_NO_DATA', fallback='NONE', message=today))
        point = dict(id=code, name=name, lon=lon, lat=lat, date=today,
                     max_m=round(max(hours.values()) / 100, 2), range_m=round((max(hours.values()) - min(hours.values())) / 100, 2))
        if internal:
            after = dict(hours, **dict(days.get(later[:10], [])))
            point.update(time=stamp, value_m=round(hours[stamp] / 100, 2) if stamp in hours else None,
                         rising=after[later] > hours[stamp] if stamp in hours and later in after else None)
        points.append(point)
    return dict(hourly=internal, kind='MODEL', source='FES2022b · ô ngoài cửa sông (triều thiên văn, chưa kiểm chứng)', points=points)
