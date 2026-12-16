"""Private research hydrology (riverbed elevation first), read server-side from the private data store.

Nothing here is embedded in the frontend. The data live under ``WEBGIS_HYDRO_PRIVATE_DIR`` (default
``data/raw``, git-ignored). Every file used is checked against the sha256 recorded in its folder
manifest. A missing store or checksum mismatch answers 503; there is no sample or fallback data.

Riverbed profile (WP-H1) is *along-route bed-elevation statistics per 1 km bin*. It is not a cross
section. No depth, wetted area or velocity is derived. Hull (Hon Dau MSL) and PANGAEA (EGM2008)
elevations are served separately and never merged.
"""
import csv
import hashlib
import io
import json
import os
from functools import lru_cache
from pathlib import Path

import numpy as np
from fastapi import HTTPException

from backend.paths import DATA_ROOT

ROOT = DATA_ROOT
ROUTES_GEOJSON = ROOT / 'data/spatial/river_network/routes_v1/routes.geojson'
HULL_DIR = 'terrain/riverbed_bathymetry_hull_vasilopoulos_2018_20261202'
PANGAEA_DIR = 'terrain/riverbed_bathymetry_surveys_20261202'
ROUTES = ('CUA_TIEU', 'CUA_DAI')
LOW_DENSITY_POINTS = 20         # same threshold as the audit (km_bins_with_ge20_points)
AMBIGUITY_SHARE_WARN = 0.20     # same threshold as the audit (km_bins_ambiguity_gt_20pct)
NARROW_SWATH_M = 300.0          # same threshold as the audit (km_bins_swath_ge_300m)
LINK_DISTANCE_WARN_M = 400.0
NOT_COMPUTED = ['mặt cắt ngang', 'độ sâu thực tế', 'diện tích mặt cắt ướt', 'vận tốc']

SOURCES = {
    'hull': {
        'id': 'hull', 'label': 'Hull / Vasilopoulos 2018',
        'survey': 'Đo hồi âm một tia (single-beam), tháng 5/2018, 559.577 điểm',
        'unit': 'm', 'datum': 'Hòn Dấu MSL', 'crs': 'EPSG:32648 (WGS84 / UTM 48N)', 'survey_year': 2018,
        'license': 'CC BY-NC-SA 4.0 (phi thương mại, chia sẻ tương tự)', 'access': 'PUBLIC: xem nghiên cứu chỉ đọc, phi thương mại và ghi nguồn; tải tệp cần quyền nhân viên',
        'binning': 'Bin 1 km theo chainage GRIT từ cửa biển; điểm lấy trong bán kính 1000 m quanh tuyến',
        'verification': 'MD5 nguồn khớp; chưa kiểm định với dữ liệu độc lập',
    },
    'pangaea': {
        'id': 'pangaea', 'label': 'PANGAEA 909665 (Jordan et al. 2019)',
        'survey': 'Đo đa tia/hồi âm dạng lưới 1 m, 05/2018, đoạn Sa Đéc – Vĩnh Long (~20 km)',
        'unit': 'm', 'datum': 'EGM2008 (độ cao geoid)', 'crs': 'EPSG:32648 (WGS84 / UTM 48N)', 'survey_year': 2018,
        'license': 'CC BY 4.0', 'access': 'PUBLIC: xem nghiên cứu chỉ đọc, ghi nguồn; tải tệp cần quyền nhân viên',
        'binning': 'Ô 10 m lấy mẫu từ lưới 1 m, liên kết đường GRIT gần nhất (tối đa 800 m), bin 1 km theo chainage từ Cửa Tiểu',
        'verification': 'Đối chiếu bảng dẫn xuất với manifest; chưa kiểm định với dữ liệu độc lập',
    },
}


def private_dir():
    return Path(os.getenv('WEBGIS_HYDRO_PRIVATE_DIR') or ROOT / 'data/raw')


def _unavailable(reason):
    return HTTPException(503, {'code': 'HYDRO_DATA_UNAVAILABLE', 'message': reason})


