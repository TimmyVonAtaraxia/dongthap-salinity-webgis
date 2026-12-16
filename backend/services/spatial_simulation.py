"""Read-only Tier 2 river-axis scenarios, separate from verified core evidence.

The axis, estuary boundary, hydraulic links and flow factors are illustrative
simulation assumptions. No result is written to observations or gate policies.
"""
from bisect import bisect_right
import csv
from datetime import date
import hashlib
from functools import lru_cache
import json
import math
import os
from pathlib import Path

from backend.paths import DATA_ROOT
from backend.repositories import workspace as store
from backend.services.spatial_inputs import monthly_inputs, cache_metadata
from backend.services.workspace import WorkspaceError, load_bundle
from backend.domain.river_interpolation import (MY_THUAN_KM, MY_THUAN_COORDINATE,
    THREE_STATION_MODE, TWO_STATION_MODE, interpolate_anchors)
from backend.domain import daily_anchors

ROOT = DATA_ROOT
CORRIDOR_PATH = ROOT / 'data/spatial/river_network/tien_river_corridor.geojson'
GATE_CATALOG = ROOT / 'data/raw/supplied/salinity_gate_compilation/03_sluice_gates_190_and_27_verified_gis.csv'
ESTUARY_CONFIG_PATH = ROOT / 'data/models/estuary_boundary_v2.json'
DAILY_EC_PATH = ROOT / 'data/derived/ec_unified_20261129/ec_unified.csv'
STRICT_CONFIG_PATH = ROOT / 'config/spatial_daily_strict.json'
DAILY_SOURCES = ('CSV', 'POSTGRES_ACCEPTANCE')
METHODOLOGY = 'Piecewise 3-Station River-Axis Linear Interpolation & Empirical EC-Salinity Conversion (0.0064 g/L per mS/m)'
# Axis anchors are orthogonal feet on the cached OSM centerline, not bank pins.
# Keep the station features themselves at their original catalog coordinates.
TAN_CHAU = [105.23607136, 10.80589425]
MY_THO = [106.35984003, 10.34514228]
ESTUARY = [106.7503834, 10.2635303]
GATE_ADVISORIES = {
    'OPEN_INTAKE': ('ADVISORY_SAFE_INTAKE', '#10b981',
                    'EC mô phỏng dưới ngưỡng lấy nước của kịch bản'),
    'CAUTION_TRANSITION': ('ADVISORY_CHECK_ONSITE', '#f59e0b',
                           'EC mô phỏng trong khoảng chuyển tiếp · Cần đo tại cống'),
    'CLOSED_SALINITY_BARRIER': ('ADVISORY_HIGH_SALINITY_RISK', '#ef4444',
                              'EC mô phỏng đạt hoặc vượt ngưỡng ngừng lấy của kịch bản'),
}


def _metadata():
    return dict(simulation_layer=True, methodology=METHODOLOGY,
                tier=2, gate_decision_eligible=False, actuator_command=None)


def _nonnegative(value, label):
    if isinstance(value, bool):
        raise ValueError(f'{label} must be a finite nonnegative number.')
    value = float(value)
    if not math.isfinite(value) or value < 0:
        raise ValueError(f'{label} must be a finite nonnegative number.')
    return value


def ec_to_salinity_g_l(ec_ms_m: float) -> float:
    """Empirical estimate only; EC is mS/m and the result is g/L."""
    return round(0.0064 * _nonnegative(ec_ms_m, 'EC'), 3)


def gate_state(ec_ms_m, open_below_ec_ms_m=120.0, close_at_or_above_ec_ms_m=150.0):
    ec = _nonnegative(ec_ms_m, 'EC')
    opening = _nonnegative(open_below_ec_ms_m, 'Opening threshold')
    closing = _nonnegative(close_at_or_above_ec_ms_m, 'Closing threshold')
    if opening >= closing:
        raise ValueError('Opening threshold must be less than closing threshold.')
    if ec < opening:
        return 'OPEN_INTAKE'
    if ec >= closing:
        return 'CLOSED_SALINITY_BARRIER'
    return 'CAUTION_TRANSITION'


def _read_corridor():
    try:
        data = json.loads(CORRIDOR_PATH.read_text(encoding='utf-8-sig'))
        main = next(f for f in data['features'] if f['properties']['id'] == 'TIEN_MAIN')
        coordinates = main['geometry']['coordinates']
        if (data['type'] != 'FeatureCollection' or main['geometry']['type'] != 'LineString'
                or len(coordinates) < 3 or MY_THO not in coordinates[1:-1]
                or coordinates[0] != TAN_CHAU or coordinates[-1] != ESTUARY
                or not all(_point(dict(type='Point', coordinates=p)) for p in coordinates)
                or any(a == b for a, b in zip(coordinates, coordinates[1:]))):
            raise ValueError('Invalid simulation corridor.')
        return data, coordinates
    except (OSError, ValueError, KeyError, TypeError, StopIteration) as exc:
        raise WorkspaceError(503, 'Simulation corridor unavailable or invalid.') from exc


def _point(geometry):
    if not isinstance(geometry, dict) or geometry.get('type') != 'Point':
        return None
    coords = geometry.get('coordinates')
    if not isinstance(coords, (list, tuple)) or len(coords) != 2:
        return None
    if any(isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x) for x in coords):
        return None
    return list(coords) if -180 <= coords[0] <= 180 and -90 <= coords[1] <= 90 else None


def _distance_km(a, b):
    lon1, lat1, lon2, lat2 = map(math.radians, [*a, *b])
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 6371.0088 * 2 * math.asin(min(1, math.sqrt(h)))


