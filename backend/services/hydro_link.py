"""Integrated day/route view (WP-H5): what exists for a chosen day and route, layer by layer, with explicit NO_DATA states.

Read-only. It calls the existing strict-daily salinity service (anchors, support domain, interpolation status) exactly as the Observations
tab does, then adds the research layers from the private store: 2018 survey bed elevation, GTSM/FES tide conditions (daily summary), and Hull
upstream discharge. It never changes the DSS, never derives EC at a gate from bed or tide results, and never builds an hourly salinity series
from daily values: salinity here stays a daily aggregate, tide a daily summary.
"""
import datetime as dt

import numpy as np
import pandas as pd
from fastapi import HTTPException

from backend.services import hydro_coastal, hydro_private, hydro_propagation, spatial_simulation
from backend.services.workspace import WorkspaceError

OUTLET_POINT = {'CUA_TIEU': '16651', 'CUA_DAI': '16652'}
POLICIES = ('STRICT', 'RESEARCH')
LIMITS = [
    'Độ mặn ở đây là số tổng hợp theo ngày (đỉnh triều sáng/chiều hoặc max kỳ); không tạo chuỗi theo giờ để ghép với thủy triều.',
    'Cao trình đáy là khảo sát tháng 5/2018 (Hull, Hòn Dấu MSL); không phải cao trình đáy của ngày được chọn.',
    'GTSM là tái phân tích tại điểm ngoài khơi (không phải trạm tại cửa sông); không phải dự báo mực nước tại các neo trong sông.',
    'Không suy ra EC tại cống từ cao trình đáy hoặc kết quả truyền triều; cơ chế DSS hiện hành không đổi.',
    'Lưu lượng Hull chỉ đến hết năm 2018; các lớp không có dữ liệu ở ngày chọn được báo là không có dữ liệu.',
    'Số lớp có dữ liệu cùng một ngày là mô tả độ phủ, không phải điều kiện đủ để dựng mô hình.',
]


def _layer(status, reason=None, **data):
    return {'status': status, 'reason': reason, **data}


def dates(policy):
    if policy not in POLICIES:
        raise HTTPException(422, 'anchor_policy phải là STRICT hoặc RESEARCH.')
    d = spatial_simulation.simulation_daily_dates(None, policy, None)
    items = []
    for day in d['items']:
        items.append({'date': day, 'anchors': d['anchor_counts'].get(day, 0), 'stations_observed': d['observed_station_counts'].get(day, 0),
                      'gtsm_year': int(day[:4]) in hydro_coastal.YEARS, 'hull_year': int(day[:4]) in hydro_propagation.YEARS})
    return {'policy': policy, 'items': items, 'note': 'Ngày có số liệu độ mặn tổng hợp theo ngày trong bộ EC hợp nhất; số neo phụ thuộc chính sách neo.'}


def _salinity_layers(frame, route):
    r = next((x for x in frame['routes'] if x['route_id'] == route), None)
    anchors = r['anchors'] if r else []
    segs = [s['properties'] for s in frame['strict_segments'] if route in (s['properties'].get('route_ids') or [])]
    by_status = {}
    for p in segs:
        ev = (p.get('route_evaluations') or {}).get(route, {})
        by_status[ev.get('status', p.get('status'))] = by_status.get(ev.get('status', p.get('status')), 0) + 1
    obs = frame['daily_station_observations']
    ec = _layer('OK' if obs else 'NO_DATA', None if obs else 'Không có quan trắc EC/độ mặn tổng hợp theo ngày cho ngày này.',
                n_stations_observed=len(obs), observation_type=frame['observation_type'], label_rule=frame['label_rule'],
                stations=[{'station': o['station'], 'ec_mS_m': round(o['ec_mS_m'], 1) if o['ec_mS_m'] is not None else None, 'aggregations': o.get('aggregations'),
                           'observation_time_local': o.get('observation_time_local'), 'source_ids': o.get('source_ids'), 'multi_value_day': o.get('multi_value_day')} for o in obs],
                unit='mS/m', note='Số tổng hợp theo ngày; không phải chuỗi theo giờ.')
    anchor_layer = _layer('OK' if anchors else 'NO_DATA',
                          None if anchors else f'Không có neo hợp lệ trên tuyến theo chính sách {frame["anchor_policy"]} (cần ít nhất hai neo trên tuyến để nội suy).',
                          policy=frame['anchor_policy'], policy_label=frame['policy_label'], layer_fully_verified=frame['layer_fully_verified'], n_anchors=len(anchors),
                          anchors=[{'station': a['station'], 'chainage_km': round(a['chainage_km'], 2), 'ec_mS_m': round(a['ec_mS_m'], 1), 'coordinate_quality': a.get('coordinate_quality'),
                                    'policy_tier': a.get('policy_tier'), 'snap_offset_km': a.get('snap_offset_km'), 'route_membership': a.get('route_membership'),
                                    'aggregations': a.get('aggregations'), 'observation_time_local': a.get('observation_time_local'), 'converted_from_g_l': a.get('converted_from_g_l'),
                                    'lon_lat': a.get('coordinate')} for a in anchors],
                          anchor_spacing_km=[round(x, 1) for x in (r or {}).get('anchor_spacing_km', [])], max_anchor_spacing_km=frame['max_anchor_spacing_km'])
    domain = (r or {}).get('anchor_domain_km')
    support = _layer('OK' if domain else 'NO_DATA', None if domain else 'Không có miền hỗ trợ nội suy: thiếu neo.', domain_km=domain, route_status=(r or {}).get('status'),
                     segments_by_status=by_status, method=frame['interpolation_method'], method_status=frame['interpolation_method_status'],
                     outside_domain_rule='Ngoài miền neo hoặc giữa hai neo cách quá giới hạn: không có giá trị (không ngoại suy).')
    return ec, anchor_layer, support


