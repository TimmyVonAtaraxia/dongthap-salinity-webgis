"""Coastal Water Level Explorer (WP-H2): GTSM v3 total water level, surge residual, derived tide-only, FES2022b, Hull Vung Tau overlay.

Four things are kept apart and labelled everywhere:
  * modelled water level      = GTSM total_water_level (tide + surge + mean sea level)
  * meteorological surge      = GTSM storm_surge_residual
  * tide-only (derived)       = total_water_level - storm_surge_residual, by the product definition; undefined where either is missing
  * astronomical tide (model) = FES2022b, a different model and a different place (offshore proxy)
  * observed water level      = Hull Vung Tau table (datum and clock not documented); shown only on request, never shifted
GTSM exists for 2016, 2018 and 2021-2024 only. Years are never joined and nothing is filled. All timestamps are UTC.
"""
import io
import math
import re
from functools import lru_cache

import numpy as np
import pandas as pd
from fastapi import HTTPException

from backend.services import hydro_private as hp

GTSM_DIR = 'oceanography/gtsm_reanalysis_v3_mouths_20261202'
HULL_WL_DIR = 'hydrology/hull_vmd_waterlevel_2016_2018_20261202'
FES_DIR = 'fes2022b_mouths_20261129'
YEARS = (2016, 2018, 2021, 2022, 2023, 2024)
MAX_HOURLY_DAYS = 62
FILL_COLLISION_NOTE = ('Giá trị NaN đơn lẻ trùng giá trị fill −0,999 m của NetCDF (42 trong 47 giá trị mực nước tổng 2016/2018, 65 trong 70 giá trị 2021–2024); '
                       'không điền. Nguyên nhân 45 giá trị surge thiếu năm 2016/2018 chưa được xác lập.')
CONSTITUENTS = {'M2': 12.4206012, 'S2': 12.0, 'N2': 12.6583482, 'K2': 11.9672348, 'K1': 23.9344697, 'O1': 25.8193417, 'P1': 24.0658902, 'Q1': 26.8683567,
                'M4': 6.2103006, 'MS4': 6.1033393, 'MN4': 6.2691741}
KEY = ('M2', 'S2', 'K1', 'O1')
REPRESENTATIVE = {'16651': ('CUA_TIEU', 'Đại diện ngoài khơi gần cửa Cửa Tiểu (18,6 km từ nút cửa GRIT), không phải trạm tại cửa'),
                  '16652': ('CUA_DAI', 'Đại diện ngoài khơi gần cửa Cửa Đại (16,1 km từ nút cửa GRIT), không phải trạm tại cửa')}
FES_PAIR = {'16651': 'FES_CUA_TIEU', '16652': 'FES_CUA_DAI'}
OBSERVED = {'none': None, 'hull_published': 0, 'hull_utc7': 7}
VUNGTAU = {'lon': 107.08, 'lat': 10.3351324, 'status': 'NAME_MATCH_NOT_PROVEN_SAME_GAUGE (MRC inventory); tọa độ máy đo Hull chưa xác minh'}


def _unavailable(msg):
    return hp._unavailable(msg)


# ---- GTSM ---------------------------------------------------------------------------------------

@lru_cache(maxsize=1)
def _points():
    df = pd.read_csv(io.BytesIO(hp.read_verified(GTSM_DIR, 'provenance/gtsm_points.csv')), dtype={'station': str})
    return df


def _file_set():
    base = hp.private_dir() / GTSM_DIR / 'extract'
    return base


@lru_cache(maxsize=1)
def _months():
    """(variable, YYYYMM) pairs present in the manifest of the GTSM store."""
    import json
    try:
        m = json.loads((hp.private_dir() / GTSM_DIR / 'manifest.json').read_bytes())
    except (OSError, ValueError):
        raise _unavailable('Kho GTSM chưa được cài đặt trên máy chủ này.') from None
    out = set()
    for f in m.get('files', []):
        g = re.match(r'extract/(total_water_level|storm_surge_residual)_hourly_(\d{6})_v3\.csv$', f.get('file', ''))
        if g:
            out.add((g.group(1), g.group(2)))
    return frozenset(out)