class RiverAxis:
    """Geodesic vertex distances rescaled separately to fixed 0/125/175 anchors."""
    def __init__(self, coordinates):
        self.coordinates = coordinates
        distances = [0.0]
        for a, b in zip(coordinates, coordinates[1:]):
            distances.append(distances[-1] + _distance_km(a, b))
        pivot = distances[coordinates.index(MY_THO)]
        self.chainages = [d / pivot * 125 if d <= pivot else
                          125 + (d - pivot) / (distances[-1] - pivot) * 50 for d in distances]

    def coordinate(self, chainage):
        i = min(len(self.chainages) - 2, max(0, bisect_right(self.chainages, chainage) - 1))
        t = (chainage - self.chainages[i]) / (self.chainages[i + 1] - self.chainages[i])
        a, b = self.coordinates[i:i + 2]
        return [round(a[j] + t * (b[j] - a[j]), 8) for j in range(2)]

    def section(self, start, end):
        return [self.coordinate(start)] + [p for x, p in zip(self.chainages, self.coordinates)
                                         if start < x < end] + [self.coordinate(end)]

    def project(self, coordinate):
        # Local equirectangular projection; suitable for this small regional axis.
        scale_x = 111.195 * math.cos(math.radians(coordinate[1]))
        scale_y = 111.195
        best = None
        for i, (a, b) in enumerate(zip(self.coordinates, self.coordinates[1:])):
            ax, ay = (a[0] - coordinate[0]) * scale_x, (a[1] - coordinate[1]) * scale_y
            dx, dy = (b[0] - a[0]) * scale_x, (b[1] - a[1]) * scale_y
            t = max(0, min(1, -(ax * dx + ay * dy) / (dx * dx + dy * dy)))
            distance = math.hypot(ax + t * dx, ay + t * dy)
            chainage = self.chainages[i] + t * (self.chainages[i + 1] - self.chainages[i])
            if best is None or distance < best[0]:
                best = (distance, chainage)
        distance, chainage = best
        return dict(chainage_km=round(chainage, 6), distance_to_axis_km=round(distance, 3),
                    projected_coordinate=self.coordinate(chainage),
                    projection_method='NEAREST_MAIN_AXIS_SEGMENT',
                    hydrological_link_validated=False)


def _catalog_gates(bundle, corridor):
    """Merge only actual supplied coordinates; never create missing gate locations."""
    merged = {}
    try:
        with GATE_CATALOG.open(encoding='utf-8-sig', newline='') as stream:
            for row_number, row in enumerate(csv.DictReader(stream), 2):
                if row['is_verified_27_headworks'].lower() != 'true':
                    continue
                geometry = dict(type='Point', coordinates=[float(row['lon_wgs84']), float(row['lat_wgs84'])])
                if not _point(geometry):
                    raise ValueError('Invalid catalog gate coordinate.')
                merged[row['gate_code']] = dict(
                    gate_code=row['gate_code'], gate_name=row['gate_name'], geometry=geometry,
                    layer_type='SIMULATION_GIS_GATE', location_status=row['location_status'],
                    coordinate_source='LOCAL_GIS_CATALOG',
                    source_locator=f'{GATE_CATALOG.relative_to(ROOT).as_posix()}:row {row_number}',
                    source_reference=row['legal_source_url'], catalog_verification_claim=True,
                    operating_policy_status='SIMULATED_GLOBAL_THRESHOLDS',
                )
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise WorkspaceError(503, 'Simulation GIS gate catalog unavailable or invalid.') from exc
    missing_coordinates = []
    for row in bundle['gates']:
        if _point(row.get('geometry')):
            merged[row['gate_code']] = dict(merged.get(row['gate_code'], {}), **row,
                                           coordinate_source='WORKSPACE', layer_type='WORKSPACE_GIS_GATE')
        elif row['gate_code'] not in merged:
            missing_coordinates.append(row['gate_code'])
    database_count = None
    if bundle['storage_mode'] == 'postgres':
        rows = store.database_gates()['items']
        database_count = len(rows)
        for row in rows:
            if _point(row.get('geometry')):
                merged[row['gate_code']] = dict(merged.get(row['gate_code'], {}), **row,
                                               coordinate_source='POSTGRESQL', layer_type='DATABASE_GIS_GATE')
            elif row['gate_code'] not in merged:
                missing_coordinates.append(row['gate_code'])
    links = {}
    for feature in corridor['features']:
        props = feature['properties']
        if props.get('gate_code'):
            links.setdefault(props['gate_code'], []).append(props['id'])
    river_links, link_file = _gate_links()
    reconciliation = _gate_crosswalk()
    gates, placeholders = [], []
    for code, row in sorted(merged.items()):
        link = river_links.get(code)
        # Placeholder coordinates stay out of the map layer; the gate record itself is untouched.
        if link and link['map_coordinate_status'] == 'PLACEHOLDER':
            placeholders.append(code)
            continue
        gates.append(dict(row, coordinates=row['geometry']['coordinates'], canal_ids=links.get(code, []),
                          gate_link_status=link['link_status'] if link else 'MISSING',
                          gate_measured_side=link['measured_side'] if link else 'UNKNOWN',
                          gate_link_route_id=(link or {}).get('route_id') or None,
                          map_coordinate_status=link['map_coordinate_status'] if link else 'UNREVIEWED',
                          reconciliation=reconciliation.get(code, dict(status='NONE', proposed_counterpart=None,
                                                                         pairs=[])),
                          **_metadata()))
    return gates, dict(database_gate_count=database_count,
                       excluded_gate_codes_without_coordinates=sorted(set(missing_coordinates)),
                       excluded_placeholder_gate_codes=sorted(placeholders),
                       gate_link_file=link_file, gate_count=len(gates),
                       catalog_source=GATE_CATALOG.relative_to(ROOT).as_posix())


def simulation_corridor():
    corridor, _ = _read_corridor()
    bundle = load_bundle()
    gates, catalog = _catalog_gates(bundle, corridor)
    return dict(corridor=corridor, gates=gates, catalog=catalog,
                storage_mode=bundle['storage_mode'], **_metadata())


def simulation_timeline():
    items = list(monthly_inputs().values())
    return dict(items=items, total=len(items), start_month=items[0]['year_month'],
                end_month=items[-1]['year_month'], **cache_metadata(), **_metadata())


def _month(year_month):
    if (not isinstance(year_month, str) or len(year_month) != 7 or year_month[4] != '-'
            or not year_month[:4].isdigit() or not year_month[5:].isdigit()
            or not 1 <= int(year_month[5:]) <= 12 or year_month[:4] == '0000'):
        raise WorkspaceError(422, 'year_month must be YYYY-MM with a valid calendar month.')
    result = monthly_inputs().get(year_month)
    if result is None:
        raise WorkspaceError(404, 'No simulation inputs for this month.')
    return result


@lru_cache(maxsize=4)
def _read_estuary_config(path, size, mtime):
    try:
        model = json.loads(path.read_text(encoding='utf-8'))
        for key in ('dry_factor', 'wet_factor', 'upstream_gradient_factor', 'cap_ec_mS_m'):
            _nonnegative(model[key], key)
        if model['chainage_km'] != 175 or not set(model['dry_months']) <= set(range(1, 13)):
            raise ValueError('Invalid boundary position or season')
    except (OSError, KeyError, TypeError, ValueError) as exc:
        raise WorkspaceError(503, 'Estuary boundary v2 is unavailable.') from exc
    return model


