"""Tidal Propagation Explorer (WP-H3): retrospective 2016 and 2018 results served from the private derived-results store.

Descriptive and explanatory only. It is not an operational forecast, not a hydrodynamic or salt-transport model, and a tidal phase lag
is never read as a water or salt travel time. Hull's clock is 'naive' (zone not documented): every table exists in two variants,
``published`` (as is) and ``utc7`` (declared HYPOTHESIS, never tuned). Hull gauge coordinates are unverified, so no position is served.
"""
import io
import json
import math
from functools import lru_cache

import numpy as np
import pandas as pd
from fastapi import HTTPException

from backend.services import hydro_private as hp

RESULTS_DIR = 'hydrology/hydro_explorer_results_20261202'
HULL_WL_DIR = 'hydrology/hull_vmd_waterlevel_2016_2018_20261202'
HULL_Q_DIR = 'hydrology/hull_vmd_discharge_2001_2018_20261202'
YEARS = (2016, 2018)
WINDOW = {'year': 'year', 'dry': '2-4', 'flood': '8-10'}
RANGE_WINDOW = {'year': 'year', 'dry': 'dry Feb-Apr', 'flood': 'flood Aug-Oct'}   # window names used by the amplitudes table
WINDOW_LABEL = {'year': 'Cả năm', 'dry': 'Mùa khô (tháng 2–4)', 'flood': 'Mùa lũ (tháng 8–10)'}
VARIANTS = {'published': 'published', 'utc7': 'utc7'}
VARIANT_LABEL = {'published': 'Đồng hồ Hull như công bố (naive, múi giờ không nêu)', 'utc7': 'GIẢ THUYẾT: đồng hồ Hull đọc như UTC+7 (chưa được tài liệu xác nhận)'}
FILE_VARIANTS = {'published': 'published', 'utc7': 'utc7'}

STATIONS = {
    'Vungtau': {'label': 'Vũng Tàu', 'role': 'COAST_REFERENCE', 'branch': 'Ven biển (tham chiếu)', 'independent': True,
                'note': 'Trạm ven biển dùng làm tham chiếu biên độ. Hull theo dõi chuỗi UHSLC trong kho ở lệch khoảng 1 giờ; datum khác.'},
    'Anthuan': {'label': 'An Thuận', 'role': 'COAST', 'branch': 'Cửa sông Hàm Luông', 'independent': True, 'note': 'Tọa độ không có trong Hull; trùng tên với trạm độ mặn Zenodo, không phải bằng chứng vị trí máy đo.'},
    'Trande': {'label': 'Trần Đề', 'role': 'COAST', 'branch': 'Cửa sông Hậu', 'independent': True, 'note': 'Cửa sông Hậu; tọa độ máy đo chưa xác minh.'},
    'Mythuan': {'label': 'Mỹ Thuận', 'role': 'INLAND', 'branch': 'Sông Tiền', 'independent': True, 'note': 'Có hai mã MRC khác nhau 2,7 km; Hull không nói mã nào.'},
    'Cantho': {'label': 'Cần Thơ', 'role': 'INLAND', 'branch': 'Sông Hậu', 'independent': True, 'note': 'Ba ứng viên tọa độ cách nhau tới khoảng 10 km.'},
    'Vamnao': {'label': 'Vàm Nao', 'role': 'INLAND', 'branch': 'Kênh nối sông Tiền – sông Hậu', 'independent': True, 'note': 'Kênh nối; không thuộc một tuyến truyền triều liên tục với trạm khác.'},
    'Binhdai': {'label': 'Bình Đại', 'role': 'DEPENDENT', 'branch': 'Cửa Đại (không độc lập)', 'independent': False, 'note': 'Bằng Vũng Tàu + 0,397 m: không phải quan trắc độc lập, không dùng trong phân tích.'},
    'Bentrai': {'label': 'Bến Trại', 'role': 'DEPENDENT', 'branch': 'Cổ Chiên (không độc lập)', 'independent': False, 'note': 'Bằng 1,044 × An Thuận − 0,005: không phải quan trắc độc lập, không dùng trong phân tích.'},
}
SOURCE_STATION = {f'Hull_{k}': k for k in STATIONS}
Q_STATIONS = {'TanChau': 'Tân Châu', 'ChauDoc': 'Châu Đốc', 'MyTHuan': 'Mỹ Thuận', 'CanTho': 'Cần Thơ', 'VamNao': 'Vàm Nao'}
INLAND_FOR_RELATION = ('Mythuan', 'Cantho', 'Vamnao')

