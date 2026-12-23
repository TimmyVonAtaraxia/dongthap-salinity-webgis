"""Build the owner-review package for irrigation structures. Read-only on every source; writes proposals only.

Outputs (outputs/gate_reconciliation_20261205/): gate_review_decisions.csv, gate_review_priority.csv,
gate_evidence_register.csv, gate_scores.csv, summary.json and the research map layer
data/derived/gate_review_v1/gates.json. Nothing here changes a database, a source file or a verification state.
"""
import csv
import hashlib
import json
import math
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'outputs/gate_reconciliation_20261205'
DERIVED = ROOT / 'data/derived/gate_review_v1'
ACCESSED = '2026-12-05'
SOURCES = {
    'catalog': 'data/raw/supplied/salinity_gate_compilation/03_sluice_gates_190_and_27_verified_gis.csv',
    'database': 'outputs/spatial/gate_reconciliation_20261201/app_gate_layer.csv',
    'master': 'data/raw/spatial/gates/Dong_Thap_Sluice_Gates_WEBGIS_Master.xlsx',
    'review': 'outputs/gate_reconciliation_20261205/inputs/gate_master_review_20261205.csv',
    'evidence': 'outputs/gate_reconciliation_20261205/inputs/gate_coordinate_evidence_20261205.csv',
    'osm': 'outputs/gate_reconciliation_20261205/inputs/osm_overpass_20261205.json',
    'boundary': 'data/raw/spatial/boundaries/dong_thap_boundary.geojson',
    'mapping': 'outputs/data_acquisition_20261203/round5/canonical_gate_mapping.csv',
    'esia': 'outputs/gate_reconciliation_20261205/inputs/esia_table_2_4.csv',
}
# DTG record -> catalogue record without coordinates that the review file marks PROPOSE_SAME. Shown as one proposed
# structure with both member codes; the owner can split it.
PROPOSED_MEMBERS = {'DTG005': 'GATE_TG_141', 'DTG006': 'GATE_TG_009', 'DTG008': 'GATE_TG_178',
                    'DTG009': 'GATE_TG_177', 'DTG011': 'GATE_TG_176'}
# Community wiki pages read on 2026-12-05: existence and size only, no coordinates.
WIKI = {
    'GATE_TG_092': ('Cống_Long_Uông', 'xã Phước Trung; xây 1989; cống hở 1 cửa, rộng 8 m, sâu 3,5 m, 2.400 ha'),
    'GATE_TG_093': ('Cống_Vàm_Tháp', 'xã Tân Phước; xây 1998; cống hở 2 cửa, rộng 4,5 m, sâu 2,7 m, 2.000 ha'),
    'GATE_TG_114': ('Cống_Tân_Thành', 'xã Tân Thành; xây 1999; cống hở 1 cửa, rộng 2 m, sâu 1,5 m, 400 ha'),
    'GATE_TG_097': ('Cống_Gia_Thuận', 'xã Gia Thuận; xây 1997; cống hở 1 cửa, rộng 5,5 m, sâu 2,6 m, 1.200 ha'),
    'GATE_TG_095': ('Cống_Rạch_Bùn', 'xã Tân Điền; xây 1974; cống hộp 4 cửa; trang không phân biệt mới/cũ'),
    'GATE_TG_094': ('Cống_Vàm_Kinh/Kênh', 'xã Tân Thành; xây 1973; cống hộp 4 cửa 2x2 m, 2.000 ha'),
    'GATE_TG_140': ('Cống_Rạch_Gốc', 'trang ghi HAI cống Rạch Gốc khác nhau: xã Tân Thành (1973) và Vàm Láng (1994)'),
}
AMBIGUOUS_WIKI = {'GATE_TG_095', 'GATE_TG_140'}
ESIA_URL = ('https://www.mard.gov.vn/PublishingImages/Thongbao/CPO%20Thuy%20loi/'
            '1.%20ESIA_TDA%20Dong%20Thap_VN.pdf#page=78')
TT23_URL = 'https://datafiles.chinhphu.vn/cpp/files/vbpq/2017/09/23-btnmt.pdf#page=22'
# ESIA table 2.4 is read from a local, untracked file: the report belongs to a World Bank project and the reuse terms
# of its coordinates are not confirmed.
def esia_table():
    path = ROOT / SOURCES['esia']
    rows = pd.read_csv(path, encoding='utf-8-sig', dtype=str).fillna('')
    return {r.annex_id: r for r in rows.itertuples() if r.annex_id}