def estuary_config():
    try:
        attributes = ESTUARY_CONFIG_PATH.stat()
    except OSError as exc:
        raise WorkspaceError(503, 'Estuary boundary v2 is unavailable.') from exc
    return _read_estuary_config(ESTUARY_CONFIG_PATH, attributes.st_size, attributes.st_mtime_ns)


def _anchors(month, model=None):
    model = estuary_config() if model is None else model
    upstream = month['tan_chau_ec_mS_m']
    downstream = month['my_tho_ec_mS_m']
    dry = int(month['year_month'][5:]) in model['dry_months']
    amplification = model['dry_factor'] if dry else model['wet_factor']
    gradient = max(0, downstream - upstream) * model['upstream_gradient_factor']
    estuary = min(model['cap_ec_mS_m'], downstream * amplification + gradient)
    anchors = [(0.0, upstream)]
    middle = month.get('my_thuan_ec_mS_m')
    if middle is not None:
        anchors.append((MY_THUAN_KM, _nonnegative(middle, 'My Thuan EC')))
    elif month['year_month'] >= '2024-01':
        raise WorkspaceError(503, 'Forecast months require all three station anchors.')
    return anchors + [(125.0, downstream), (175.0, estuary)], dry, amplification


def _idw(chainage, anchors):
    # Retained private name for existing integrations; the method is now linear.
    return interpolate_anchors(chainage, anchors)


def _segments(month, axis, threshold, anchors=None, dry=None):
    if anchors is None:
        anchors, dry, _ = _anchors(month)
    result = []
    for index in range(35):
        start, end = index * 5.0, (index + 1) * 5.0
        ec = round(_idw((start + end) / 2, anchors), 6)
        intrusion = dry and ec >= threshold
        factor = (0.2 + 0.6 * min(ec / max(threshold, 1), 1) if intrusion else
                  1.5 - 0.8 * min(ec / max(threshold, 1), 1))
        result.append(dict(type='Feature', id=f'TIEN_SEG_{index + 1:02d}',
                           geometry=dict(type='LineString', coordinates=axis.section(start, end)),
                           properties=dict(segment_id=f'TIEN_SEG_{index + 1:02d}',
                               chainage_start_km=start, chainage_end_km=end,
                               chainage_km=(start + end) / 2, ec_mS_m=round(ec, 6),
                               start_ec_mS_m=round(_idw(start, anchors), 6),
                               end_ec_mS_m=round(_idw(end, anchors), 6),
                               ec_stops=[dict(fraction=(x-start)/(end-start), ec_mS_m=_idw(x, anchors))
                                   for x in [start] + [a for a, _ in anchors if start < a < end] + [end]],
                               interpolation_mode=month.get('interpolation_mode'),
                               salinity_g_l=ec_to_salinity_g_l(ec),
                               flow_direction='UPSTREAM_SALINE_INTRUSION' if intrusion else 'DOWNSTREAM_FRESHWATER',
                               flow_velocity_factor=round(max(0.2, min(1.5, factor)), 3),
                               flow_basis='ILLUSTRATIVE_SEASON_AND_EC_PROXY', **_metadata())))
    return result


def interpolate_river_profile(year_month: str, threshold_ec_ms_m: float = 150.0):
    threshold = _nonnegative(threshold_ec_ms_m, 'EC threshold')
    month = _month(year_month)
    _, coordinates = _read_corridor()
    return _segments(month, RiverAxis(coordinates), threshold)


def _isohalines(anchors, axis):
    boundaries = []
    for salinity in (1.0, 4.0):
        threshold = salinity / 0.0064
        roots = []
        for (a, ea), (b, eb) in zip(anchors, anchors[1:]):
            if ea == threshold:
                roots.append(a)
            if (ea - threshold) * (eb - threshold) < 0:
                low, high = a, b
                for _ in range(45):
                    middle = (low + high) / 2
                    if (_idw(middle, anchors) - threshold) * (ea - threshold) > 0:
                        low = middle
                    else:
                        high = middle
                roots.append((low + high) / 2)
            if eb == threshold:
                roots.append(b)
        crossings = [dict(chainage_km=round(x, 6), coordinate=axis.coordinate(x)) for x in sorted(set(roots))]
        if anchors[-1][1] < threshold:
            status, front = 'NOT_REACHED_AT_ESTUARY', None
        elif roots:
            status, front = 'WITHIN_CORRIDOR', max(roots)
        else:
            status, front = 'ENTIRE_CORRIDOR_ABOVE_THRESHOLD', 0.0
        boundaries.append(dict(salinity_g_l=salinity, threshold_ec_mS_m=threshold, status=status,
                               coordinate=axis.coordinate(front) if front is not None else None,
                               chainage_km=round(front, 6) if front is not None else None,
                               intrusion_distance_km=round(175 - front, 6) if front is not None else 0.0,
                               crossings=crossings, **_metadata()))
    return boundaries