def _guard():
    if os.getenv('WEBGIS_HYDRO_DISABLED', '').lower() == 'true':
        raise _unavailable('Phân hệ thủy văn nghiên cứu đang bị tắt bằng WEBGIS_HYDRO_DISABLED.')


def _sha256(data):
    return hashlib.sha256(data).hexdigest()


@lru_cache(maxsize=64)
def _read_checked(path_str, mtime_ns, size, manifest_sha, expected):
    data = Path(path_str).read_bytes()
    if _sha256(data) != expected:
        raise _unavailable(f'Checksum không khớp manifest cho {Path(path_str).name}; không phục vụ dữ liệu.')
    return data


@lru_cache(maxsize=16)
def _manifest_index(manifest_path_str, mtime_ns, size):
    raw = Path(manifest_path_str).read_bytes()
    manifest = json.loads(raw)
    return _sha256(raw), {f['file']: f.get('sha256') for f in manifest.get('files', []) if f.get('file')}


def read_verified(folder, rel, base=None):
    """Bytes of ``folder/rel`` when its sha256 matches the folder manifest; 503 otherwise.
    ``base`` overrides the private store root (e.g. data/external for FES, which is also served server-side only)."""
    _guard()
    root = Path(base) if base is not None else private_dir()
    manifest_path = root / folder / 'manifest.json'
    target = root / folder / rel
    try:
        mstat = manifest_path.stat()
        manifest_sha, index = _manifest_index(str(manifest_path), mstat.st_mtime_ns, mstat.st_size)
        stat = target.stat()
    except (OSError, ValueError):
        raise _unavailable('Kho dữ liệu riêng tư chưa được cài đặt trên máy chủ này.') from None
    expected = index.get(rel)
    if not expected:
        raise _unavailable(f'{rel} không có trong manifest.')
    return _read_checked(str(target), stat.st_mtime_ns, stat.st_size, manifest_sha, expected)


def _csv_rows(data):
    return list(csv.DictReader(io.StringIO(data.decode('utf-8'))))


def _num(value):
    if value is None or str(value).strip() == '':
        return None
    return float(value)


# ---- route geometry -------------------------------------------------------------------------------

@lru_cache(maxsize=1)
def _routes():
    try:
        features = json.loads(ROUTES_GEOJSON.read_text(encoding='utf-8'))['features']
    except (OSError, ValueError, KeyError):
        raise _unavailable('Không đọc được hình học tuyến GRIT.') from None
    out = {}
    for f in features:
        props = f['properties']
        coords = np.array(f['geometry']['coordinates'], float)
        chain = np.array(props['chainage_km'], float)
        out[props['route_id']] = {'label': props['label'], 'length_km': float(props['length_km']),
                                  'lon': coords[:, 0], 'lat': coords[:, 1], 'chainage': chain}
    return out


def _route(route):
    if route not in ROUTES:
        raise HTTPException(404, 'Tuyến không có trong phạm vi: chỉ CUA_TIEU hoặc CUA_DAI.')
    r = _routes().get(route)
    if r is None:
        raise _unavailable('Thiếu hình học tuyến.')
    return r


def route_coordinate(route, chainage_km):
    r = _route(route)
    c = min(max(chainage_km, float(r['chainage'][0])), float(r['chainage'][-1]))
    return [float(np.interp(c, r['chainage'], r['lon'])), float(np.interp(c, r['chainage'], r['lat']))]


def route_segment(route, from_km, to_km):
    """GeoJSON LineString of the route between two chainages (planar interpolation between vertices)."""
    r = _route(route)
    lo, hi = _clip_range(r, from_km, to_km)
    inner = [(float(c), float(x), float(y)) for c, x, y in zip(r['chainage'], r['lon'], r['lat']) if lo < c < hi]
    pts = [route_coordinate(route, lo)] + [[x, y] for _, x, y in inner] + [route_coordinate(route, hi)]
    return {'type': 'Feature', 'properties': {'route': route, 'from_km': lo, 'to_km': hi, 'chainage_origin': 'cửa biển'},
            'geometry': {'type': 'LineString', 'coordinates': pts}}