@lru_cache(maxsize=96)
def _month_frame(variable, ym, token):
    raw = hp.read_verified(GTSM_DIR, f'extract/{variable}_hourly_{ym}_v3.csv')
    d = pd.read_csv(io.BytesIO(raw), dtype={'station': str})
    d['t'] = pd.to_datetime(d.time_utc, utc=True).dt.tz_localize(None)
    return d.pivot(index='t', columns='station', values='value_m').sort_index()


def _month_token():
    return hp.private_dir().as_posix()


def _check_point(point):
    pts = _points()
    row = pts[pts.station == point]
    if row.empty:
        raise HTTPException(404, 'Điểm GTSM không có trong 14 điểm đã trích.')
    return row.iloc[0]


def _year_months(year):
    return [f'{year}{m:02d}' for m in range(1, 13)]


def gtsm_frame(point, start, end):
    """Hourly frame (twl, surge, tide) on a complete UTC hourly index; months absent from the store stay NaN (never filled)."""
    idx = pd.date_range(start, end, freq='h')
    out = pd.DataFrame(index=idx, columns=['twl', 'surge'], dtype=float)
    months = _months()
    for ym in sorted({f'{t.year}{t.month:02d}' for t in idx}):
        for var, col in (('total_water_level', 'twl'), ('storm_surge_residual', 'surge')):
            if (var, ym) not in months:
                continue
            f = _month_frame(var, ym, _month_token())
            if point in f.columns:
                s = f[point].reindex(idx)
                out[col] = out[col].where(s.isna(), s)
    out['tide'] = out.twl - out.surge
    return out


def _available_years(point):
    months = _months()
    result = {}
    for y in YEARS:
        have = [m for m in _year_months(y) if ('total_water_level', m) in months and ('storm_surge_residual', m) in months]
        result[str(y)] = {'months_present': len(have), 'complete': len(have) == 12, 'missing_months': [m for m in _year_months(y) if m not in have]}
    return result


def points():
    pts = _points()
    items = []
    for _, r in pts.iterrows():
        rep = REPRESENTATIVE.get(r.station)
        items.append({'point': r.station, 'lon': float(r.lon), 'lat': float(r.lat), 'role': rep[0] if rep else 'OTHER_OFFSHORE_POINT',
                      'role_note': rep[1] if rep else 'Điểm lưới mô hình GTSM trong khung 106,0–107,4 E, 9,3–10,9 N; không phải trạm quan trắc',
                      'fes_pair': FES_PAIR.get(r.station), 'is_gauge': False})
    return {'points': items, 'years_with_data': [str(y) for y in YEARS], 'years_availability': _available_years('16651'),
            'time_basis': 'UTC', 'vertical_datum': 'mean sea level (GTSM; mốc 1986–2005 theo hướng dẫn sản phẩm, chưa xác minh tại máy này)',
            'definitions': _definitions(), 'limitations': _limitations()}


def _definitions():
    return {'total_water_level': 'GTSM v3 mực nước tổng = triều + nước dâng + mực biển trung bình (mô hình tái phân tích ERA5, không phải quan trắc)',
            'storm_surge_residual': 'GTSM nước dâng khí tượng = mực nước tổng trừ mô phỏng chỉ có triều',
            'tide_only': 'Suy ra đúng định nghĩa: mực nước tổng trừ nước dâng; không có tại giờ thiếu một trong hai biến',
            'fes': 'FES2022b: triều thiên văn từ mô hình khác, tại điểm lưới gần cửa sông (không cùng vị trí với điểm GTSM)',
            'observed': 'Hull Vũng Tàu: bảng mực nước quan trắc, datum chưa biết, múi giờ chưa được tài liệu xác nhận'}