NO_ESTIMATE_COLOR = '#94a3b8'
GATE_REASON_TEXT = {
    'GATE_LINK_MISSING': 'Chưa có hồ sơ liên kết cống – sông.',
    'GATE_LINK_NOT_VERIFIED': 'Liên kết cống – sông chưa được duyệt (PENDING); không gán EC sông cho cống.',
    'MEASURED_SIDE_UNKNOWN': 'Chưa rõ phía đo (phía sông hay nội đồng) của cống.',
    'MEASURED_SIDE_NOT_RIVER': 'Cống được ghi là phía nội đồng; EC nội suy trên sông không áp dụng.',
    'NOT_ON_MONTHLY_AXIS': 'Liên kết đã duyệt nhưng chưa được xác nhận nằm trên trục sơ đồ của bản đồ tháng.',
    'GATE_ROUTE_POSITION_MISSING': 'Liên kết đã duyệt nhưng thiếu tuyến hoặc km trên tuyến.',
    'OUTSIDE_ANCHOR_DOMAIN': 'Cống nằm ngoài đoạn giữa hai neo đo cùng ngày trên tuyến.',
    'INSUFFICIENT_ANCHORS': 'Tuyến của cống có ít hơn hai neo đo trong ngày.',
    'INSUFFICIENT_SPATIAL_SUPPORT': 'Hai neo kề cống cách nhau quá giới hạn khoảng cách neo; không tạo EC.',
    'PARALLEL_CHANNEL_NOT_CONNECTED': 'Cống nằm trên nhánh khác của cù lao so với neo kề; không nội suy qua hai nhánh.',
}
MONTHLY_LABELS = {
    'MONTHLY_CONTEXT': 'Bản đồ tháng là bối cảnh: nội suy tuyến tính theo trục sơ đồ giữa các neo tháng; '
                       'tách riêng khỏi lớp quan trắc ngày.',
    'MODEL_ESTIMATE_FROM_2024': 'Ba neo Tân Châu, Mỹ Thuận, Mỹ Tho là ước tính mô hình từ 2024, không phải quan trắc.',
    'ESTUARY_BOUNDARY_IS_MODEL': 'Biên cửa sông km 175 là mô hình (ngoại suy có tham số, hiệu chuẩn thử 6 cặp max kỳ ODM), '
                                 'không phải số đo.',
}
POLICY_LABELS = {
    'STRICT': 'STRICT · chỉ neo có tọa độ VERIFIED, liên kết sông VERIFIED và đã được chủ dự án duyệt',
    'RESEARCH': 'RESEARCH · gồm cả neo tọa độ APPROXIMATE đã được duyệt; lớp nghiên cứu, không phải lớp đã xác minh '
                'đầy đủ và không thay số đo hiện trường',
}


def _no_estimate(gate, reason, **extra):
    return dict(gate, **extra, simulated_outside_ec_mS_m=None, simulated_outside_salinity_g_l=None,
                simulated_gate_state=None, state_color='unknown', ec_status='NO_ESTIMATE', ec_status_reason=reason,
                ec_status_reason_vi=GATE_REASON_TEXT.get(reason, reason), advisory_code='NO_ESTIMATE',
                advisory_color=NO_ESTIMATE_COLOR, advisory_label='Chưa có ước tính',
                human_in_the_loop_Required=True, human_in_the_loop_required=True, canal_particle_intake_enabled=False)


def _with_estimate(gate, ec, status, open_below_ec, close_above_ec, **extra):
    # The exposed EC and state use the same precision at threshold boundaries.
    ec = round(ec, 6)
    state = gate_state(ec, open_below_ec, close_above_ec)
    advisory_code, advisory_color, advisory_label = GATE_ADVISORIES[state]
    colors = dict(OPEN_INTAKE='green', CAUTION_TRANSITION='amber', CLOSED_SALINITY_BARRIER='red')
    return dict(gate, **extra, simulated_outside_ec_mS_m=ec, simulated_outside_salinity_g_l=ec_to_salinity_g_l(ec),
                simulated_gate_state=state, state_color=colors[state], ec_status=status, ec_status_reason=None,
                ec_status_reason_vi=None, advisory_code=advisory_code, advisory_color=advisory_color,
                advisory_label=advisory_label, human_in_the_loop_Required=True, human_in_the_loop_required=True,
                canal_particle_intake_enabled=False)


def _gate_link_block(link):
    """Reason code why a gate cannot take river EC, or None when the link allows it."""
    if link is None:
        return 'GATE_LINK_MISSING'
    if link['link_status'] != 'VERIFIED':
        return 'GATE_LINK_NOT_VERIFIED'
    if link['measured_side'] != 'RIVER':
        return 'MEASURED_SIDE_UNKNOWN' if link['measured_side'] in ('', 'UNKNOWN') else 'MEASURED_SIDE_NOT_RIVER'
    return None


def _context_labels(year_month):
    codes = ['MONTHLY_CONTEXT'] + (['MODEL_ESTIMATE_FROM_2024'] if year_month >= '2024-01' else []) + \
        ['ESTUARY_BOUNDARY_IS_MODEL']
    return [dict(code=code, text=MONTHLY_LABELS[code]) for code in codes]


def simulation_frame(year_month, open_below_ec=120.0, close_above_ec=150.0):
    return _simulation_frame(year_month, open_below_ec, close_above_ec)


def _validate_thresholds(open_below_ec, close_above_ec):
    try:
        gate_state(0, open_below_ec, close_above_ec)
    except (ValueError, TypeError, OverflowError) as exc:
        raise WorkspaceError(422, str(exc)) from exc


def _simulation_frame(year_month, open_below_ec, close_above_ec):
    _validate_thresholds(open_below_ec, close_above_ec)
    month = _month(year_month)
    corridor, coordinates = _read_corridor()
    axis = RiverAxis(coordinates)
    model = estuary_config()
    anchors, dry, amplification = _anchors(month, model)
    bundle = load_bundle()
    catalog_gates, catalog = _catalog_gates(bundle, corridor)
    river_links, _ = _gate_links()
    gates = []
    for gate in catalog_gates:
        projection = axis.project(gate['coordinates'])
        link = river_links.get(gate['gate_code'])
        reason = _gate_link_block(link)
        if reason is None and link['monthly_axis_eligible'] != 'TRUE':
            reason = 'NOT_ON_MONTHLY_AXIS'
        if reason:
            gates.append(_no_estimate(gate, reason, **projection, interpolation_mode=month.get('interpolation_mode')))
            continue
        ec = _idw(projection['chainage_km'], anchors)
        gates.append(_with_estimate(gate, ec, 'MONTHLY_CONTEXT_ESTIMATE', open_below_ec, close_above_ec,
                                    **projection, interpolation_mode=month.get('interpolation_mode')))
    return dict(year_month=year_month, inputs=month, mode='MONTHLY_CONTEXT',
                context_labels=_context_labels(year_month),
                interpolation_mode=month.get('interpolation_mode'),
                interpolation_fallback_reason=month.get('interpolation_fallback_reason'),
                river_segments=_segments(month, axis, close_above_ec, anchors, dry),
                gates=gates, catalog=catalog, isohaline_boundaries=_isohalines(anchors, axis),
                wind=month['wind'], thresholds=dict(open_below_ec_ms_m=open_below_ec,
                    close_at_or_above_ec_ms_m=close_above_ec),
                boundary_conditions=[dict(chainage_km=x, coordinate=axis.coordinate(x), ec_mS_m=round(ec, 6),
                    salinity_g_l=ec_to_salinity_g_l(ec),
                    basis='SIMULATED_ESTUARY_BOUNDARY' if x == 175 else 'MONTHLY_STATION_INPUT',
                    source_id='estuary_boundary_v2' if x == 175 else 'monthly_station_input')
                    for x, ec in anchors],
                assumptions=dict(idw_power=None, interpolation_neighbors='ADJACENT_STATION_ANCHORS',
                    interpolation_method='PIECEWISE_LINEAR', my_thuan_chainage_km=MY_THUAN_KM,
                    station_chainage_anchors_km=[x for x, _ in anchors if x <= 125],
                    chainage_anchors_km=[x for x, _ in anchors if x != MY_THUAN_KM], segment_count=35, dry_season=dry,
                    estuary_amplification=amplification,
                    estuary_formula='min(cap, my_tho_ec * amplification + max(0, my_tho_ec - tan_chau_ec) * gradient)',
                    estuary_calibration_status='CALIBRATED_VAM_KENH_V2',
                    estuary_boundary_version=model['version'], estuary_fit_pairs=model['n_pairs'],
                    estuary_fit_wet_pairs=model['n_wet_pairs'],
                    estuary_calibration_source=model['calibration_source'],
                    estuary_boundary_applied=True,
                    geometry_status='REPRESENTATIVE_SCHEMATIC', flow_is_measured=False,
                    salinity_conversion_basis='EMPIRICAL_ESTIMATE_UNKNOWN_EC_TEMPERATURE_BASIS'),
                **cache_metadata(), **_metadata())


