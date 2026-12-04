"""Data Availability Explorer (WP-H4): what exists, for which quantity, when and at which resolution.

Counts of different quantities are never added together into one 'training samples' figure. Each quantity keeps its own unit of count
(station-months, station-days, hours, point-hours, cells). The usability rules below are explicit predicates on those counts.
"""
import io
import json
from functools import lru_cache

import pandas as pd
from fastapi import HTTPException

from backend.services import hydro_private as hp

RESULTS_DIR = 'hydrology/hydro_explorer_results_20261202'
EC_UNIFIED = hp.ROOT / 'data/derived/ec_unified_20261129/ec_unified.csv'
CATALOG = hp.ROOT / 'docs/DATA_CATALOG.csv'

QUANTITIES = [
    ('EC_rows_all_sources', 'EC/độ mặn: mọi nguồn', 'dòng quan trắc (nhiều kiểu tổng hợp)', 'Không cộng với đại lượng khác'),
    ('EC_MRC_monthly_rows(MY_THO,TAN_CHAU,MY_THUAN)', 'EC MRC 3 trạm', 'mẫu tháng (mỗi tháng tối đa một mẫu mỗi trạm)', 'Mẫu thưa, không phải trung bình tháng'),
    ('EC_dense_daily_rows(bulletins,ODM)', 'EC/độ mặn theo ngày (bản tin, ODM)', 'trạm-ngày (đỉnh triều hoặc max kỳ)', 'Tổng hợp theo ngày; không có chuỗi giờ'),
    ('HullQ_unique_hours_all_stations', 'Lưu lượng Hull (Tân Châu, Châu Đốc, Mỹ Thuận, Cần Thơ, Vàm Nao)', 'giờ duy nhất, cộng các trạm', 'Quy ước dấu và múi giờ chưa xác minh'),
    ('HullWL_hours_all_stations', 'Mực nước Hull (8 chuỗi, 6 độc lập)', 'giờ-trạm', 'Datum và múi giờ chưa biết; hai chuỗi không độc lập'),
    ('FES2022b_hours(2 mouths proxies)', 'FES2022b (2 điểm đại diện cửa sông)', 'giờ-điểm', 'Mô hình, không phải quan trắc'),
    ('UHSLC_VungTau_hours', 'UHSLC Vũng Tàu', 'giờ', 'Sai lệch nhãn thời gian ~1 giờ chưa giải quyết'),
    ('GTSM_v3_point_hours(14 pts x 2 vars)', 'GTSM v3 (14 điểm, 2 biến)', 'điểm-biến-giờ', 'Tái phân tích, không phải quan trắc hay dự báo'),
    ('Bathymetry_Hull_2018_single_beam', 'Cao trình đáy Hull 2018', 'có/không (khảo sát 1 lần)', 'Hòn Dấu MSL; một mốc thời gian'),
    ('Bathymetry_PANGAEA_2018_multibeam(EGM2008)', 'Cao trình đáy PANGAEA 2018', 'có/không (khảo sát 1 lần)', 'EGM2008; không ghép với Hull'),
]
YEAR_NOTES = {
    2016: 'Giàu thủy văn (lưu lượng, mực nước, GTSM, FES, cao trình đáy) nhưng chỉ có EC mẫu tháng, không có độ mặn theo giờ hoặc ngày dày.',
    2018: 'Giàu thủy văn và có cao trình đáy khảo sát; EC chỉ mẫu tháng ở 3 trạm MRC; không có độ mặn dày.',
    2025: 'Có độ mặn bản tin theo ngày; thiếu lưu lượng và mực nước Hull (kết thúc 2018) và GTSM (không có 2025).',
    2026: 'Có độ mặn bản tin theo ngày nhiều nhất; thiếu lưu lượng và mực nước Hull và GTSM (GTSM kết thúc 2024).',
}


def _store_table(name):
    return pd.read_csv(io.BytesIO(hp.read_verified(RESULTS_DIR, name)))


@lru_cache(maxsize=2)
def _ec(stamp):
    if not EC_UNIFIED.is_file():
        raise hp._unavailable('Không có bộ EC hợp nhất.')
    d = pd.read_csv(EC_UNIFIED, usecols=['station', 'observation_date', 'aggregation', 'ec_mS_m', 'source_id'])
    d['year'] = d.observation_date.str[:4].astype(int)
    return d


def _ec_frame():
    st = EC_UNIFIED.stat() if EC_UNIFIED.is_file() else None
    return _ec(None if st is None else (st.st_mtime_ns, st.st_size))


def _nz(v):
    return None if pd.isna(v) else (int(v) if float(v).is_integer() else round(float(v), 3))


def matrix():
    m = _store_table('simultaneity_matrix_by_year.csv')
    rows = []
    for _, r in m.iterrows():
        entry = {'year': int(r.year)}
        for col, *_ in QUANTITIES:
            entry[col] = _nz(r[col]) if col in m.columns else None
        entry['EC_stations'] = _nz(r['EC_stations'])
        rows.append(entry)
    ov = _store_table('pairwise_overlap_years.csv')
    return {'quantities': [{'key': k, 'label': lab, 'count_unit': unit, 'caution': c} for k, lab, unit, c in QUANTITIES], 'years': rows,
            'year_notes': {str(k): v for k, v in YEAR_NOTES.items()},
            'pairwise_overlap': [{'a': r.A, 'b': r.B, 'years_overlap': int(r.years_overlap), 'years': r.years} for _, r in ov.iterrows()],
            'rule': 'Mỗi cột có đơn vị đếm riêng. Các cột không được cộng thành một tổng số mẫu huấn luyện.'}