# Open contradictions about what the surveyed point belongs to (owner finding 2026-12-05).
TYPE_CONFLICT = {
    'PL3-0281': 'ESIA ghi cống ngầm; danh mục 2026 ghi cống tròn; QĐ19/2022 nhắc cống hộp. Chưa rõ cùng một công trình.',
    'PL3-0282': 'ESIA ghi cống hở; danh mục 2026 ghi cống tròn. Chưa rõ cùng một công trình.',
    'PL3-0463': 'ESIA ghi cống ngầm kèm trạm bơm K1-Tân Hội; danh mục 2026 ghi cống tròn nội đồng. Chưa rõ cùng đối tượng.',
}
EXTRA_NOTE = {'PL3-0196': 'Giữ riêng với "Đầu Cả Cát" (ESIA I.3).',
              'PL3-0192': 'Phụ lục III còn có "Cống Bào Gốc" (loại nhỏ) cùng địa bàn: không gộp.'}
# Gazetteer degrees are VN-2000; used as WGS84 without conversion they are about 225 m off.
XA_LU_WGS84 = (10.815101, 105.333456)
DECISION_ORDER = {'APPROVE_VERIFIED': 0, 'REJECT_LOCATION': 1, 'REJECT_RECORD': 1, 'APPROVE_RESEARCH_DISPLAY': 2,
                  'KEEP_PENDING': 3}


def text(value):
    return '' if value is None or (isinstance(value, float) and math.isnan(value)) else str(value).strip()


def number(value):
    try:
        out = float(str(value).replace(',', '.'))
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def km(a, b):
    lat = math.radians((a[0] + b[0]) / 2)
    return math.hypot((a[0] - b[0]) * 111.32, (a[1] - b[1]) * 111.32 * math.cos(lat))


def sha(path):
    return hashlib.sha256((ROOT / path).read_bytes()).hexdigest()


def inside(point, rings):
    lat, lon = point
    hit = False
    for ring in rings:
        for (x1, y1), (x2, y2) in zip(ring, ring[1:]):
            if (y1 > lat) != (y2 > lat) and lon < (x2 - x1) * (lat - y1) / (y2 - y1) + x1:
                hit = not hit
    return hit


def boundary_rings():
    data = json.loads((ROOT / SOURCES['boundary']).read_text(encoding='utf-8'))
    rings = []
    for feature in data.get('features', [data]):
        geometry = feature.get('geometry') or feature
        polygons = geometry['coordinates'] if geometry['type'] == 'MultiPolygon' else [geometry['coordinates']]
        rings.extend([[(p[0], p[1]) for p in ring] for polygon in polygons for ring in polygon])
    return rings


def load():
    catalog = pd.read_csv(ROOT / SOURCES['catalog'], encoding='utf-8-sig', dtype=str)
    database = pd.read_csv(ROOT / SOURCES['database'], encoding='utf-8-sig')
    master = pd.read_excel(ROOT / SOURCES['master'], sheet_name='Master_All', dtype=str)
    review = pd.read_csv(ROOT / SOURCES['review'], encoding='utf-8-sig', dtype=str).fillna('')
    evidence = pd.read_csv(ROOT / SOURCES['evidence'], encoding='utf-8-sig', dtype=str).fillna('')
    osm = json.loads((ROOT / SOURCES['osm']).read_text(encoding='utf-8'))['elements']
    return catalog, database, master, review, evidence, osm


def build_entities(catalog, database, master, review):
    catalog = {r.gate_code: r for r in catalog.itertuples()}
    users = {r.gate_code: r for r in database.itertuples() if str(r.gate_code).startswith('DTG')}
    master_by_id = {r.record_id: r for r in master.itertuples()}
    entities, used = [], set()
    for row in review.itertuples():
        members = [m for m in row.source_gate_ids.split(';') if m]
        extra = PROPOSED_MEMBERS.get(row.review_id)
        if extra:
            members.append(extra)
        entities.append({'gate_id': row.review_id, 'members': members, 'name': row.gate_name_proposed,
                         'locality': row.locality_2026, 'review': row, 'scope': 'TIEN_GIANG'})
        used.update(members)
    for code, record in catalog.items():
        if code not in used:
            entities.append({'gate_id': code, 'members': [code], 'name': text(record.gate_name),
                             'locality': text(record.commune_district), 'review': None, 'scope': 'TIEN_GIANG'})
            used.add(code)
    for record_id, record in master_by_id.items():
        if record_id.startswith('PL3'):
            entities.append({'gate_id': record_id, 'members': [record_id], 'name': text(record.gate_name),
                             'locality': ' · '.join(x for x in (text(record.legacy_area), text(record.management_unit)) if x),
                             'review': None, 'scope': 'DONG_THAP_CU'})
    return entities, catalog, users, master_by_id


def gazetteer_degrees(point):
    """True for a whole degrees-minutes-seconds pair, the form the national gazetteer prints (VN-2000)."""
    return all(abs(point[k] * 3600 - round(point[k] * 3600)) < 0.01 for k in ('lat', 'lon'))