# ---------------- strict daily observation layer (WP D) ----------------
def _resolve(path):
    path = Path(path)
    return path if path.is_absolute() else ROOT / path


def strict_config():
    try:
        config = json.loads(STRICT_CONFIG_PATH.read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        raise WorkspaceError(503, 'Strict daily map configuration is unavailable.') from exc
    overrides = dict(station_location_file='WEBGIS_STATION_LOCATION_FILE',
                     gate_river_link_file='WEBGIS_GATE_RIVER_LINK_FILE',
                     interpolation_method='WEBGIS_DAILY_INTERPOLATION_METHOD',
                     daily_source='WEBGIS_DAILY_SOURCE', peak_event_dir='WEBGIS_PEAK_EVENT_DIR',
                     route_decision_file='WEBGIS_ROUTE_DECISION_FILE')
    config.setdefault('daily_source', 'CSV')
    config.setdefault('default_label_rule', 'LEGACY')
    config.setdefault('peak_event_dir', 'data/derived/ec_peak_events_20261201')
    acceptance = dict(config.get('acceptance') or {})
    acceptance.setdefault('observation_dataset_codes', ['EC_UNIFIED_20261129'])
    acceptance.setdefault('label_dataset_codes', ['EC_PEAK_EVENTS_20261201'])
    for key, variable in overrides.items():
        if os.environ.get(variable):
            config[key] = os.environ[variable]
            config[f'{key}_overridden_by'] = variable
    for key, variable in (('observation_dataset_codes', 'WEBGIS_ACC_OBSERVATION_DATASETS'),
                          ('label_dataset_codes', 'WEBGIS_ACC_LABEL_DATASETS')):
        if os.environ.get(variable):
            acceptance[key] = [item.strip() for item in os.environ[variable].split(',') if item.strip()]
            acceptance[f'{key}_overridden_by'] = variable
    config['acceptance'] = acceptance
    if config['daily_source'] not in DAILY_SOURCES:
        raise WorkspaceError(503, dict(code='DAILY_SOURCE_INVALID', data_source=config['daily_source'],
                                       fallback='NONE', message=f'daily_source must be one of {list(DAILY_SOURCES)}.'))
    if config['default_label_rule'] not in daily_anchors.LABEL_RULES:
        raise WorkspaceError(503, 'Configured default label rule is not supported.')
    if config['interpolation_method'] not in daily_anchors.METHODS:
        raise WorkspaceError(503, 'Configured daily interpolation method is not supported.')
    limit = config.get('max_anchor_spacing_km')
    if limit is not None and (isinstance(limit, bool) or not isinstance(limit, (int, float)) or limit <= 0):
        raise WorkspaceError(503, 'Configured max_anchor_spacing_km must be a positive number or null.')
    config['max_anchor_spacing_km'] = None if limit is None else float(limit)
    if config['default_anchor_policy'] not in daily_anchors.POLICIES:
        raise WorkspaceError(503, 'Configured default anchor policy is not supported.')
    return config


def _mtime(path):
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return None


@lru_cache(maxsize=4)
def _read_gate_links(path, mtime):
    if mtime is None:
        return {}, dict(path=str(path), status='MISSING')
    with path.open(encoding='utf-8-sig', newline='') as stream:
        rows = {r['gate_code']: {k: (v or '').strip() for k, v in r.items()} for r in csv.DictReader(stream)}
    for row in rows.values():
        for column in ('link_status', 'measured_side', 'monthly_axis_eligible', 'map_coordinate_status'):
            row[column]  # noqa: B018 - the review contract requires these columns
    return rows, dict(path=str(path), status='LOADED', rows=len(rows))


def _gate_links():
    path = _resolve(strict_config()['gate_river_link_file'])
    try:
        return _read_gate_links(path, _mtime(path))
    except (OSError, KeyError, ValueError) as exc:
        raise WorkspaceError(503, 'Gate river link review file is invalid.') from exc


def gate_map_status():
    """{gate_code: map_coordinate_status} from the reviewed gate link file."""
    links, _ = _gate_links()
    return {code: row['map_coordinate_status'] for code, row in links.items()}


@lru_cache(maxsize=4)
def _read_crosswalk(path, mtime):
    result = {}
    if mtime is None:
        return result
    with path.open(encoding='utf-8-sig', newline='') as stream:
        for row in csv.DictReader(stream):
            for own, other in (('gate_code_a', 'gate_code_b'), ('gate_code_b', 'gate_code_a')):
                entry = result.setdefault(row[own], dict(status='PENDING', proposed_counterpart=None, pairs=[]))
                entry['pairs'].append(dict(counterpart=row[other], pair_kind=row['pair_kind'], basis=row['basis'],
                                           distance_km=row['distance_km'], status=row['status'], note=row['note']))
                if row['basis'] == 'NAME_MATCH' and entry['proposed_counterpart'] is None:
                    entry['proposed_counterpart'] = row[other]
                entry['status'] = ('PENDING' if any(p['status'] == 'PENDING' for p in entry['pairs'])
                                   else 'REVIEWED')
    return result


def _gate_crosswalk():
    path = _resolve(strict_config()['gate_crosswalk_file'])
    try:
        return _read_crosswalk(path, _mtime(path))
    except (OSError, KeyError, ValueError) as exc:
        raise WorkspaceError(503, 'Gate crosswalk file is invalid.') from exc


@lru_cache(maxsize=2)
def _route_network(directory, mtime, decision_path=None, decision_mtime=None):
    network = daily_anchors.RouteNetwork.from_dir(directory)
    if decision_path is None:
        return network
    return network.with_route_decisions(daily_anchors.read_route_decisions(decision_path))


def _network(config):
    directory = _resolve(config['route_artifact_dir'])
    decision = config.get('route_decision_file')
    decision_path = _resolve(decision) if decision else None
    if decision_path is not None and _mtime(decision_path) is None:
        raise WorkspaceError(503, 'Configured route decision file is missing.')
    try:
        return _route_network(directory, _mtime(directory / 'manifest.json'), decision_path,
                              _mtime(decision_path) if decision_path else None)
    except (OSError, KeyError, ValueError) as exc:
        raise WorkspaceError(503, 'Route artifacts are unavailable.') from exc


@lru_cache(maxsize=4)
def _read_locations(path, mtime):
    if mtime is None:
        return None, dict(path=str(path), status='MISSING')
    rows = daily_anchors.read_station_locations(path)
    return rows, dict(path=str(path), status='LOADED', rows=len(rows))


def _locations(config):
    path = _resolve(config['station_location_file'])
    try:
        return _read_locations(path, _mtime(path))
    except (OSError, KeyError, ValueError) as exc:
        raise WorkspaceError(503, 'Station location file is invalid.') from exc


@lru_cache(maxsize=1)
def _read_ec_rows(path, mtime):
    with path.open(encoding='utf-8-sig', newline='') as stream:
        return tuple(dict(r) for r in csv.DictReader(stream)
                     if r['aggregation'] in ('tidal_peak_am', 'tidal_peak_pm', 'at_07h'))


@lru_cache(maxsize=8)
def _typed_values(path, mtime, observation_type):
    return daily_anchors.typed_station_values(_read_ec_rows(path, mtime), observation_type)


def _daily_values(observation_type):
    try:
        return _typed_values(DAILY_EC_PATH, DAILY_EC_PATH.stat().st_mtime_ns, observation_type)
    except (OSError, KeyError, ValueError) as exc:
        raise WorkspaceError(503, 'Daily station observations are unavailable.') from exc


@lru_cache(maxsize=4)
def _file_sha256(path, mtime):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1 << 20), b''):
            digest.update(block)
    return digest.hexdigest()