def _clip_range(r, from_km, to_km):
    length = r['length_km']
    lo = 0.0 if from_km is None else float(from_km)
    hi = length if to_km is None else float(to_km)
    if lo >= hi:
        raise HTTPException(422, 'Chainage bắt đầu phải nhỏ hơn chainage kết thúc.')
    if hi <= 0 or lo >= length:
        raise HTTPException(422, f'Khoảng chainage nằm ngoài tuyến (0 – {length:.1f} km).')
    return max(lo, 0.0), min(hi, length)


# ---- Hull ---------------------------------------------------------------------------------------

def _hull_profile_rows(route):
    return _csv_rows(read_verified(HULL_DIR, f'derived/bed_profile_{route}.csv'))


def _hull_summary():
    return json.loads(read_verified(HULL_DIR, 'derived/bed_profile_summary.json'))


def _hull_bin(row, route):
    k = int(row['chainage_km_bin'])
    pts = int(row['points'] or 0)
    base = {'chainage_from_km': float(k), 'chainage_to_km': float(k + 1), 'chainage_mid_km': k + 0.5,
            'points': pts, 'points_per_km': pts, 'lon_lat': route_coordinate(route, k + 0.5)}
    if pts == 0:
        return {**base, 'z_min': None, 'z_p05': None, 'z_median': None, 'z_p95': None, 'lateral_span_m': None,
                'branch_ambiguity_share': None, 'cross_channel_windows': 0, 'max_lateral_span_50m_m': None,
                'flags': ['NO_DATA']}
    lo, hi = _num(row['lateral_p05_m']), _num(row['lateral_p95_m'])
    span = None if lo is None or hi is None else abs(hi - lo)
    amb = _num(row['branch_ambiguity_share'])
    cross = int(float(row['transverse_candidates_50m_windows'] or 0))
    flags = []
    if pts < LOW_DENSITY_POINTS:
        flags.append('LOW_DENSITY')
    if amb is not None and amb > AMBIGUITY_SHARE_WARN:
        flags.append('BRANCH_AMBIGUITY_RISK')
    if span is not None and span < NARROW_SWATH_M:
        flags.append('NARROW_SWATH')
    if cross > 0:
        flags.append('CROSS_CHANNEL_WINDOW_CANDIDATE')
    return {**base, 'z_min': _num(row['z_min_hondau_m']), 'z_p05': _num(row['z_p05_m']), 'z_median': _num(row['z_median_m']),
            'z_p95': _num(row['z_p95_m']), 'lateral_span_m': span, 'branch_ambiguity_share': amb,
            'cross_channel_windows': cross, 'max_lateral_span_50m_m': _num(row['max_lateral_span_50m_window_m']), 'flags': flags}


# ---- PANGAEA ------------------------------------------------------------------------------------

def _pangaea_rows():
    return _csv_rows(read_verified(PANGAEA_DIR, 'derived/bed_elevation_by_grit_line_chainage_201805.csv'))


def _pangaea_bin(row):
    k = int(float(row['chainage_cua_tieu_km_bin']))
    dist = _num(row['dist_to_grit_line_m_median'])
    flags = []
    cells = int(row['cells_10m'])
    if cells < LOW_DENSITY_POINTS:
        flags.append('LOW_DENSITY')
    if dist is not None and dist > LINK_DISTANCE_WARN_M:
        flags.append('LINK_DISTANCE_LARGE')
    return {'grit_gid': row['grit_gid'], 'grit_name': row['name'], 'chainage_from_km': float(k), 'chainage_to_km': float(k + 1),
            'chainage_mid_km': k + 0.5, 'chainage_cua_tieu_min_km': _num(row['chainage_cua_tieu_km_min']),
            'chainage_cua_tieu_max_km': _num(row['chainage_cua_tieu_km_max']), 'chainage_cua_dai_mean_km': _num(row['chainage_cua_dai_km_mean']),
            'points': cells, 'points_per_km': cells, 'link_distance_median_m': dist,
            'z_min': _num(row['bed_elev_egm2008_m_min']), 'z_p05': _num(row['p05']), 'z_median': _num(row['median']),
            'z_p95': _num(row['p95']), 'z_max': _num(row['max']),
            'lon_lat': [float(row['thalweg_lon']), float(row['thalweg_lat'])], 'lon_lat_meaning': 'điểm thấp nhất của bin (thalweg), không phải tâm bin',
            'flags': flags}