def _limitations():
    return ['GTSM là tái phân tích tính sau sự kiện, không phải dự báo và không phải quan trắc.',
            'GTSM chỉ có năm 2016, 2018, 2021–2024; các năm không được nối thành chuỗi liên tục và không có năm nào được điền.',
            'Hai điểm 16651 và 16652 là đại diện ngoài khơi, không phải trạm quan trắc tại cửa.',
            FILL_COLLISION_NOTE,
            'Datum GTSM (mực biển trung bình), FES (trung bình dài hạn của triều) và Hull (chưa biết) không tương thích: đối chiếu dùng dị thường sau loại trung bình.',
            'Mọi mốc thời gian là UTC; không dịch chuỗi nào.']


def _check_range(start, end, hourly=True):
    try:
        s = pd.Timestamp(start); e = pd.Timestamp(end)
    except ValueError:
        raise HTTPException(422, 'Ngày không hợp lệ.') from None
    if e < s:
        raise HTTPException(422, 'Ngày kết thúc phải sau hoặc bằng ngày bắt đầu.')
    if s.year not in YEARS or e.year not in YEARS or s.year != e.year:
        raise HTTPException(422, 'Khoảng chọn phải nằm trong một năm có dữ liệu GTSM: ' + ', '.join(map(str, YEARS)) + '. Không nối các năm rời rạc.')
    if hourly and (e - s).days >= MAX_HOURLY_DAYS:
        raise HTTPException(422, f'Chuỗi theo giờ giới hạn {MAX_HOURLY_DAYS} ngày; chọn khoảng ngắn hơn hoặc dùng tổng hợp theo ngày.')
    return s.normalize(), e.normalize() + pd.Timedelta(hours=23)


# ---- FES ----------------------------------------------------------------------------------------

@lru_cache(maxsize=1)
def _fes():
    raw = hp.read_verified(FES_DIR, 'hourly_tide.csv', base=hp.ROOT / 'data/external')
    d = pd.read_csv(io.BytesIO(raw), usecols=['station_id', 'observation_time', 'value', 'unit'], encoding='utf-8-sig')
    d = d[d.station_id.isin(set(FES_PAIR.values()))]
    d['t'] = pd.to_datetime(d.observation_time, utc=True).dt.tz_localize(None)
    return d.pivot(index='t', columns='station_id', values='value').div(100.0).sort_index()   # cm -> m


def _fes_series(point, idx):
    name = FES_PAIR.get(point)
    if name is None:
        return None
    return _fes()[name].reindex(idx)


# ---- Hull observed overlay --------------------------------------------------------------------------

@lru_cache(maxsize=1)
def _hull_vungtau():
    raw = hp.read_verified(HULL_WL_DIR, 'derived/waterlevel_long.csv.gz')
    d = pd.read_csv(io.BytesIO(raw), compression='gzip', parse_dates=['time_local_naive'])
    d = d[d.station == 'Vungtau'].copy()
    d['t'] = d.time_local_naive.dt.round('min')
    return d.drop_duplicates('t').set_index('t').wl_m.sort_index()


def _observed(mode, idx):
    if mode not in OBSERVED:
        raise HTTPException(422, 'observed phải là none, hull_published hoặc hull_utc7.')
    shift = OBSERVED[mode]
    if shift is None:
        return None
    s = _hull_vungtau().copy()
    s.index = s.index - pd.Timedelta(hours=shift)     # 0 = as published; 7 = declared hypothesis (naive clock read as UTC+7)
    return s.reindex(idx)


def _nullable(arr):
    return [None if (x is None or (isinstance(x, float) and math.isnan(x))) else round(float(x), 4) for x in np.asarray(arr, float)]


# ---- harmonics -------------------------------------------------------------------------------------

def harmonic_amplitudes(index, values, report=KEY, names=tuple(CONSTITUENTS)):
    """Least-squares fit of all 11 constituents (as in the stored analysis); amplitudes (m) of the ``report`` ones are returned."""
    s = pd.Series(values, index=index).dropna()
    if len(s) < 24 * 30:
        return None
    t = ((s.index - s.index[0]).total_seconds() / 3600.0).to_numpy()
    cols = [np.ones_like(t)]
    for n in names:
        w = 2 * np.pi / CONSTITUENTS[n]
        cols += [np.cos(w * t), np.sin(w * t)]
    X = np.column_stack(cols)
    b = np.linalg.lstsq(X, s.to_numpy(), rcond=None)[0]
    return {n: round(float(math.hypot(b[1 + 2 * i], b[2 + 2 * i])), 4) for i, n in enumerate(names) if n in report}