def candidates_for(entity, catalog, users, master_by_id):
    out = []
    for code in entity['members']:
        if code in users and code in master_by_id:
            r = master_by_id[code]
            lat, lon = number(r.latitude), number(r.longitude)
            if lat is None:
                lat, lon = float(users[code].lat), float(users[code].lon)
            status = text(r.coordinate_status)
            placeholder = abs(lat - 10.36) < 1e-6 and abs(lon - 106.37) < 1e-6
            out.append({'member': code, 'lat': lat, 'lon': lon, 'kind': 'PLACEHOLDER' if placeholder else status,
                        'source': text(r.source_1), 'url': text(r.source_url_1),
                        'method': text(r.coordinate_method) or status})
            # The point the application database actually holds may differ from the workbook (placeholder rows).
            if code in users and not placeholder and abs(float(users[code].lat) - 10.36) < 1e-6 \
                    and abs(float(users[code].lon) - 106.37) < 1e-6:
                out.append({'member': code, 'lat': 10.36, 'lon': 106.37, 'kind': 'PLACEHOLDER',
                            'source': 'CSDL/GIS ứng dụng (public.irrigation_gate)', 'url': '',
                            'method': 'tọa độ giữ chỗ trong dữ liệu ứng dụng'})
            if number(r.candidate_latitude) is not None:
                out.append({'member': code, 'lat': number(r.candidate_latitude), 'lon': number(r.candidate_longitude),
                            'kind': 'LOCALITY_CANDIDATE', 'source': text(r.source_1), 'url': text(r.source_url_1),
                            'method': status})
        elif code in catalog:
            r = catalog[code]
            if number(r.lat_wgs84) is not None:
                out.append({'member': code, 'lat': number(r.lat_wgs84), 'lon': number(r.lon_wgs84),
                            'kind': 'CATALOG_PLUS_CODE', 'source': 'Bảng tổng hợp cống người dùng cung cấp (plus code)',
                            'url': text(r.legal_source_url), 'method': f'plus code {text(r.plus_code)}; cách ghim không nêu'})
        elif code in master_by_id:
            r = master_by_id[code]
            if number(r.latitude) is not None:
                out.append({'member': code, 'lat': number(r.latitude), 'lon': number(r.longitude),
                            'kind': text(r.coordinate_status), 'source': text(r.source_2) or text(r.source_1),
                            'url': text(r.source_url_2) or text(r.source_url_1),
                            'method': text(r.coordinate_method) or text(r.coordinate_status)})
    return out


def score(entity, points, catalog, master_by_id, evidence_rows, osm_hits, in_boundary):
    review = entity['review']
    ids = entity['members']
    primary = ids[0]
    usable = [p for p in points if p['kind'] not in ('PLACEHOLDER', 'LOCALITY_CANDIDATE')]
    placeholder = any(p['kind'] == 'PLACEHOLDER' for p in points)
    if placeholder:
        usable = []
    spread = max((km((a['lat'], a['lon']), (b['lat'], b['lon'])) for a in usable for b in usable), default=0.0)
    status_source = review.coordinate_status_source if review is not None else ''
    conflict = status_source == 'CONFLICT' or spread > 1.0
    hold = review is not None and review.identity_review == 'HOLD_IDENTITY_CROSSWALK'
    engineering = any(p['kind'] in ('direct_engineering_source_converted', 'direct_official_gazetteer') for p in usable)
    two_sources = len(usable) >= 2 and spread <= 0.2
    osm = osm_hits.get(entity['gate_id'])
    # A monitoring or sampling point is never evidence of where the structure itself stands.
    near_evidence = [e for e in evidence_rows if e['distance_km'] is not None and e['distance_km'] <= 0.3
                     and 'MEASUREMENT' not in e['type']]
    unproven = review is not None and review.proposed_decision == 'CHO_XAC_MINH_TOA_DO'

    # A design point of a pump-and-culvert cluster represents the planned works, not the culvert centre.
    cluster = bool(points) and any(m in esia_table() for m in ids)
    gazetteer = 'PL3-0304' in ids
    type_conflict = next((TYPE_CONFLICT[m] for m in ids if m in TYPE_CONFLICT), '')
    esia = next((esia_table()[m] for m in ids if m in esia_table()), None)
    if esia is not None and esia.match == 'TEN_TRUNG_THONG_SO_LECH':
        type_conflict = type_conflict or 'Chỉ trùng tên: thông số thiết kế ESIA khác công trình trong Phụ lục III.'
    if cluster or gazetteer:
        engineering = False
    # A. identity (25)
    if placeholder or hold:
        a = 5
    elif type_conflict or gazetteer:
        a = 15
    elif entity['scope'] == 'DONG_THAP_CU' and primary.startswith('PL3'):
        r = master_by_id[primary]
        a = 25 if text(r.legacy_area) and (text(r.aperture_m) or text(r.year_built)) else 15
    elif review is not None and 'PL2' in review.new_documentary_evidence:
        a = 25
    else:
        a = 15 if entity['locality'] else 5
    # B. coordinate (30)
    if not usable or conflict:
        b = 0
    elif engineering:
        b = 30
    elif (two_sources or osm) and not unproven:
        b = 20
    else:
        b = 10
    # C. source quality (20): quality of the coordinate source; of the record source when there is no coordinate.
    if engineering or cluster or gazetteer:
        c = 20
    elif not usable:
        c = 15 if entity['scope'] == 'DONG_THAP_CU' or review is not None else 5
    elif any(p['member'].startswith('DTG') for p in usable):
        c = 15
    else:
        c = 10
    # D. geographic consistency (15)
    if not usable or conflict:
        d = 0
    elif not all(in_boundary(p) for p in usable):
        d = 5
    else:
        d = 15 if near_evidence else 10
    # E. independent corroboration (10)
    if usable and not conflict and (osm or (two_sources and near_evidence)):
        e = 10
    elif (two_sources or near_evidence or any(m in WIKI and m not in AMBIGUOUS_WIKI for m in ids)) and not placeholder:
        e = 5
    else:
        e = 0
    if type_conflict or gazetteer:
        e = min(e, 0)
    return {'cluster': cluster, 'gazetteer': gazetteer, 'type_conflict': type_conflict,
            'datum': bool(usable) and any(p['member'].startswith('DTG') and gazetteer_degrees(p) for p in usable),
            'A': a, 'B': b, 'C': c, 'D': d, 'E': e, 'total': a + b + c + d + e, 'usable': usable,
            'conflict': conflict, 'hold': hold, 'placeholder': placeholder, 'spread_km': round(spread, 2),
            'engineering': engineering, 'osm': osm, 'unproven': unproven}