def _relative(path):
    path = Path(path)
    try:
        return path.resolve().relative_to(ROOT).as_posix()
    except ValueError:
        return str(path)


def _label_provenance(dataset_code):
    return f'{dataset_code}:daily_peak_corrected'


@lru_cache(maxsize=2)
def _read_corrected_labels(directory, mtime):
    """Corrected daily labels from ec_peak_events_20261201 (CSV mode); same row shape as the DB view."""
    directory = Path(directory)
    with (directory / 'tide_peak_event.csv').open(encoding='utf-8-sig', newline='') as stream:
        events = {r['event_id']: (r['source_id'], int(r['n_appearances'])) for r in csv.DictReader(stream)}
    rows = []
    with (directory / 'daily_peak_corrected.csv').open(encoding='utf-8-sig', newline='') as stream:
        for r in csv.DictReader(stream):
            ids = [item for item in r['event_ids'].split(';') if item]
            complete = r['status'] == 'COMPLETE'
            rows.append(dict(station=r['station'], label_date=r['date'], status=r['status'],
                             value_ec_ms_m=float(r['ec_max_first_published']) if complete else None,
                             n_events=int(r['n_events']), event_ids=ids,
                             peak_times=[item for item in r['peak_times'].split(';') if item],
                             source_ids=sorted({events[i][0] for i in ids}) if ids else [],
                             n_appearances=sum(events[i][1] for i in ids) if ids else None))
    code = directory.name.upper()
    values = daily_anchors.corrected_station_values(rows, _label_provenance(code))
    manifest = directory / 'manifest.json'
    return values, dict(kind='CSV', path=_relative(directory), dataset_code=code,
                        manifest_sha256=_file_sha256(manifest, _mtime(manifest)), rows=len(rows))


def _csv_corrected_values(config):
    directory = _resolve(config['peak_event_dir'])
    try:
        return _read_corrected_labels(directory, _mtime(directory / 'daily_peak_corrected.csv'))
    except (OSError, KeyError, ValueError) as exc:
        raise WorkspaceError(503, dict(code='CORRECTED_LABELS_UNAVAILABLE', data_source='CSV', fallback='NONE',
                                       message='Corrected daily peak labels (ec_peak_events_20261201) are '
                                               'unavailable; the LEGACY rule is not substituted.')) from exc


def _route_artifact_info(config, network):
    return dict(route_artifact_version=network.manifest['version'],
                route_artifact_source_sha256=network.manifest['source']['sha256'],
                route_artifact_dir=config['route_artifact_dir'],
                chainage_basis=daily_anchors.CHAINAGE_BASIS)


def _csv_inputs(config, network, observation_type, label_rule):
    locations, location_file = _locations(config)
    if label_rule == 'CORRECTED':
        values, labels = _csv_corrected_values(config)
    else:
        values, labels = _daily_values(observation_type), None
    source = dict(kind='CSV', label_rule=label_rule,
                  observations=dict(path=_relative(DAILY_EC_PATH),
                                    sha256=_file_sha256(DAILY_EC_PATH, _mtime(DAILY_EC_PATH))),
                  locations=dict(location_file, path=_relative(location_file['path'])),
                  network=_route_artifact_info(config, network))
    if labels:
        source['labels'] = labels
    return values, locations, location_file, source


def _acceptance_error(error):
    return WorkspaceError(503, dict(code=error.code, data_source='POSTGRES_ACCEPTANCE', fallback='NONE',
                                    message=error.message))