# ---- public API ---------------------------------------------------------------------------------

def _store_state(folder, rels):
    try:
        for rel in rels:
            read_verified(folder, rel)
    except HTTPException as exc:
        detail = exc.detail
        return {'installed': False, 'reason': detail.get('message') if isinstance(detail, dict) else str(detail)}
    return {'installed': True, 'reason': None}


def status():
    """Availability only; never any data values."""
    hull = _store_state(HULL_DIR, ['derived/bed_profile_CUA_TIEU.csv', 'derived/bed_profile_CUA_DAI.csv', 'derived/bed_profile_summary.json'])
    pang = _store_state(PANGAEA_DIR, ['derived/bed_elevation_by_grit_line_chainage_201805.csv'])
    return {'access': 'PUBLIC_RESEARCH_READ_ONLY', 'riverbed': {'hull': hull, 'pangaea': pang},
            'disabled': os.getenv('WEBGIS_HYDRO_DISABLED', '').lower() == 'true'}


def riverbed_routes():
    routes = _routes()
    try:
        summary = _hull_summary()
        diag = json.loads(read_verified(HULL_DIR, 'derived/bed_datum_diagnostic.json'))
    except HTTPException:
        summary, diag = {}, None
    items = []
    for rid in ROUTES:
        r = routes.get(rid)
        if r is None:
            continue
        s = summary.get(rid, {})
        items.append({'route': rid, 'label': r['label'], 'length_km': round(r['length_km'], 3), 'chainage_origin': 'cửa biển (nút cửa GRIT)',
                      'radius_sensitivity_hull': s.get('radius_sensitivity'),
                      'bins_ambiguity_gt_20pct': s.get('km_bins_ambiguity_gt_20pct'),
                      'bins_with_cross_channel_window': s.get('km_bins_with_transverse_candidate'),
                      'pangaea_available': rid == 'CUA_TIEU'})
    comparison = None
    if diag:
        comparison = {'label': 'DIAGNOSTIC_NOT_A_DATUM_SHIFT', 'n_points': diag['n'],
                      'hull_minus_egm2008_median_m': round(diag['diff_hondau_minus_egm2008_m']['median'], 3),
                      'hull_minus_egm2008_p05_p95_m': [round(diag['diff_hondau_minus_egm2008_m']['p05'], 3), round(diag['diff_hondau_minus_egm2008_m']['p95'], 3)],
                      'note': 'Chênh lệch tại các vị trí trùng nhau chỉ để chẩn đoán; không phải phép chuyển datum đã hiệu chuẩn và không được dùng để ghép hai nguồn.'}
    return {'routes': items, 'sources': list(SOURCES.values()), 'source_comparison': comparison, 'not_computed': NOT_COMPUTED}