def decide(entity, s):
    """Proposal only. Score never replaces the mandatory conditions."""
    review = entity['review']
    if s['placeholder']:
        return 'REJECTED', 'REJECT_LOCATION', 'KHÔNG'
    prior = review is not None and review.proposed_decision == 'DUYET_HIEN_THI_CO_DIEU_KIEN'
    mandatory = s['A'] == 25 and s['B'] >= 20 and not s['conflict'] and not s['hold']
    if s['unproven']:
        return 'REVIEW', 'KEEP_PENDING', 'CHƯA'
    if s['type_conflict']:
        return 'REVIEW', 'KEEP_PENDING', 'CHƯA'
    if s['gazetteer']:
        return 'REVIEW', 'KEEP_PENDING', 'CÓ ĐIỀU KIỆN (bí danh Xả Lũ/Xã Lũ và hệ quy chiếu chưa xác nhận)'
    if s['cluster']:
        return 'REVIEW', 'APPROVE_RESEARCH_DISPLAY', 'CÓ ĐIỀU KIỆN (điểm đại diện cụm cống và trạm bơm; quyền công bố ESIA chưa xác nhận)'
    if s['total'] >= 85 and mandatory:
        return 'VERIFIED', 'APPROVE_VERIFIED', 'CÓ'
    if s['total'] >= 60 and s['usable'] and not s['conflict']:
        return 'REVIEW', 'APPROVE_RESEARCH_DISPLAY', 'CÓ'
    if prior and s['usable'] and not s['conflict']:
        return 'REVIEW', 'KEEP_PENDING', 'CÓ ĐIỀU KIỆN (tệp xét duyệt của bạn đề xuất; điểm dưới 60)'
    return 'REVIEW', 'KEEP_PENDING', 'CHƯA'