CAVEATS = [
    'Hull UTC+7 là giả thuyết có hai bằng chứng độc lập nhưng chưa được tài liệu xác nhận; mọi bảng có hai biến thể.',
    'Chuỗi UHSLC trong kho có sai lệch nhãn thời gian khoảng 1 giờ so với GTSM và Hull, chưa giải quyết được nguyên nhân.',
    'Tọa độ các máy đo Hull chưa được xác minh; vì vậy không có trạm nào được vẽ như vị trí chính xác hay dùng làm neo không gian.',
    'Datum mực nước Hull chưa biết; chỉ dùng biên độ, độ lệch pha và dị thường sau loại trung bình.',
    'Bình Đại và Bến Trại là bản sao tuyến tính của Vũng Tàu và An Thuận, không phải hai chuỗi độc lập.',
    'Độ trễ pha triều không phải thời gian vận chuyển nước hay muối.',
    'Dấu âm của lưu lượng chưa được metadata Hull xác nhận; không diễn giải là dòng ngược.',
    'Các trạm thuộc những nhánh khác nhau không tạo thành một tuyến truyền triều liên tục.',
    'Đây là kết quả hồi cứu hai năm 2016 và 2018, không phải mô hình dự báo vận hành; R² không phải độ chính xác dự báo.',
]


def _read_table(variant, name):
    if variant not in VARIANTS:
        raise HTTPException(422, 'variant phải là published hoặc utc7.')
    return pd.read_csv(io.BytesIO(hp.read_verified(RESULTS_DIR, f'{FILE_VARIANTS[variant]}/{name}')))


def _read_common(name):
    return pd.read_csv(io.BytesIO(hp.read_verified(RESULTS_DIR, name)))


def _records(df):
    out = []
    for row in df.to_dict('records'):
        out.append({k: (None if isinstance(v, float) and math.isnan(v) else (v.item() if hasattr(v, 'item') else v)) for k, v in row.items()})
    return out


def _check(year, season, variant):
    if year not in YEARS:
        raise HTTPException(422, 'Chỉ có năm 2016 và 2018.')
    if season not in WINDOW:
        raise HTTPException(422, 'season phải là year, dry hoặc flood.')
    if variant not in VARIANTS:
        raise HTTPException(422, 'variant phải là published hoặc utc7.')


def options():
    return {'years': list(YEARS), 'seasons': [{'id': k, 'label': v} for k, v in WINDOW_LABEL.items()],
            'variants': [{'id': k, 'label': v, 'hypothesis': k == 'utc7'} for k, v in VARIANT_LABEL.items()],
            'stations': [{'id': k, **{kk: vv for kk, vv in v.items()}, 'position': 'UNVERIFIED_NOT_SHOWN'} for k, v in STATIONS.items()],
            'discharge_stations': [{'id': k, 'label': v} for k, v in Q_STATIONS.items()], 'caveats': CAVEATS,
            'mode': 'RETROSPECTIVE_RESEARCH_NOT_OPERATIONAL_FORECAST'}


def harmonics(year, season, variant):
    _check(year, season, variant)
    df = _read_table(variant, 'harmonics_vs_hull_vungtau.csv')
    df = df[(df.year == year) & (df.window == WINDOW[season])]
    rows = []
    for r in _records(df):
        src = r['source']
        station = SOURCE_STATION.get(src)
        kind = ('Quan trắc Hull' if station else 'Mô hình FES2022b' if src.startswith('FES') else 'Quan trắc UHSLC (kho)' if src.startswith('UHSLC') else 'Mô hình GTSM')
        rows.append({**r, 'station': station, 'label': STATIONS[station]['label'] if station else src, 'kind': kind,
                     'branch': STATIONS[station]['branch'] if station else None})
    return {'year': year, 'season': season, 'season_label': WINDOW_LABEL[season], 'variant': variant, 'variant_label': VARIANT_LABEL[variant],
            'reference': 'Hull Vũng Tàu', 'ci_method': 'bootstrap theo khối 72 giờ, khoảng 2,5–97,5 %', 'rows': rows,
            'definitions': {'amp_ratio_to_ref': 'biên độ thành phần của chuỗi chia biên độ cùng thành phần tại Hull Vũng Tàu', 'phase_lag_h': 'chênh pha quy ra giờ; không phải thời gian vận chuyển nước hay muối'},
            'caveats': CAVEATS}


def ranges(year, season, variant):
    _check(year, season, variant)
    df = _read_table(variant, 'amplitudes_range_by_source_year_window.csv')
    df = df[(df.year == year) & (df.window == RANGE_WINDOW[season])]
    rows = []
    for r in _records(df):
        st = SOURCE_STATION.get(r['source'])
        rows.append({**r, 'station': st, 'label': STATIONS[st]['label'] if st else r['source']})
    return {'year': year, 'season': season, 'variant': variant, 'rows': rows, 'caveats': CAVEATS[:5]}