def usability(year):
    """Rule-based usability of one year for each research question; each rule is an explicit predicate."""
    m = {r['year']: r for r in matrix()['years']}
    if year not in m:
        raise HTTPException(404, 'Năm không có trong ma trận độ phủ.')
    r = m[year]
    n = lambda k: (r.get(k) or 0)
    ec_dense = n('EC_dense_daily_rows(bulletins,ODM)')
    questions = [
        ('tide_propagation', 'Truyền triều nội địa (cần mực nước Hull ≥ 2 trạm độc lập và Vũng Tàu)', n('HullWL_hours_all_stations') > 0, 'Cần mực nước Hull: chỉ có 2016 và 2018.'),
        ('coastal_water_level', 'Mực nước ven biển GTSM', n('GTSM_v3_point_hours(14 pts x 2 vars)') > 0, 'GTSM: 2016, 2018, 2021–2024.'),
        ('discharge_tide_relation', 'Quan hệ lưu lượng – biên độ triều (cần lưu lượng và mực nước cùng năm)', n('HullQ_unique_hours_all_stations') > 0 and n('HullWL_hours_all_stations') > 0, 'Cần lưu lượng và mực nước Hull cùng năm.'),
        ('riverbed_profile', 'Cao trình đáy dọc tuyến', bool(n('Bathymetry_Hull_2018_single_beam') or n('Bathymetry_PANGAEA_2018_multibeam(EGM2008)')), 'Chỉ khảo sát 2018; áp cho mọi năm như hình học tham khảo, không phải đáy của năm đó.'),
        ('daily_salinity_interpolation', 'Nội suy độ mặn theo ngày (cần EC theo ngày)', ec_dense > 0, 'Cần EC/độ mặn tổng hợp theo ngày.'),
        ('hourly_salinity_tide_sync', 'Đồng bộ độ mặn theo giờ với thủy triều', False, 'Không có chuỗi độ mặn/EC theo giờ trong bộ dữ liệu hiện có: các số EC dày là tổng hợp theo ngày.'),
        ('salinity_with_hydrology_same_year', 'Độ mặn theo ngày cùng năm với lưu lượng/mực nước Hull', ec_dense > 0 and n('HullQ_unique_hours_all_stations') > 0, 'Hiếm khi cùng có: EC dày chỉ từ 2021, lưu lượng Hull kết thúc 2018.'),
    ]
    return {'year': year, 'note': YEAR_NOTES.get(year), 'questions': [{'id': i, 'question': q, 'usable': bool(ok), 'rule': rule} for i, q, ok, rule in questions]}


def ec_detail(year):
    d = _ec_frame()
    d = d[d.year == year]
    if d.empty:
        return {'year': year, 'status': 'NO_DATA', 'reason': 'Không có EC/độ mặn trong bộ hợp nhất cho năm này.', 'rows': []}
    rows = []
    for (agg, src), g in d.groupby(['aggregation', 'source_id']):
        rows.append({'aggregation': agg, 'source_id': src, 'rows': int(len(g)), 'stations': int(g.station.nunique()), 'days': int(g.observation_date.nunique()),
                     'first': g.observation_date.min(), 'last': g.observation_date.max()})
    return {'year': year, 'status': 'OK', 'rows': sorted(rows, key=lambda x: (-x['rows'], x['aggregation'])), 'total_rows_note': 'Các kiểu tổng hợp khác nhau không đồng nghĩa; tổng dòng chỉ là số dòng lưu, không phải số mẫu độc lập.'}


def station_year(station_filter=None):
    """Observation counts by station and year for the unified EC set (station-days and rows kept apart)."""
    d = _ec_frame()
    if station_filter:
        d = d[d.station.str.contains(station_filter, case=False, regex=False)]
    g = d.groupby(['station', 'year']).agg(rows=('ec_mS_m', 'size'), days=('observation_date', 'nunique'), first=('observation_date', 'min'), last=('observation_date', 'max')).reset_index()
    return {'items': [{'station': r.station, 'year': int(r.year), 'rows': int(r.rows), 'days': int(r.days), 'first': r['first'], 'last': r['last']} for _, r in g.iterrows()][:4000]}


def coverage_months(year):
    c = _store_table('coverage_matrix_2016_2018_by_month.csv')
    c = c[c.month.str.startswith(str(year))]
    if c.empty:
        return {'year': year, 'status': 'NO_DATA', 'reason': 'Ma trận theo tháng chỉ có 2016–2018.', 'months': []}
    return {'year': year, 'status': 'OK', 'columns': [col for col in c.columns if col != 'month'], 'months': [{'month': r['month'], **{k: _nz(r[k]) for k in c.columns if k != 'month'}} for _, r in c.iterrows()],
            'note': 'Mỗi cột có đơn vị riêng (giờ-điểm, giờ, ngày-điểm); không cộng.'}


def catalog(kind_filter=None):
    if not CATALOG.is_file():
        raise hp._unavailable('Không có DATA_CATALOG.')
    d = pd.read_csv(CATALOG, encoding='utf-8-sig')
    keys = ['asset_id', 'kind', 'status', 'lifecycle', 'role', 'parameter', 'unit', 'temporal_resolution', 'aggregation_type', 'time_start', 'time_end', 'observation_row_count',
            'coordinate_status', 'redistribution_status', 'quality_flag']
    d = d[d.relative_path.str.contains('hydrology|oceanography|terrain|observations|tides|derived/ec', case=False, regex=True, na=False)] if kind_filter is None else d[d.kind == kind_filter]
    return {'items': [{k: _nz(r[k]) if isinstance(r[k], (int, float)) else (None if pd.isna(r[k]) else str(r[k])) for k in keys if k in d.columns} for _, r in d.iterrows()],
            'note': 'DATA_CATALOG: mỗi dòng là một đơn vị tài sản dữ liệu, không phải một bộ quan trắc độc lập.'}