def _bed_layer(route, domain):
    try:
        lo, hi = (domain[0], domain[1]) if domain else (None, None)
        prof = hydro_private.riverbed_profile(route, 'hull', lo, hi)
    except HTTPException as exc:
        return _layer('NO_DATA', exc.detail.get('message') if isinstance(exc.detail, dict) else str(exc.detail))
    with_data = [b for b in prof['bins'] if b['points'] > 0]
    if not with_data:
        return _layer('NO_DATA', 'Không có điểm khảo sát trong khoảng chainage này.')
    return _layer('OK', None, survey='Hull single-beam, tháng 5/2018 (không phải cao trình đáy của ngày chọn)', datum=prof['source']['datum'], unit='m', range_km=[prof['range']['from_km'], prof['range']['to_km']],
                  bounded_by_support_domain=bool(domain), n_bins=len(with_data), z_median_min=min(b['z_median'] for b in with_data), z_median_max=max(b['z_median'] for b in with_data),
                  z_min_overall=min(b['z_min'] for b in with_data), bins_branch_ambiguity_risk=prof['summary']['bins_branch_ambiguity_risk'],
                  bins_low_density=prof['summary']['bins_low_density'], warnings=prof['warnings'][:3],
                  note='Thống kê dọc tuyến, không phải mặt cắt ngang; không dùng để suy ra EC tại cống.')


FES_STATION = {'CUA_TIEU': 'FES_CUA_TIEU', 'CUA_DAI': 'FES_CUA_DAI'}


def _fes_local_day(route, day):
    """FES2022b astronomical tide range for one LOCAL (UTC+7) day. The source file states its +07:00 offset explicitly, so the
    conversion is exact. Spring/neap class uses the 80 % / 20 % quantiles of that year's daily ranges."""
    try:
        f = hydro_coastal._fes()[FES_STATION[route]]
    except (HTTPException, KeyError):
        return None
    loc = f.copy(); loc.index = loc.index + pd.Timedelta(hours=7)
    g = loc[loc.index.year == int(day[:4])].dropna()
    if g.empty:
        return None
    daily = g.groupby(g.index.date).agg(lambda x: float(x.max() - x.min()) if x.count() >= 20 else np.nan).dropna()
    key = dt.date.fromisoformat(day)
    if key not in daily.index:
        return None
    v = float(daily[key])
    cls = 'TRIEU_CUONG (20 % cao nhất)' if v >= daily.quantile(0.8) else 'TRIEU_KEM (20 % thấp nhất)' if v <= daily.quantile(0.2) else 'TRUNG_GIAN'
    return {'range_m': round(v, 3), 'class': cls, 'year_spring_mean_m': round(float(daily[daily >= daily.quantile(0.8)].mean()), 3), 'year_neap_mean_m': round(float(daily[daily <= daily.quantile(0.2)].mean()), 3)}