# ---- hourly series and discharge --------------------------------------------------------------------

@lru_cache(maxsize=4)
def _wl(token):
    raw = hp.read_verified(HULL_WL_DIR, 'derived/waterlevel_long.csv.gz')
    d = pd.read_csv(io.BytesIO(raw), compression='gzip', parse_dates=['time_local_naive'])
    d['t'] = d.time_local_naive.dt.round('min')
    return d.drop_duplicates(['station', 't']).pivot(index='t', columns='station', values='wl_m').sort_index()


@lru_cache(maxsize=4)
def _q(token):
    raw = hp.read_verified(HULL_Q_DIR, 'derived/discharge_long_flagged.csv.gz')
    d = pd.read_csv(io.BytesIO(raw), compression='gzip', parse_dates=['t'], low_memory=False)
    d = d[~d.qflags.fillna('').str.contains('PADDING|EXTRA_ROW|DUPLICATE_TIMESTAMP')].drop_duplicates(['station', 't'])
    d = d[d.t.dt.year.isin(YEARS)]
    return d.pivot(index='t', columns='station', values='q_m3s').sort_index()


def _token():
    return hp.private_dir().as_posix()


def _shifted(frame, variant):
    if variant == 'utc7':
        frame = frame.copy(); frame.index = frame.index - pd.Timedelta(hours=7)   # declared hypothesis only; never tuned
    return frame


def _nullable(arr):
    return [None if (x is None or (isinstance(x, float) and math.isnan(x))) else round(float(x), 3) for x in np.asarray(arr, float)]


def series(year, start, end, stations, variant):
    if year not in YEARS:
        raise HTTPException(422, 'Chỉ có năm 2016 và 2018.')
    if variant not in VARIANTS:
        raise HTTPException(422, 'variant phải là published hoặc utc7.')
    try:
        s, e = pd.Timestamp(start), pd.Timestamp(end) + pd.Timedelta(hours=23)
    except ValueError:
        raise HTTPException(422, 'Ngày không hợp lệ.') from None
    if s.year != year or e.year != year or e < s or (e - s).days > 31:
        raise HTTPException(422, 'Khoảng chọn phải nằm trong năm đã chọn và không quá 31 ngày.')
    wanted = [x for x in stations if x in STATIONS and STATIONS[x]['independent']]
    if not wanted:
        raise HTTPException(422, 'Chọn ít nhất một trạm độc lập (Bình Đại và Bến Trại không dùng).')
    hw = _shifted(_wl(_token()), variant)
    idx = pd.date_range(s.floor('h'), e.floor('h'), freq='h')
    out = {}
    for st in wanted:
        out[st] = _nullable(hw[st].reindex(idx)) if st in hw else [None] * len(idx)
    q = _shifted(_q(_token()), variant)
    qd = q['TanChau'].reindex(idx) if 'TanChau' in q else None
    return {'year': year, 'variant': variant, 'variant_label': VARIANT_LABEL[variant], 'clock': 'naive (Hull); không có múi giờ trong nguồn',
            't': [t.strftime('%Y-%m-%dT%H:%M:%S') for t in idx], 'stations': {k: {'label': STATIONS[k]['label'], 'branch': STATIONS[k]['branch'], 'values_m': v} for k, v in out.items()},
            'tan_chau_q_m3s': None if qd is None else _nullable(qd), 'datum_note': 'Datum Hull chưa biết: hiển thị dị thường sau loại trung bình khoảng chọn.',
            'q_note': 'Lưu lượng Tân Châu theo giờ; dấu âm không được diễn giải là dòng ngược.', 'caveats': CAVEATS}


def _daily_range(frame, col, yr):
    s = frame[col].dropna(); s = s[s.index.year == yr]
    r = s.groupby(s.index.date).agg(lambda x: x.max() - x.min() if x.count() >= 20 else np.nan)
    r.index = pd.to_datetime(r.index)
    return r


def _daily_q(frame, yr):
    qf = frame['TanChau'].dropna(); qf = qf[qf.index.year == yr]
    s = qf.rolling(25, center=True, min_periods=20).mean()      # as in the stored analysis (centred); the audit shows trailing and previous-day variants agree
    d = s.groupby(s.index.date).mean(); d.index = pd.to_datetime(d.index)
    return d