def summary_text(entity, s):
    parts = []
    if s['placeholder']:
        parts.append('Tọa độ giữ chỗ 106,37/10,36; chỉ bác bỏ tọa độ, giữ hồ sơ.')
    elif s['conflict']:
        parts.append(f'Tọa độ mâu thuẫn (chênh {s["spread_km"]} km); chưa chọn điểm.' if s['spread_km'] > 0.2
                     else 'Tọa độ mâu thuẫn hoặc trùng với công trình khác; chưa chọn điểm.')
    elif s['cluster'] or s['gazetteer']:
        pass
    elif s['engineering']:
        parts.append('Tọa độ kỹ thuật/địa danh chính thức ghi trong bảng tổng hợp; chưa mở lại tài liệu gốc, '
                     'nên mở PDF trước khi duyệt (phép chuyển VN-2000 kiểm lại lệch dưới 1 m).')
    elif s['unproven']:
        parts.append('Điểm hiện có chưa chứng minh là tim công trình (tệp xét duyệt: chờ xác minh tọa độ).')
    elif s['usable']:
        parts.append(f'{len(s["usable"])} điểm nguồn, chênh {s["spread_km"]} km.' if len(s['usable']) > 1
                     else 'Một điểm nguồn gần đúng.')
    else:
        parts.append('Chưa có tọa độ.')
    gate_id = entity['gate_id']
    if s['cluster']:
        esia = next(esia_table()[m] for m in entity['members'] if m in esia_table())
        parts.append(f'ESIA 2019 bảng 2.4 mục {esia.item}: điểm thiết kế'
                     f'{" của cụm cống và trạm bơm" if esia.with_pump_station == "Y" else " của cống"}, chưa phải vị trí hoàn công. '
                     f'{esia.note}.')
    if s['type_conflict']:
        parts.append(s['type_conflict'])
    if s['gazetteer']:
        parts.append('TT23/2017 trang in 21 ghi "cống Xả Lũ", nhóm đối tượng thủy văn, tọa độ vị trí tương đối '
                     '10°48′58″ B 105°19′54″ Đ trên bản đồ VN-2000; đổi sang WGS84 lệch khoảng 225 m.')
    if gate_id in EXTRA_NOTE:
        parts.append(EXTRA_NOTE[gate_id])
    if s['datum']:
        parts.append('Điểm là độ-phút-giây từ danh mục địa danh: có thể là VN-2000 chưa đổi (lệch khoảng 225 m).')
    if s['osm']:
        parts.append(f'OpenStreetMap có "{s["osm"]["name"]}" cách {s["osm"]["m"]} m.')
    if s['hold']:
        parts.append('Danh tính chưa đối chiếu xong.')
    if entity['review'] is not None and entity['review'].new_documentary_evidence:
        parts.append(entity['review'].new_documentary_evidence.split(';')[0].strip() + '.')
    return ' '.join(parts)