# ---- public API -----------------------------------------------------------------------------------------

def series(point, start, end, observed='none'):
    row = _check_point(point)
    s, e = _check_range(start, end, hourly=True)
    f = gtsm_frame(point, s, e)
    fes = _fes_series(point, f.index)
    obs = _observed(observed, f.index)
    n_twl = int(f.twl.notna().sum())
    return {
        'point': point, 'lon': float(row.lon), 'lat': float(row.lat), 'time_basis': 'UTC', 'resolution': 'hourly',
        'range': {'start': str(s), 'end': str(e)}, 'role_note': REPRESENTATIVE.get(point, (None, 'Điểm lưới mô hình, không phải trạm'))[1],
        't': [t.strftime('%Y-%m-%dT%H:%M:%SZ') for t in f.index],
        'total_water_level_m': _nullable(f.twl), 'storm_surge_residual_m': _nullable(f.surge), 'tide_only_m': _nullable(f.tide),
        'fes_tide_m': None if fes is None else _nullable(fes),
        'observed_hull_vungtau_m': None if obs is None else _nullable(obs),
        'observed_clock': {'none': None, 'hull_published': 'đồng hồ Hull như công bố (naive, múi giờ không nêu)', 'hull_utc7': 'GIẢ THUYẾT: đồng hồ Hull đọc như UTC+7, chưa được tài liệu xác nhận'}[observed],
        'observed_distance_km': None if obs is None else round(_haversine(row.lon, row.lat, VUNGTAU['lon'], VUNGTAU['lat']), 1),
        'observed_station_note': None if obs is None else VUNGTAU['status'],
        'counts': {'hours': len(f), 'twl_present': n_twl, 'surge_present': int(f.surge.notna().sum()), 'tide_present': int(f.tide.notna().sum()),
                   'twl_missing': len(f) - n_twl},
        'gaps': _gaps(f.twl), 'definitions': _definitions(), 'limitations': _limitations(),
        'datum_note': 'Các chuỗi có datum khác nhau; so sánh dùng dị thường sau loại trung bình trong khoảng chọn (xem /coastal/compare).',
    }


def _haversine(lon1, lat1, lon2, lat2):
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def _gaps(s):
    miss = s.isna().to_numpy()
    out, i = [], 0
    while i < len(miss):
        if miss[i]:
            j = i
            while j + 1 < len(miss) and miss[j + 1]:
                j += 1
            out.append({'from': s.index[i].strftime('%Y-%m-%dT%H:%M:%SZ'), 'to': s.index[j].strftime('%Y-%m-%dT%H:%M:%SZ'), 'hours': j - i + 1})
            i = j + 1
        else:
            i += 1
    return out