def _warnings(source, bins, route, summary_route):
    out = ['Hồ sơ cao trình đáy dọc tuyến (thống kê theo bin 1 km) không phải mặt cắt ngang; chưa tính độ sâu, diện tích ướt hay vận tốc.',
           f'Cao trình theo {SOURCES[source]["datum"]}; không ghép Hull (Hòn Dấu MSL) với PANGAEA (EGM2008).']
    if source == 'hull':
        rs = (summary_route or {}).get('radius_sensitivity', {})
        r1000 = rs.get('1000', {})
        r300 = rs.get('300', {})
        if r1000:
            out.append('Bán kính liên kết 1000 m không đáng tin ở mọi đoạn: toàn tuyến %.1f %% điểm có nguy cơ gắn nhầm nhánh (300 m: %.1f %%).'
                       % (100 * r1000['ambiguous_share'], 100 * r300.get('ambiguous_share', 0)))
        n_amb = sum('BRANCH_AMBIGUITY_RISK' in b['flags'] for b in bins)
        if n_amb:
            out.append(f'{n_amb} bin trong khoảng chọn có hơn 20 % điểm có thể thuộc nhánh khác (gần chỗ phân lưu); đọc số liệu các bin này thận trọng.')
        out.append('Dấu của độ lệch ngang chưa được tài liệu nguồn xác nhận nên không dùng để suy ra bờ trái hoặc phải.')
    else:
        out.append('PANGAEA chỉ phủ đoạn Sa Đéc – Vĩnh Long (~20 km) và liên kết theo chainage Cửa Tiểu; bên ngoài đoạn này không có số liệu.')
    return out


def riverbed_profile(route, source, from_km=None, to_km=None):
    r = _route(route)
    meta = SOURCES[source]
    if source == 'pangaea' and route == 'CUA_TIEU':
        # PANGAEA covers chainage 94-115 km, i.e. beyond the My Thuan end of the route (99.8 km): do not clip to the route length
        rows = [_pangaea_bin(row) for row in _pangaea_rows()]
        ext_lo = float(min(b['chainage_from_km'] for b in rows)); ext_hi = float(max(b['chainage_to_km'] for b in rows))
        lo = ext_lo if from_km is None else float(from_km)
        hi = ext_hi if to_km is None else float(to_km)
        if lo >= hi:
            raise HTTPException(422, 'Chainage bắt đầu phải nhỏ hơn chainage kết thúc.')
    else:
        lo, hi = _clip_range(r, from_km, to_km)
    if source == 'pangaea':
        if route != 'CUA_TIEU':
            return {'route': route, 'source': meta, 'status': 'NOT_AVAILABLE', 'bins': [], 'gaps': [],
                    'reason': 'Bảng PANGAEA dẫn xuất được chia bin theo chainage Cửa Tiểu; không có dải tương ứng cho tuyến Cửa Đại.',
                    'warnings': _warnings(source, [], route, None), 'not_computed': NOT_COMPUTED}
        all_bins = rows
        bins = [b for b in all_bins if b['chainage_to_km'] > lo and b['chainage_from_km'] < hi]
        # PANGAEA chainage is network chainage and may run past the Hull route end (Cua Tieu route stops at My Thuan)
        extent = [min((b['chainage_from_km'] for b in all_bins), default=None), max((b['chainage_to_km'] for b in all_bins), default=None)]
        gaps = [{'from_km': lo, 'to_km': hi}] if not bins else _gaps(bins, lo, hi, extent)
        summary_route = None
    else:
        summary_route = _hull_summary().get(route)
        bins = [_hull_bin(row, route) for row in _hull_profile_rows(route)]
        bins = [b for b in bins if b['chainage_to_km'] > lo and b['chainage_from_km'] < hi]
        extent = [0.0, r['length_km']]
        gaps = _gaps([b for b in bins if b['points'] > 0], lo, hi, extent)
    with_data = [b for b in bins if b['points'] > 0]
    summary = {'n_bins': len(bins), 'n_bins_with_data': len(with_data), 'points_total': sum(b['points'] for b in with_data),
               'points_per_km_min': min((b['points'] for b in with_data), default=None),
               'points_per_km_median': float(np.median([b['points'] for b in with_data])) if with_data else None,
               'bins_low_density': [b['chainage_from_km'] for b in bins if 'LOW_DENSITY' in b['flags']],
               'bins_branch_ambiguity_risk': [b['chainage_from_km'] for b in bins if 'BRANCH_AMBIGUITY_RISK' in b['flags']],
               'bins_narrow_swath': [b['chainage_from_km'] for b in bins if 'NARROW_SWATH' in b['flags']]}
    return {'route': route, 'route_label': r['label'], 'route_length_km': round(r['length_km'], 3), 'source': meta,
            'status': 'OK' if with_data else 'NO_DATA_IN_RANGE', 'profile_kind': 'ALONG_ROUTE_BED_ELEVATION_STATISTICS',
            'range': {'from_km': lo, 'to_km': hi}, 'bins': bins, 'gaps': gaps, 'summary': summary,
            'radius_sensitivity': (summary_route or {}).get('radius_sensitivity'),
            'warnings': _warnings(source, bins, route, summary_route), 'not_computed': NOT_COMPUTED}