def detail_of(entity, catalog, master_by_id):
    """Stated technical facts of a structure, each with the table it comes from. Missing stays missing."""
    facts = {}
    for member in entity['members']:
        if member in catalog:
            r, source = catalog[member], 'Bảng tổng hợp cống Tiền Giang (người dùng cung cấp)'
            pairs = [('Loại', r.structure_type), ('Quy mô', r.scale_category), ('Số khoang', r.bay_count),
                     ('Khẩu độ (m)', r.aperture_width_m), ('Cao trình ngưỡng (m)', r.sill_elevation_m),
                     ('Diện tích phục vụ (ha)', r.service_area_ha), ('Năm xây', r.year_built),
                     ('Vùng dự án', r.project_zone)]
        elif member in master_by_id and member.startswith('PL3'):
            r, source = master_by_id[member], 'Phụ lục III QĐ 20/2025 (Đồng Tháp cũ)'
            pairs = [('Đề mục', r.section), ('Khẩu độ (m)', r.aperture_m), ('Chiều dài (m)', r.length_m),
                     ('Cao trình đáy (m)', r.bottom_elevation_m), ('Diện tích phục vụ (ha)', r.service_area_ha),
                     ('Năm xây', r.year_built), ('Đơn vị quản lý', r.management_unit)]
        else:
            continue
        for label, value in pairs:
            if text(value) and label not in facts:
                facts[label] = {'value': text(value), 'source': source}
    return facts


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    DERIVED.mkdir(parents=True, exist_ok=True)
    catalog_df, database, master, review, evidence, osm = load()
    entities, catalog, users, master_by_id = build_entities(catalog_df, database, master, review)
    rings = boundary_rings()
    # The boundary file covers one province only; use it solely where it contains known project points.
    covered = sum(inside((float(r.lat), float(r.lon)), rings) for r in database.itertuples())

    def in_boundary(p):
        box = 9.95 <= p['lat'] <= 10.98 and 105.15 <= p['lon'] <= 106.85
        return box if covered < len(database) // 2 else inside((p['lat'], p['lon']), rings)

    osm_points = []
    for element in osm:
        name = element.get('tags', {}).get('name', '')
        centre = element.get('center', element)
        if name.startswith(('Cống', 'Âu')):
            osm_points.append((name, centre['lat'], centre['lon'], f'{element["type"]}/{element["id"]}'))

    register, decisions, scores, layer = [], [], [], []
    branches = {}
    mapping = pd.read_csv(ROOT / SOURCES['mapping'], encoding='utf-8-sig', dtype=str).fillna('')
    for r in mapping.itertuples():
        for member in r.member_gate_codes.split(';'):
            if r.river_branch:
                branches[member] = r.river_branch

    def add_evidence(gate_id, member, kind, lat, lon, method, source, url, locator, confidence, note):
        evidence_id = f'R{len(register) + 1:05d}'
        register.append({'evidence_id': evidence_id, 'gate_id': gate_id, 'member_code': member, 'evidence_type': kind,
                         'latitude': '' if lat is None else round(lat, 6), 'longitude': '' if lon is None else round(lon, 6),
                         'method': method, 'source_title': source, 'url': url, 'locator': locator,
                         'confidence': confidence, 'accessed': ACCESSED, 'note': note})
        return evidence_id

    for entity in entities:
        gate_id, row = entity['gate_id'], entity['review']
        points = candidates_for(entity, catalog, users, master_by_id)
        # a new candidate only where name, locality and design dimensions all agree
        match = esia_table().get(gate_id)
        if not points and match is not None and match.match == 'KHOP_TEN_VA_THONG_SO':
            points = [{'member': gate_id, 'lat': float(match.lat_wgs84), 'lon': float(match.lon_wgs84),
                       'kind': 'ESIA_DESIGN_POINT', 'source': 'ESIA 2019 bảng 2.4', 'url': ESIA_URL,
                       'method': 'VN-2000 TM-3 chuyển sang WGS84'}]
        evidence_ids = [add_evidence(gate_id, p['member'], 'COORDINATE_CANDIDATE', p['lat'], p['lon'], p['method'],
                                     p['source'], p['url'], p['kind'],
                                     'REJECTED' if p['kind'] == 'PLACEHOLDER' else 'UNVERIFIED', '')
                        for p in points]
        usable = [p for p in points if p['kind'] not in ('PLACEHOLDER', 'LOCALITY_CANDIDATE')]
        supplied = []
        for e in evidence.itertuples():
            if not set(e.related_gate_ids.split(';')) & set(entity['members']):
                continue
            lat, lon = number(e.latitude), number(e.longitude)
            distance = min((km((lat, lon), (p['lat'], p['lon'])) for p in usable), default=None) if lat else None
            supplied.append({'id': e.evidence_id, 'distance_km': distance, 'type': e.object_type})
            evidence_ids.append(add_evidence(
                gate_id, '', f'OWNER_{e.object_type}', lat, lon, e.original_crs, e.object_name, e.source_url,
                f'{e.evidence_id}; {e.source_location}', e.verification,
                e.use + ('' if distance is None else f'; cách điểm cống gần nhất {distance * 1000:.0f} m')))
        osm_hits = {}
        for name, lat, lon, osm_id in osm_points:
            distance = min((km((lat, lon), (p['lat'], p['lon'])) for p in usable), default=9e9)
            if distance <= 0.1:
                osm_hits[gate_id] = {'name': name, 'm': round(distance * 1000)}
                evidence_ids.append(add_evidence(gate_id, '', 'OSM_FEATURE', lat, lon, 'OpenStreetMap', name,
                                                 f'https://www.openstreetmap.org/{osm_id}', osm_id, 'COMMUNITY_MAP',
                                                 'ODbL © OpenStreetMap contributors'))
        for member in entity['members']:
            if member in WIKI:
                page, note = WIKI[member]
                evidence_ids.append(add_evidence(gate_id, member, 'COMMUNITY_WIKI_ATTRIBUTES', None, None,
                                                 'đọc trang', f'Gò Công Wiki: {page.replace("_", " ")}',
                                                 f'https://wiki.gocong.org/{page}', 'nội dung trang', 'COMMUNITY', note))
        if row is not None:
            evidence_ids.append(add_evidence(gate_id, '', 'OWNER_REVIEW_FILE', None, None, 'tệp xét duyệt người dùng gửi',
                                             row.new_documentary_evidence or row.reason_original,
                                             row.new_source_url or row.source_url_original, 'gate_master_review_20261205',
                                             'PROPOSAL', row.reason_original))
        if gate_id in esia_table():
            e = esia_table()[gate_id]
            evidence_ids.append(add_evidence(
                gate_id, gate_id, 'ESIA_ORIGINAL_VN2000', float(e.lat_wgs84), float(e.lon_wgs84),
                f'VN-2000 TM-3 EPSG:5897 X={e.x_vn2000_m}; Y={e.y_vn2000_m}; WGS84 là điểm chuyển đổi',
                'ESIA tiểu dự án Đồng Tháp 2019 (bản tiếng Anh), bảng 2.4 và 1.2', ESIA_URL,
                f'mục {e.item}; trang 80-82 và 34-36', f'READ_{ACCESSED}; {e.match}',
                f'Thiết kế: khẩu độ {e.design_aperture_m} m, dài {e.design_length_m} m, đáy {e.design_bottom_m} m. {e.note}'))
        if gate_id == 'PL3-0304':
            evidence_ids.append(add_evidence(
                gate_id, gate_id, 'GAZETTEER_ENTRY_READ', 10.816111, 105.331667, 'độ-phút-giây trên bản đồ VN-2000',
                'TT23/2017/TT-BTNMT: cống Xả Lũ, nhóm TV, P. An Lạc, TX Hồng Ngự', TT23_URL, 'trang in 21',
                'READ_2026-12-05', 'sha256 d319a2b23492cd53434b5c679081c35321b26964da44a0aefc63eb14aa6bdd17'))
            evidence_ids.append(add_evidence(
                gate_id, gate_id, 'DERIVED_WGS84_CANDIDATE', *XA_LU_WGS84, 'VN-2000 sang WGS84, 7 tham số',
                'Tính từ điểm TT23', TT23_URL, 'tính toán', 'CANDIDATE', 'Không ghi đè tọa độ nguồn.'))
        s = score(entity, points, catalog, master_by_id, supplied, osm_hits, in_boundary)
        group, decision, display = decide(entity, s)
        current = s['usable'][0] if s['usable'] else None
        placeholder_point = next((p for p in points if p['kind'] == 'PLACEHOLDER'), None)
        shown_current = placeholder_point or current or (s['usable'][0] if s['usable'] else None)
        proposed = current if current and not s['conflict'] else None
        flags = [text(catalog[m].location_status) + ('/CỜ_27_ĐẦU_MỐI' if text(catalog[m].is_verified_27_headworks) == 'True' else '')
                 for m in entity['members'] if m in catalog]
        flags += [text(master_by_id[m].coordinate_status) for m in entity['members'] if m in master_by_id]
        if row is not None and row.coordinate_status_source:
            flags.append(row.coordinate_status_source)
        primary_source = next((p['url'] or p['source'] for p in s['usable']), '')
        if row is not None and not primary_source:
            primary_source = row.new_source_url or row.source_url_original
        if not primary_source:
            member = entity['members'][0]
            primary_source = (text(catalog[member].legal_source_url) if member in catalog
                              else text(master_by_id[member].source_1) if member in master_by_id else '')
        branch = next((branches[m] for m in entity['members'] if m in branches), '')
        named = branch.split(' (gid')[0] if ' (gid' in branch and not branch.startswith(('(', 'không')) else ''
        river = f'Gần {named} theo GRIT; chưa phải liên kết thủy lực' if named else ''
        decisions.append({
            'gate_id': gate_id, 'gate_name': entity['name'], 'locality': entity['locality'], 'river_or_canal': river,
            'current_status': ' | '.join(dict.fromkeys(f for f in flags if f)),
            'current_lat': round(shown_current['lat'], 6) if shown_current else '',
            'current_lon': round(shown_current['lon'], 6) if shown_current else '',
            'proposed_lat': XA_LU_WGS84[0] if s['gazetteer'] else round(proposed['lat'], 6) if proposed and group != 'REJECTED' else '',
            'proposed_lon': XA_LU_WGS84[1] if s['gazetteer'] else round(proposed['lon'], 6) if proposed and group != 'REJECTED' else '',
            'score': s['total'], 'proposed_group': group, 'proposed_decision': decision,
            'research_display_recommendation': display, 'evidence_summary': summary_text(entity, s),
            'primary_source': primary_source, 'evidence_id': ';'.join(evidence_ids),
            'owner_decision': '', 'owner_note': ''})
        scores.append({'gate_id': gate_id, 'member_codes': ';'.join(entity['members']), 'scope': entity['scope'],
                       'A_identity_25': s['A'], 'B_coordinate_30': s['B'], 'C_source_20': s['C'],
                       'D_geography_15': s['D'], 'E_independent_10': s['E'], 'total': s['total'],
                       'conflict': s['conflict'], 'identity_hold': s['hold'], 'candidate_spread_km': s['spread_km'],
                       'public_display_decision': 'CHỜ OWNER', 'research_display': display,
                       'spatial_analysis_use': 'KHÔNG (chưa xác minh liên kết thủy lực)', 'dss_use': 'KHÔNG'})
        point = placeholder_point or current
        if s['gazetteer']:
            point = {'lat': XA_LU_WGS84[0], 'lon': XA_LU_WGS84[1]}
        layer.append({'gate_id': gate_id, 'members': entity['members'], 'name': entity['name'],
                      'locality': entity['locality'], 'scope': entity['scope'], 'river': decisions[-1]['river_or_canal'],
                      'lat': point['lat'] if point else None, 'lon': point['lon'] if point else None,
                      'has_conflict': s['conflict'], 'placeholder': s['placeholder'], 'score': s['total'],
                      'proposed_group': group, 'proposed_decision': decision, 'display_recommendation': display,
                      # reuse terms of the ESIA report are not stated: staff only until the owner confirms
                      'publication': 'UNCONFIRMED' if s['cluster'] else 'PUBLIC',
                      'members_detail': detail_of(entity, catalog, master_by_id),
                      'evidence': summary_text(entity, s), 'source': primary_source if primary_source.startswith('http') else ''})

    order = sorted(range(len(decisions)), key=lambda i: (
        decisions[i]['current_lat'] == '', DECISION_ORDER[decisions[i]['proposed_decision']],
        -decisions[i]['score'], decisions[i]['gate_id']))
    decisions = [decisions[i] for i in order]
    # Manual review needed: anything with a coordinate (approve, add, resolve conflict, reject) or an identity hold.
    priority = [d for d in decisions if d['current_lat'] != '' or d['proposed_decision'] != 'KEEP_PENDING']

    def write(name, rows):
        with (OUT / name).open('w', encoding='utf-8-sig', newline='') as handle:
            writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)

    existing = OUT / 'gate_review_decisions.csv'
    if existing.exists():
        with existing.open(encoding='utf-8-sig', newline='') as handle:
            if any(r.get('owner_decision', '').strip() for r in csv.DictReader(handle)):
                raise SystemExit('gate_review_decisions.csv already holds reviewed decisions; not overwriting.')
    write('gate_review_decisions.csv', decisions)
    write('gate_review_priority.csv', priority)
    write('gate_evidence_register.csv', register)
    write('gate_scores.csv', scores)
    candidates = [r for r in register if r['evidence_type'] in
                  ('COORDINATE_CANDIDATE', 'ESIA_ORIGINAL_VN2000', 'GAZETTEER_ENTRY_READ', 'DERIVED_WGS84_CANDIDATE')]
    write('gate_coordinate_candidates.csv', candidates)
    write('gate_displayable.csv', [{k: d[k] for k in ('gate_id', 'gate_name', 'locality', 'score', 'proposed_decision',
                                                        'research_display_recommendation', 'proposed_lat', 'proposed_lon')}
                                   for d in decisions if d['research_display_recommendation'].startswith('CÓ')])
    open_items = [d for d in decisions if d['current_lat'] != '' and d['proposed_decision'] == 'KEEP_PENDING'
                  and not d['research_display_recommendation'].startswith('CÓ')]
    write('gate_open_conflicts.csv', [{k: d[k] for k in ('gate_id', 'gate_name', 'locality', 'current_status',
                                                           'evidence_summary')} for d in open_items])

    count = lambda rows, key, value: sum(r[key] == value for r in rows)
    pl3 = master[master.record_id.str.startswith('PL3')]
    duplicate_key = ['gate_name', 'legacy_area', 'aperture_m', 'length_m', 'year_built', 'bottom_elevation_m', 'service_area_ha']
    summary = {
        'source_records': {'catalog_tien_giang': len(catalog), 'user_database_points': len(users),
                           'pl3_dong_thap_cu': len(pl3), 'total': len(catalog) + len(users) + len(pl3)},
        'distinct_structures_proposed': len(decisions),
        'pl3_rows_with_identical_attributes': int(pl3.duplicated(duplicate_key, keep=False).sum()),
        'tien_giang_repeated_names': int(sum(1 for e in entities if e['scope'] == 'TIEN_GIANG'
                                             and sum(f['name'] == e['name'] and f['scope'] == 'TIEN_GIANG' for f in entities) > 1)),
        'with_coordinate': sum(x['lat'] is not None and not x['placeholder'] for x in layer),
        'without_coordinate': sum(x['lat'] is None for x in layer),
        'placeholder_only': sum(x['placeholder'] for x in layer),
        'multiple_candidates': sum(len({(r['latitude'], r['longitude']) for r in register
                                        if r['gate_id'] == x['gate_id'] and r['evidence_type'] == 'COORDINATE_CANDIDATE'}) > 1
                                   for x in layer if x['lat'] is not None),
        'conflicts': sum(x['has_conflict'] for x in layer),
        'verified_by_owner': 0,
        'proposed': {k: count(decisions, 'proposed_decision', k) for k in DECISION_ORDER},
        'conditional_display_below_60': sum(d['research_display_recommendation'].startswith('CÓ ĐIỀU KIỆN') for d in decisions),
        'priority_rows': len(priority),
        'mappable_if_recommendations_approved': sum(d['research_display_recommendation'].startswith('CÓ') for d in decisions),
        'source_sha256': {k: sha(v) for k, v in SOURCES.items()},
    }
    (OUT / 'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
    version = hashlib.sha256((OUT / 'gate_review_decisions.csv').read_bytes()).hexdigest()
    (OUT / 'package_manifest.json').write_text(json.dumps({
        'decisions_sha256_blank': version,
        'rows': {d['gate_id']: {k: str(d[k]) for k in ('current_status', 'current_lat', 'current_lon', 'proposed_lat',
                                                       'proposed_lon', 'proposed_decision', 'evidence_id')}
                 for d in decisions}}, ensure_ascii=False), encoding='utf-8')
    body = json.dumps({'package': version, 'gates': layer}, ensure_ascii=False, separators=(',', ':'))
    (DERIVED / 'gates.json').write_text(body, encoding='utf-8')
    (DERIVED / 'manifest.json').write_text(json.dumps({'sha256': hashlib.sha256(body.encode('utf-8')).hexdigest(),
                                                       'package': version}), encoding='utf-8')
    print(json.dumps({k: v for k, v in summary.items() if k != 'source_sha256'}, ensure_ascii=False, indent=1))


if __name__ == '__main__':
    main()