def daily(point, year):
    row = _check_point(point)
    if year not in YEARS:
        raise HTTPException(422, 'Năm không có dữ liệu GTSM: ' + ', '.join(map(str, YEARS)) + '.')
    f = gtsm_frame(point, f'{year}-01-01', f'{year}-12-31 23:00')
    fes = _fes_series(point, f.index)
    f['fes'] = np.nan if fes is None else fes
    g = f.groupby(f.index.date)

    def rng(col):
        return g[col].agg(lambda x: float(x.max() - x.min()) if x.count() >= 20 else np.nan)
    d = pd.DataFrame({'tide_range_m': rng('tide'), 'twl_range_m': rng('twl'), 'fes_range_m': rng('fes'), 'surge_mean_m': g.surge.mean(),
                      'surge_max_m': g.surge.max(), 'hours_twl': g.twl.count()})
    tr = d.tide_range_m.dropna()
    spring = neap = None
    labels = pd.Series('', index=d.index)
    if len(tr) >= 30:
        hi, lo = tr.quantile(0.8), tr.quantile(0.2)
        labels[d.tide_range_m >= hi] = 'SPRING_TOP20'
        labels[d.tide_range_m <= lo] = 'NEAP_BOTTOM20'
        spring = float(tr[tr >= hi].mean()); neap = float(tr[tr <= lo].mean())
    items = [{'date': str(k), 'tide_range_m': _r(v.tide_range_m), 'twl_range_m': _r(v.twl_range_m), 'fes_range_m': _r(v.fes_range_m),
              'surge_mean_m': _r(v.surge_mean_m), 'surge_max_m': _r(v.surge_max_m), 'hours': int(v.hours_twl), 'class': labels[k]} for k, v in d.iterrows()]
    return {'point': point, 'year': year, 'time_basis': 'UTC (ngày UTC, 00–24 giờ)', 'items': items,
            'summary': {'days': len(d), 'days_with_tide_range': int(len(tr)), 'mean_tide_range_m': _r(tr.mean()) if len(tr) else None,
                        'spring_top20_mean_m': _r(spring), 'neap_bottom20_mean_m': _r(neap),
                        'spring_over_neap': None if not spring or not neap else round(spring / neap, 2),
                        'mean_daily_range_fes_m': None if fes is None else _r(d.fes_range_m.mean()),
                        'class_definition': 'xếp loại bằng phân vị 80 % và 20 % của biên độ ngày của triều suy ra (TWL − surge); là quy ước mô tả, không phải lịch trăng'},
            'limitations': _limitations(), 'definitions': _definitions()}


def _r(v):
    return None if v is None or (isinstance(v, float) and math.isnan(v)) else round(float(v), 4)


def compare(point, start, end, observed='none'):
    """Anomaly-only comparison of tide-only GTSM with FES (and Hull on request): lag 0, no shift, datum offsets not applied."""
    row = _check_point(point)
    s, e = _check_range(start, end, hourly=False)
    f = gtsm_frame(point, s, e)
    fes = _fes_series(point, f.index)
    obs = _observed(observed, f.index)
    cols = {'GTSM tide-only (TWL − surge)': f.tide, 'GTSM total water level': f.twl}
    if fes is not None:
        cols['FES2022b'] = fes
    if obs is not None:
        cols['Hull Vũng Tàu quan trắc'] = obs
    ref_name = 'GTSM tide-only (TWL − surge)'
    ref = cols[ref_name]
    rows = []
    for name, ser in cols.items():
        pair = pd.concat([ref, ser], axis=1, keys=['a', 'b']).dropna()
        amps = harmonic_amplitudes(ser.index, ser.to_numpy())
        entry = {'series': name, 'n_hours': int(ser.notna().sum()), 'mean_m': _r(ser.mean()), 'harmonic_amplitude_m': amps, 'amplitude_basis': 'bình phương tối thiểu 11 thành phần (M2, S2, N2, K2, K1, O1, P1, Q1, M4, MS4, MN4) trong khoảng chọn, báo cáo M2, S2, K1, O1; cần từ 30 ngày'}
        if name != ref_name and len(pair) >= 48:
            a = pair.a - pair.a.mean(); b = pair.b - pair.b.mean()
            entry.update({'n_pairs': len(pair), 'r_lag0': _r(float(np.corrcoef(a, b)[0, 1])), 'rmse_demeaned_m': _r(float(np.sqrt(((b - a) ** 2).mean()))),
                          'mae_demeaned_m': _r(float((b - a).abs().mean())), 'std_ratio_vs_reference': _r(float(b.std() / a.std())),
                          'mean_offset_m_NOT_APPLIED': _r(float(pair.b.mean() - pair.a.mean()))})
        rows.append(entry)
    return {'point': point, 'range': {'start': str(s), 'end': str(e)}, 'reference': ref_name, 'time_basis': 'UTC', 'lag_applied_h': 0,
            'metrics_basis': 'dị thường sau loại trung bình trong khoảng chọn, lag 0 (không dịch thời gian); độ lệch trung bình là chênh datum, không áp dụng',
            'rows': rows, 'observed_clock_mode': observed,
            'observed_distance_km': None if obs is None else round(_haversine(row.lon, row.lat, VUNGTAU['lon'], VUNGTAU['lat']), 1),
            'limitations': _limitations()}