def _gaps(bins_with_data, lo, hi, extent):
    """Chainage intervals inside [lo, hi] and inside the source extent that no bin covers."""
    start = lo if extent[0] is None else max(lo, extent[0])
    end = hi if extent[1] is None else min(hi, extent[1])
    covered = sorted({int(b['chainage_from_km']) for b in bins_with_data})
    gaps, cursor = [], int(np.floor(start))
    for k in covered:
        if k > cursor:
            gaps.append({'from_km': float(cursor), 'to_km': float(k)})
        cursor = max(cursor, k + 1)
    if cursor < end:
        gaps.append({'from_km': float(cursor), 'to_km': float(end)})
    return gaps


def riverbed_point(route, source, chainage_km):
    """Bin that contains a chainage, with the route coordinate; used to link a chart position to the map."""
    r = _route(route)
    if chainage_km < 0 or chainage_km > r['length_km']:
        raise HTTPException(422, f'Chainage nằm ngoài tuyến (0 – {r["length_km"]:.1f} km).')
    prof = riverbed_profile(route, source, max(chainage_km - 1, 0), min(chainage_km + 1, r['length_km']))
    hit = next((b for b in prof['bins'] if b['chainage_from_km'] <= chainage_km < b['chainage_to_km']), None)
    if hit is None and prof['bins']:
        hit = prof['bins'][-1] if chainage_km >= prof['bins'][-1]['chainage_to_km'] else prof['bins'][0]
    return {'route': route, 'chainage_km': chainage_km, 'route_lon_lat': route_coordinate(route, chainage_km),
            'source': prof['source'], 'bin': hit, 'in_survey': bool(hit and hit['points'] > 0),
            'warnings': prof['warnings'][:2] + ([] if not hit or not hit['flags'] else [f'Cờ của bin: {", ".join(hit["flags"])}'])}


EXPORT_COLUMNS = ['route', 'source', 'datum', 'unit', 'survey_year', 'chainage_from_km', 'chainage_to_km', 'points', 'z_min', 'z_p05',
                  'z_median', 'z_p95', 'lateral_span_m', 'branch_ambiguity_share', 'lon', 'lat', 'flags']


def riverbed_export_csv(route, source, from_km=None, to_km=None):
    prof = riverbed_profile(route, source, from_km, to_km)
    buf = io.StringIO()
    buf.write('# PRIVATE research export. Along-route elevation statistics, not a cross section. '
              f'Source: {prof["source"]["label"]}; datum: {prof["source"]["datum"]}; licence: {prof["source"]["license"]}.\n')
    w = csv.writer(buf, lineterminator='\n')
    w.writerow(EXPORT_COLUMNS)
    for b in prof['bins']:
        lon, lat = b['lon_lat']
        w.writerow([route, source, prof['source']['datum'], prof['source']['unit'], prof['source']['survey_year'], b['chainage_from_km'],
                    b['chainage_to_km'], b['points'], b.get('z_min'), b.get('z_p05'), b.get('z_median'), b.get('z_p95'),
                    b.get('lateral_span_m'), b.get('branch_ambiguity_share'), round(lon, 6), round(lat, 6), '|'.join(b['flags'])])
    return buf.getvalue()