def _postgres_inputs(config, network, observation_type, label_rule, day=None):
    """Values, locations and the source report from dongthap_gis_acc; no CSV fallback on any failure."""
    import psycopg
    from backend.repositories import acceptance as acc

    codes = config['acceptance']['observation_dataset_codes']
    label_codes = config['acceptance']['label_dataset_codes']
    corrected = label_rule == 'CORRECTED'
    try:
        conn, target = acc.daily_connection()
    except acc.AcceptanceSourceError as error:
        raise _acceptance_error(error) from error
    try:
        with conn:
            wanted = label_codes if corrected else codes
            datasets = acc.fetch_datasets(conn, wanted)
            missing = sorted(set(wanted) - {d['dataset_code'] for d in datasets})
            if missing:
                raise acc.AcceptanceSourceError('ACCEPTANCE_DATASET_MISSING',
                                                f'Dataset versions not in the acceptance database: {missing}')
            if corrected:
                rows = acc.fetch_corrected_labels(conn, label_codes, day)
                values = {}
                for code in label_codes:
                    part = daily_anchors.corrected_station_values(
                        [r for r in rows if r['dataset_code'] == code], _label_provenance(code))
                    for key, stations in part.items():
                        values.setdefault(key, {}).update(stations)
            else:
                values = daily_anchors.typed_station_values(acc.fetch_daily_rows(conn, codes, day), observation_type)
            locations, raw = acc.fetch_locations(conn)
            networks = acc.fetch_network_versions(conn)
            conn.rollback()
    except acc.AcceptanceSourceError as error:
        raise _acceptance_error(error) from error
    except psycopg.OperationalError as exc:
        raise _acceptance_error(acc.AcceptanceSourceError(
            'ACCEPTANCE_DB_UNAVAILABLE', f'Acceptance database connection lost: {type(exc).__name__}')) from exc
    except psycopg.Error as exc:
        raise _acceptance_error(acc.AcceptanceSourceError(
            'ACCEPTANCE_QUERY_FAILED', f'Acceptance query failed: {type(exc).__name__} '
                                       f'SQLSTATE={exc.sqlstate or "unknown"}')) from exc
    location_codes = sorted({(r['location_dataset_code'], r['location_dataset_sha256']) for r in raw},
                            key=lambda item: tuple(str(v) for v in item))
    location_file = dict(source='POSTGRES_ACCEPTANCE', view='dss_reference.v_daily_anchor_location_v4',
                         status='LOADED', rows=len(locations))
    source = dict(kind='POSTGRES_ACCEPTANCE', label_rule=label_rule,
                  database=dict(target, guard='current_database() = dongthap_gis_acc'),
                  locations=dict(view=location_file['view'], rows=len(locations),
                                 location_dataset_codes=[dict(dataset_code=c, sha256=s) for c, s in location_codes],
                                 daily_use_blocked={r['location_id']: r['daily_use_blocked'] for r in locations
                                                    if r['daily_use_blocked']},
                                 resolved_route_code={r['location_id']: r['resolved_route_code'] for r in locations
                                                      if not r['daily_use_blocked']},
                                 rule='research_use DAILY_ANCHOR_RESEARCH or the STRICT rule (migration 49)'),
                  network=dict(_route_artifact_info(config, network), db_network_versions=networks,
                               note='Chainage from the routes_v1 artifacts (same as CSV mode); the DB '
                                    'resolved_route_code is reported per location.'))
    if corrected:
        source['observations'] = dict(view='dss_reference.v_observation_analysis', dataset_codes=codes, used=False,
                                      note='CORRECTED values come from the label view only.')
        source['labels'] = dict(kind='POSTGRES_ACCEPTANCE', view='dss_reference.v_daily_peak_label_sources_v4',
                                dataset_codes=label_codes, dataset_versions=datasets)
    else:
        source['observations'] = dict(view='dss_reference.v_observation_analysis', dataset_codes=codes,
                                      dataset_versions=datasets)
    return values, locations, location_file, source


def _daily_inputs(config, network, observation_type, label_rule, day=None):
    if config['daily_source'] == 'POSTGRES_ACCEPTANCE':
        return _postgres_inputs(config, network, observation_type, label_rule, day)
    return _csv_inputs(config, network, observation_type, label_rule)


@lru_cache(maxsize=16)
def _anchor_counts(observation_type, anchor_policy, ec_mtime, location_key, network_key, snap_max_km):
    config = strict_config()
    values = _daily_values(observation_type)
    locations, _ = _locations(config)
    network = _network(config)
    return _count_anchors(values, locations, anchor_policy, network, snap_max_km)


def _count_anchors(values, locations, anchor_policy, network, snap_max_km):
    counts = {}
    for day, day_values in values.items():
        by_route, _ = daily_anchors.place_anchors(day_values, locations, anchor_policy, network, snap_max_km)
        counts[day] = max((len(a) for a in by_route.values()), default=0)
    return counts


def clear_daily_caches():
    for cached in (_read_gate_links, _read_crosswalk, _route_network, _read_locations, _read_ec_rows, _typed_values,
                   _anchor_counts, _file_sha256, _read_corrected_labels):
        cached.cache_clear()


def _daily_choice(observation_type, anchor_policy, config, label_rule=None):
    observation_type = observation_type or config['default_observation_type']
    anchor_policy = anchor_policy or config['default_anchor_policy']
    label_rule = label_rule or config['default_label_rule']
    if observation_type not in daily_anchors.OBSERVATION_TYPES:
        raise WorkspaceError(422, f'observation_type must be one of {sorted(daily_anchors.OBSERVATION_TYPES)}.')
    if anchor_policy not in daily_anchors.POLICIES:
        raise WorkspaceError(422, f'anchor_policy must be one of {list(daily_anchors.POLICIES)}.')
    if label_rule not in daily_anchors.LABEL_RULES:
        raise WorkspaceError(422, f'label_rule must be one of {list(daily_anchors.LABEL_RULES)}.')
    if label_rule == 'CORRECTED' and observation_type != 'daily_max_2peaks':
        raise WorkspaceError(422, 'label_rule CORRECTED applies to observation_type daily_max_2peaks only.')
    return observation_type, anchor_policy, label_rule