def discharge_daily(station, year, variant):
    if station not in INLAND_FOR_RELATION:
        raise HTTPException(422, 'Chỉ có Mỹ Thuận, Cần Thơ hoặc Vàm Nao.')
    if year not in YEARS:
        raise HTTPException(422, 'Chỉ có năm 2016 và 2018.')
    hw = _shifted(_wl(_token()), variant); q = _shifted(_q(_token()), variant)
    d = pd.concat([_daily_range(hw, station, year), _daily_range(hw, 'Vungtau', year), _daily_q(q, year)], axis=1, keys=['inland', 'coast', 'q']).dropna()
    items = [{'date': i.strftime('%Y-%m-%d'), 'inland_range_m': round(float(r.inland), 3), 'coast_range_m': round(float(r.coast), 3), 'q_m3s': round(float(r.q), 1), 'ln_q': round(float(np.log(r.q)), 3),
              'month': int(i.month), 'season': 'dry' if 2 <= i.month <= 4 else 'flood' if 8 <= i.month <= 10 else 'other'} for i, r in d.iterrows()]
    return {'station': station, 'label': STATIONS[station]['label'], 'year': year, 'variant': variant, 'n_days': len(items), 'items': items,
            'definition': 'biên độ ngày = lớn nhất trừ nhỏ nhất của chuỗi giờ (≥ 20 giờ); Q = trung bình trượt 25 giờ căn giữa của Tân Châu, trung bình theo ngày', 'caveats': CAVEATS}


def discharge_relation():
    rr = _read_table('published', 'range_ratio_vs_upstream_discharge.csv')
    rr7 = _read_table('utc7', 'range_ratio_vs_upstream_discharge.csv')
    cv = _read_table('published', 'range_prediction_cross_year.csv')
    av = _read_table('published', 'audit_discharge_range_variants.csv')
    ac = _read_table('published', 'audit_discharge_range_cross_year_variants.csv')
    notes = json.loads(hp.read_verified(RESULTS_DIR, 'published/audit_discharge_range_notes.json'))
    keep = ['variant', 'station', 'year', 'n_days', 'R2_coast_only', 'R2_coast_plus_lnQ', 'R2_coast_plus_season', 'R2_coast_season_lnQ', 'dR2_lnQ_over_coast',
            'dR2_lnQ_over_coast_and_season', 'dR2_block_ci_lo', 'dR2_block_ci_hi', 'dR2_iid_ci_lo', 'dR2_iid_ci_hi', 'resid_lag1_autocorr', 'n_eff_lag1', 'std_inland_range_m']
    return {'in_sample': _records(av[av.variant == 'centred25'][keep]), 'in_sample_other_windows': _records(av[av.variant != 'centred25'][keep]),
            'cross_year': _records(ac[ac.variant == 'centred25']), 'cross_year_other_windows': _records(ac[ac.variant != 'centred25']),
            'stored_ratio_table': _records(rr), 'stored_ratio_table_utc7_hypothesis': _records(rr7), 'stored_cross_year': _records(cv),
            'definitions': notes['definitions'], 'q_checks': notes['q_checks'], 'stored_numbers_reproduced': notes['stored_numbers_reproduced'],
            'reading': ['R² là trên biên độ ngày nội địa (mét), trong mẫu, từng trạm và năm; không phải trên tỷ lệ và không phải độ chính xác dự báo.',
                        'MAE là sai số tuyệt đối trung bình (mét) trên năm còn lại sau khi ước lượng tham số ở một năm.',
                        'Với hai năm, ảnh hưởng của ln Q không tách được khỏi chu kỳ mùa: khi đã có thành phần mùa, ln Q chỉ thêm 0,002–0,032 vào R².',
                        'Khoảng tin cậy hiển thị là bootstrap theo khối 14 ngày; bootstrap độc lập từng ngày quá hẹp vì phần dư tự tương quan 0,72–0,94.',
                        'Phân tích hồi cứu cùng ngày, không dùng để dự báo.'], 'caveats': CAVEATS}


def discharge_summary(year):
    if year not in YEARS:
        raise HTTPException(422, 'Chỉ có năm 2016 và 2018.')
    q = _q(_token())
    q = q[q.index.year == year]
    rows = []
    for col, label in Q_STATIONS.items():
        if col not in q:
            continue
        s = q[col].dropna()
        for month, g in s.groupby(s.index.month):
            rows.append({'station': col, 'label': label, 'month': int(month), 'hours': int(len(g)), 'mean_m3s': round(float(g.mean()), 1), 'median_m3s': round(float(g.median()), 1),
                         'negative_hours': int((g < 0).sum()), 'negative_share': round(float((g < 0).mean()), 4)})
    return {'year': year, 'rows': rows, 'sign_note': 'Quy ước dấu của lưu lượng chưa được metadata Hull xác nhận; giá trị âm không được diễn giải là dòng ngược.', 'caveats': CAVEATS}