def _tide_layer(route, day):
    year = int(day[:4])
    point = OUTLET_POINT[route]
    gtsm_reason = None
    if year in hydro_coastal.YEARS:
        try:
            d = hydro_coastal.daily(point, year)
            item = next((i for i in d['items'] if i['date'] == day), None)
            if item is not None and item['tide_range_m'] is not None:
                return _layer('OK', None, source='GTSM v3 (mô hình tái phân tích)', point=point, point_note='Điểm đại diện ngoài khơi, không phải trạm tại cửa sông', time_basis='UTC (ngày UTC)',
                              tide_range_m=item['tide_range_m'], twl_range_m=item['twl_range_m'], surge_mean_m=item['surge_mean_m'], fes_range_m=item['fes_range_m'],
                              spring_neap_class=item['class'] or 'TRUNG_GIAN', year_spring_mean_m=d['summary']['spring_top20_mean_m'], year_neap_mean_m=d['summary']['neap_bottom20_mean_m'],
                              note='Tóm tắt theo ngày của mô hình tái phân tích; không phải quan trắc và không phải dự báo.')
            gtsm_reason = 'Ngày này thiếu dữ liệu GTSM (tháng không có trong kho hoặc dưới 20 giờ).'
        except HTTPException as exc:
            gtsm_reason = exc.detail.get('message') if isinstance(exc.detail, dict) else str(exc.detail)
    else:
        gtsm_reason = f'GTSM chỉ có 2016, 2018, 2021–2024; năm {year} không có và không được điền.'
    fes = _fes_local_day(route, day)
    if fes is None:
        return _layer('NO_DATA', gtsm_reason + ' FES2022b cũng không có ngày này.', point=point)
    return _layer('OK', None, source='FES2022b (triều thiên văn của mô hình; không có nước dâng khí tượng)', point=FES_STATION[route], point_note='Điểm lưới FES gần cửa sông, mô hình khác và vị trí khác GTSM; không phải quan trắc',
                  time_basis='ngày địa phương UTC+7 (nguồn FES ghi rõ +07:00)', tide_range_m=fes['range_m'], twl_range_m=None, surge_mean_m=None, fes_range_m=fes['range_m'], spring_neap_class=fes['class'],
                  year_spring_mean_m=fes['year_spring_mean_m'], year_neap_mean_m=fes['year_neap_mean_m'], gtsm_status=f'GTSM không có: {gtsm_reason}',
                  note='Chỉ là điều kiện triều thiên văn của ngày; không phải mực nước đo và không thay thế quan trắc triều tại cống.')


def _discharge_layer(day):
    year = int(day[:4])
    if year not in hydro_propagation.YEARS:
        return _layer('NO_DATA', 'Lưu lượng giờ Hull chỉ có đến 2018 trong lớp này; năm đã chọn không có. Nguồn thủy văn tháng của mô hình dự báo không được ghép vào đây.')
    try:
        q = hydro_propagation._q(hydro_propagation._token())
    except HTTPException as exc:
        return _layer('NO_DATA', exc.detail.get('message') if isinstance(exc.detail, dict) else str(exc.detail))
    s = q['TanChau'].dropna()
    s = s[(s.index >= pd.Timestamp(day)) & (s.index < pd.Timestamp(day) + pd.Timedelta(days=1))]
    if len(s) < 20:
        return _layer('NO_DATA', 'Ngày này thiếu lưu lượng Tân Châu (dưới 20 giờ).')
    return _layer('OK', None, station='Tân Châu', mean_m3s=round(float(s.mean()), 1), min_m3s=round(float(s.min()), 1), max_m3s=round(float(s.max()), 1), hours=int(len(s)), negative_hours=int((s < 0).sum()),
                  note='Dấu âm theo giờ không được diễn giải là dòng ngược; đồng hồ Hull chưa được tài liệu xác nhận múi giờ.')


def day(date, route, policy):
    if route not in OUTLET_POINT:
        raise HTTPException(404, 'Tuyến chỉ là CUA_TIEU hoặc CUA_DAI.')
    if policy not in POLICIES:
        raise HTTPException(422, 'anchor_policy phải là STRICT hoặc RESEARCH.')
    try:
        dt.date.fromisoformat(date)
    except ValueError:
        raise HTTPException(422, 'Ngày không hợp lệ.') from None
    try:
        frame = spatial_simulation.simulation_daily_frame(date, anchor_policy=policy)
    except WorkspaceError as exc:
        raise HTTPException(exc.status_code, exc.detail) from exc
    ec, anchors, support = _salinity_layers(frame, route)
    domain = support.get('domain_km')
    layers = {'ec_observed': ec, 'anchors': anchors, 'support_domain': support, 'bed_2018': _bed_layer(route, domain), 'tide': _tide_layer(route, date), 'upstream_discharge': _discharge_layer(date)}
    present = [k for k, v in layers.items() if v['status'] == 'OK']
    return {'date': date, 'route': route, 'policy': policy, 'layers': layers,
            'concurrency': {'layers_total': len(layers), 'layers_with_data': len(present), 'with_data': present, 'without_data': [k for k in layers if k not in present],
                            'note': 'Mô tả độ phủ cùng ngày. Không yêu cầu mọi lớp phải có dữ liệu; lớp thiếu hiển thị là không có dữ liệu.'},
            'limitations': LIMITS, 'dss': 'không thay đổi', 'tier': frame.get('tier'), 'gate_decision_eligible': frame.get('gate_decision_eligible')}


def withhold(view):
    """The linked day view for anonymous callers: salinity values and anchors from restricted bulletins are removed."""
    layers = dict(view['layers'])
    for name, rows_key in (('ec_observed', 'stations'), ('anchors', 'anchors')):
        layer = layers[name]
        if layer.get(rows_key):
            layers[name] = dict(layer, **{rows_key: [dict(r, ec_mS_m=None) for r in layer[rows_key]]},
                                value_withheld=True, reason='Giá trị từ bản tin chưa có quyền công bố.')
    return dict(view, layers=layers, values_withheld=True)