def simulation_daily_dates(observation_type=None, anchor_policy=None, label_rule=None):
    config = strict_config()
    observation_type, anchor_policy, label_rule = _daily_choice(observation_type, anchor_policy, config, label_rule)
    network = _network(config)
    if config['daily_source'] == 'CSV' and label_rule == 'LEGACY':
        values = _daily_values(observation_type)
        _, location_file = _locations(config)
        location_path = _resolve(config['station_location_file'])
        artifact = _resolve(config['route_artifact_dir']) / 'manifest.json'
        counts = _anchor_counts(observation_type, anchor_policy, _mtime(DAILY_EC_PATH),
                                (str(location_path), _mtime(location_path)), (str(artifact), _mtime(artifact)),
                                config['snap_max_km'])
        _, _, _, source = _csv_inputs(config, network, observation_type, label_rule)
    else:
        values, locations, location_file, source = _daily_inputs(config, network, observation_type, label_rule)
        counts = _count_anchors(values, locations, anchor_policy, network, config['snap_max_km'])
    items = sorted(values)
    return dict(items=items, anchor_counts={day: counts[day] for day in items},
                observed_station_counts={day: len(values[day]) for day in items},
                observation_type=observation_type, anchor_policy=anchor_policy, label_rule=label_rule,
                location_file=location_file, data_source=source)


def simulation_daily_frame(day, open_below_ec=120.0, close_above_ec=150.0, observation_type=None,
                           anchor_policy=None, label_rule=None):
    try:
        if date.fromisoformat(day).isoformat() != day:
            raise ValueError
    except (TypeError, ValueError) as exc:
        raise WorkspaceError(422, 'date must be YYYY-MM-DD with a valid calendar date.') from exc
    _validate_thresholds(open_below_ec, close_above_ec)
    config = strict_config()
    observation_type, anchor_policy, label_rule = _daily_choice(observation_type, anchor_policy, config, label_rule)
    method = config['interpolation_method']
    network = _network(config)
    values, locations, location_file, source = _daily_inputs(config, network, observation_type, label_rule, day)
    day_values = values.get(day, {})
    by_route, observations = daily_anchors.place_anchors(day_values, locations, anchor_policy, network,
                                                         config['snap_max_km'])
    routes = [daily_anchors.route_summary(route_id, network, by_route[route_id]) for route_id in network.routes]
    common = dict(observation_type=observation_type, anchor_policy=anchor_policy, observation_date=day)
    limit = config['max_anchor_spacing_km']
    segments = daily_anchors.strict_segments(network, by_route, method, config['segment_step_km'], common, limit)
    corridor, _ = _read_corridor()
    catalog_gates, catalog = _catalog_gates(load_bundle(), corridor)
    river_links, _ = _gate_links()
    gates = []
    for gate in catalog_gates:
        link = river_links.get(gate['gate_code'])
        reason = _gate_link_block(link)
        if reason:
            gates.append(_no_estimate(gate, reason))
            continue
        estimate = daily_anchors.gate_daily_estimate(link, by_route, method, limit)
        position = dict(route_id=estimate.get('route_id'), route_chainage_km=estimate.get('route_chainage_km'))
        if estimate['ec_mS_m'] is None:
            gates.append(_no_estimate(gate, estimate['reason'], **position))
            continue
        gates.append(_with_estimate(gate, estimate['ec_mS_m'], 'INTERPOLATED', open_below_ec, close_above_ec,
                                    **position, left_anchor=estimate['left'], right_anchor=estimate['right'],
                                    anchor_spacing_km=estimate['anchor_spacing_km'], interpolation_method=method,
                                    observation_type=observation_type, anchor_policy=anchor_policy))
    month = monthly_inputs().get(day[:7]) or {}
    return dict(mode='DAILY_STRICT', observation_date=day, year_month=day[:7],
                observation_type=observation_type, anchor_policy=anchor_policy, label_rule=label_rule,
                data_source=source,
                policy_label=POLICY_LABELS[anchor_policy], layer_fully_verified=anchor_policy == 'STRICT',
                interpolation_method=method, interpolation_method_status=config['interpolation_method_status'],
                interpolation_method_label=config['interpolation_method_label'],
                max_anchor_spacing_km=limit, max_anchor_spacing_status=config.get('max_anchor_spacing_status'),
                max_anchor_spacing_label=config.get('max_anchor_spacing_label'),
                routes=routes, strict_segments=segments, daily_station_observations=observations,
                n_anchors=max((r['n_anchors'] for r in routes), default=0),
                river_segments=[], boundary_conditions=[], isohaline_boundaries=[],
                gates=gates, catalog=catalog, wind=month.get('wind'),
                thresholds=dict(open_below_ec_ms_m=open_below_ec, close_at_or_above_ec_ms_m=close_above_ec),
                location_file=location_file,
                route_artifact=dict(version=network.manifest['version'],
                                    source_sha256=network.manifest['source']['sha256'],
                                    directory=config['route_artifact_dir']),
                assumptions=dict(monthly_anchors_used=False, estuary_boundary_applied=False,
                                 constant_outside_anchor_domain=False, chainage_basis=daily_anchors.CHAINAGE_BASIS,
                                 snap_max_km=config['snap_max_km'], segment_step_km=config['segment_step_km'],
                                 max_anchor_spacing_km=limit,
                                 interpolation_method=method, route_definition=network.manifest['definition'],
                                 known_limitations=[
                                     'Trạm Mỹ Tho bám vào kênh song song ngoài đường ngắn nhất GRIT nên không nằm '
                                     'trên tuyến.',
                                     'Cầu Trường Chính Trị là thành viên tuyến nghiên cứu trên nhánh song song quanh '
                                     'cù lao Mỹ Tho (route_decision_20261201): chỉ nội suy dọc đường nối qua điểm '
                                     'hợp lưu hoặc phân lưu, không nội suy trên nhánh còn lại; chưa xác nhận liên '
                                     'thông thủy lực.',
                                     'Giá trị ngày là bản tin g/L quy đổi (÷ 0,0064), không phải EC đo trực tiếp.',
                                     'Tuyến là định nghĩa hình học trên GRIT, không chứng minh liên thông thủy lực.']),
                **_metadata())


def simulation_raster_points(year_month):
    path = ROOT / 'data/raw/salinity_models/zenodo_salinity_rasters_20261129/point_values.csv'
    items = []
    if path.is_file():
        with path.open(encoding='utf-8', newline='') as stream:
            for row in csv.DictReader(stream):
                if row['month'] == year_month and row['salinity_PSU'] and row['ec_mS_m']:
                    items.append({'station': row['station'], 'coordinate': [float(row['longitude']), float(row['latitude'])],
                                  'salinity_psu': float(row['salinity_PSU']), 'ec_mS_m': float(row['ec_mS_m'])})
    return {'year_month': year_month, 'source_id': 'zenodo_salinity_rasters_20261129', 'items': items}
