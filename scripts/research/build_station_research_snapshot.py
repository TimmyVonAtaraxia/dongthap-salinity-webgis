"""Build the versioned research snapshot for the station catalogue and the Expanded interpolation layer.

Owner decision 04/12/2026: for RESEARCH use, VERIFIED, APPROXIMATE and reasonably founded PENDING coordinates and
PROVISIONAL river links may be used. This does not verify anything: every original quality flag is kept. REJECTED
coordinates are never used. station_location_v5 and every locked asset are read only.

Inputs are project files (no database is read). Outputs:
  data/metadata/stations/station_location_research_v1_20261204/station_location_research_v1.csv   (coordinates, reviewable)
  data/derived/station_research_v1_20261204/  (observations and derived artefacts; git-ignored: restricted values inside)
"""
from __future__ import annotations

import csv
import gzip
import hashlib
import heapq
import json
import math
import re
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'scripts/data_acquisition'))
sys.path.insert(0, str(ROOT / 'outputs/spatial/spatial_audit_20261201'))
import audit_coverage as ac  # noqa: E402  (GPKG reader, read only)
import station_entity_model as model  # noqa: E402
import station_geometry_check as gc  # noqa: E402

VERSION = 'STATION_RESEARCH_V2_20261204'
R5 = ROOT / 'outputs/data_acquisition_20261203/round5'
OUT = ROOT / 'data/derived/station_research_v2_20261204'
LOC_DIR = ROOT / 'data/metadata/stations/station_location_research_v2_20261204'
GPKG = ROOT / 'outputs/spatial/grit_delta_network_20261029/grit_lower_mekong_subset.gpkg'
OUTLETS = ROOT / 'outputs/spatial/grit_delta_network_20261029/audit.json'
PROVINCE = ROOT / 'data/raw/spatial/boundaries/dong_thap_boundary.geojson'
V5 = model.V5
SNAP_MAX_KM, ROUTE_TOL_KM, NEAR_PROVINCE_KM = 2.0, 3.0, 3.0
# datasets that are not served at all (deferred for rights, or internal-only by earlier decision)
EXCLUDED_DATASETS = {'jica_wup2004_table4_6': 'DEFERRED: no basis for use', 'xman_bulletins': 'DEFERRED: no basis for use',
                     'nammangthit_siwrp_week03_2026': 'DEFERRED: no basis for use',
                     'worldbank_p153544_batri': 'INTERNAL_RESEARCH_ONLY: no redistribution or public API'}
PUBLIC_RIGHTS = {'CC BY 4.0', 'CC0'}
CITATIONS = {'gfz_4_4_2024_004': 'Apel, H. (2024), GFZ Data Services, doi:10.5880/GFZ.4.4.2024.004, CC BY 4.0',
             'gfz_4_4_2024_004_daily_derived': 'Cực đại ngày do nhóm dẫn xuất từ doi:10.5880/GFZ.4.4.2024.004 (CC BY 4.0), đã chỉnh sửa',
             'bdj_e105314_static': 'Seleznev và cộng sự (2023), Biodiversity Data Journal 11:e105314, doi:10.3897/BDJ.11.e105314, CC0'}
# river system -> source branch labels; the reference outlet gives one distance system per system
SYSTEMS = {'CUA_TIEU_SONG_TIEN': ('Cửa Tiểu – Sông Tiền', ('Sông Tiền', 'Cửa Tiểu'), 'cua_tieu'),
           'CUA_DAI': ('Cửa Đại', ('Cửa Đại',), 'cua_dai'), 'HAM_LUONG': ('Hàm Luông', ('Hàm Luông',), 'ham_luong'),
           'CO_CHIEN': ('Cổ Chiên', ('Cổ Chiên',), 'co_chien'), 'SONG_HAU': ('Sông Hậu', ('Sông Hậu',), None),
           'BA_LAI': ('Ba Lai', ('Ba Lai',), None), 'MANG_THIT': ('Sông Măng Thít', ('Sông Măng Thít',), None), 'VAM_CO_TAY': ('Vàm Cỏ Tây', ('Vàm Cỏ Tây',), None)}
# Branch links added 04/12 (owner allows founded PROVISIONAL links for research). Evidence is the v5 reviewer note, the
# station master and the GRIT snap. station -> (branch, anchor block reason or '', evidence)
PROVISIONAL_LINKS = {
    'CAU_KIM_SON': ('Sông Tiền', '', 'cách sông Mỹ Tho 0,74 km; km mạng 58,5 khớp nguồn 60; tọa độ là vị trí cống Rạch Gầm (đại diện)'),
    'CAU_PHU_PHONG': ('Sông Tiền', '', 'cách sông Mỹ Tho 0,86 km; km mạng 62,3 khớp nguồn 64; tọa độ là vị trí cống Phú Phong (đại diện)'),
    'CAU_XOAI_HOT': ('Sông Tiền', '', 'cách sông Mỹ Tho 0,46 km; km mạng 51,6 khớp nguồn 53; cầu trên rạch, đại diện cửa rạch'),
    'CONG_VIEN_LAC_HONG_PHUONG_1_THANH_PHO_MY_THO': ('Sông Tiền', 'IDENTITY_UNRESOLVED', 'km 46,0 khớp nguồn; có thể cùng trạm với cửa rạch Bảo Định (chưa quyết)'),
    'CONG_VIEN_THU_KHOA_HUAN_PHUONG_1_THANH_PHO_MY_THO': ('Sông Tiền', 'IDENTITY_UNRESOLVED', 'danh mục gộp với Lạc Hồng; chưa quyết bí danh'),
    'RACH_MUONG': ('Cửa Trung', 'CHANNEL_NOT_IN_NETWORK', 'GRIT không tách sông Cửa Trung; ràng buộc v5: không nối vào tuyến Cửa Tiểu hay Cửa Đại'),
    'MY_DIEN': ('Soài Rạp', 'NO_OTHER_STATION_ON_RIVER', 'station master ghi Soài Rạp; mốc gần trạm, cách GRIT 1,89 km'),
    'TAN_AN_CAU_TAN_AN_TP_TAN_AN_75KM': ('Vàm Cỏ Tây', '', 'cách sông Vàm Cỏ Tây 0,78 km; tên nguồn ghi 75 km'),
    'CAU_TAN_AN_THANH_PHO_TAN_AN': ('Vàm Cỏ Tây', 'IDENTITY_UNRESOLVED', 'trùng điểm danh mục với mã 75 km'),
    'TUYEN_NHON': ('Vàm Cỏ Tây', '', 'trạm MRC 988108 cách sông Vàm Cỏ Tây 1,08 km; liên kết chuỗi theo tên'),
    'CAU_CHO_GAO': ('', 'ON_CANAL', 'cầu trên kênh Chợ Gạo, kênh không có trong GRIT (cách 5 km)'),
    'CAU_KINH_XANG_XA_SONG_THUAN_HUYEN_CHAU_THANH': ('', 'ON_CANAL', 'trên kênh Nguyễn Tấn Thành'),
    'VAM_NGUYEN_TAN_THANH': ('', 'ON_CANAL', 'cống âu trong kênh Nguyễn Tấn Thành; phía đo chưa rõ'),
    'PHA_THOI_LOC_XA_NGU_HIEP_HUYEN_CAI_LAY': ('', 'CHANNEL_UNCLEAR', 'bám nhánh phụ rộng 117 m, cách sông Tiền 2,45 km'),
}
BENCHMARK_UNITS = ('VAM_GIONG', 'HOADINH', 'TAN_MY_CHANH', 'CUARACHBAODINH', 'CAU_TRUONG_CHINH_TRI', 'CHOLACH')
BRAID_UNITS = ('CAU_TRUONG_CHINH_TRI',)
DISPLAY_NAMES = {'BEN_DO_XUAN_DONG': 'Bến đò Xuân Đông', 'CAU_CHO_GAO': 'Cầu Chợ Gạo', 'CONG_SO_1_ST': 'Cống số 1 Sông Tra', 'CONG_SO_3_ST': 'Cống số 3 Sông Tra', 'RACH_BANG': 'Rạch Bàng', 'RACH_MUONG': 'Rạch Mương', 'RACH_VACH': 'Rạch Vách', 'UB_XUAN_DONG_CU': 'UB Xuân Đông cũ', 'VAM_GIONG': 'Vàm Giồng', 'XUAN_HOA': 'Xuân Hòa', 'CAU_KIM_SON': 'Cầu Kim Sơn', 'CAU_PHU_PHONG': 'Cầu Phú Phong', 'CAU_TRUONG_CHINH_TRI': 'Cầu Trường Chính Trị', 'CAU_XOAI_HOT': 'Cầu Xoài Hột', 'DONG_TAM': 'Đồng Tâm', 'LONG_HAI': 'Long Hải', 'MY_DIEN': 'Mỹ Điền', 'TAN_MY_CHANH': 'Tân Mỹ Chánh', 'VAM_KENH': 'Vàm Kênh', 'VAM_NGUYEN_TAN_THANH': 'Vàm Nguyễn Tấn Thành', 'HOA_BINH': 'Hòa Bình', 'TRA_VINH': 'Trà Vinh', 'AN_THUAN': 'An Thuận', 'AN_DINH': 'An Định', 'BEN_TRAI': 'Bến Trại', 'LOC_THUAN': 'Lộc Thuận', 'HUNG_MY': 'Hưng Mỹ', 'TRA_KHA': 'Trà Kha', 'CAU_QUAN': 'Cầu Quan', 'LONG_PHU': 'Long Phú', 'TRAN_DE': 'Trần Đề', 'AN_NINH': 'An Ninh', 'BEN_LUC': 'Bến Lức', 'GANH_HAO': 'Gành Hào', 'GO_QUAO': 'Gò Quao', 'RACH_GIA': 'Rạch Giá', 'SOC_TRANG': 'Sóc Trăng', 'SONG_DOC': 'Sông Đốc', 'TAN_AN': 'Tân An', 'THANH_PHU': 'Thạnh Phú', 'XEO_RO': 'Xẻo Rô', 'XUAN_KHANH': 'Xuân Khánh', 'TUYEN_NHON': 'Tuyên Nhơn', 'CAU_NOI': 'Cầu Nổi', 'MYTHO': 'Mỹ Tho', 'CONG_VIEN_LAC_HONG_PHUONG_1_THANH_PHO_MY_THO': 'Công viên Lạc Hồng (Mỹ Tho)', 'CONG_VIEN_THU_KHOA_HUAN_PHUONG_1_THANH_PHO_MY_THO': 'Công viên Thủ Khoa Huân (Mỹ Tho)', 'CAU_KINH_XANG_XA_SONG_THUAN_HUYEN_CHAU_THANH': 'Cầu Kinh Xáng (Song Thuận)', 'PHA_THOI_LOC_XA_NGU_HIEP_HUYEN_CAI_LAY': 'Phà Thới Lộc (Ngũ Hiệp)', 'TAN_AN_CAU_TAN_AN_TP_TAN_AN_75KM': 'Cầu Tân An (mã 75 km)', 'CAU_TAN_AN_THANH_PHO_TAN_AN': 'Cầu Tân An (mã thứ hai)', 'MYTHUAN': 'Mỹ Thuận', 'TANCHAU': 'Tân Châu'}
norm = lambda x: re.sub(r'[^A-Z0-9]', '', str(x).upper())
sha = lambda p: hashlib.sha256(Path(p).read_bytes()).hexdigest()


def read_csv(path):
    with open(path, encoding='utf-8-sig', newline='') as stream:
        return list(csv.DictReader(stream))


# ------------------------------------------------------------------ province
def rings():
    geometry = json.loads(PROVINCE.read_text(encoding='utf-8'))['features'][0]['geometry']
    return [polygon[0] for polygon in geometry['coordinates']]


def inside(lon, lat, ring):
    hit = False
    for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1]):
        if (y1 > lat) != (y2 > lat) and lon < (x2 - x1) * (lat - y1) / (y2 - y1) + x1:
            hit = not hit
    return hit


def province_relation(lon, lat, polys):
    if any(inside(lon, lat, r) for r in polys):
        return 'INSIDE'
    return 'NEAR' if boundary_km(lon, lat, polys) <= NEAR_PROVINCE_KM else 'OUTSIDE'


def boundary_km(lon, lat, polys):
    sx, sy = 111.2 * math.cos(math.radians(lat)), 111.2
    best = math.inf
    for ring in polys:
        for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1]):
            ax, ay, bx, by = (x1 - lon) * sx, (y1 - lat) * sy, (x2 - lon) * sx, (y2 - lat) * sy
            dx, dy = bx - ax, by - ay
            t = 0.0 if dx == dy == 0 else max(0.0, min(1.0, -(ax * dx + ay * dy) / (dx * dx + dy * dy)))
            best = min(best, math.hypot(ax + t * dx, ay + t * dy))
    return best


# ------------------------------------------------------------------ network
def line_point(line, along_km):
    pts = line['pts']
    cum = [0.0]
    for a, b in zip(pts, pts[1:]):
        cum.append(cum[-1] + ac.km(*a, *b))
    target = along_km / line['length_km'] * cum[-1] if line['length_km'] else 0.0
    for i in range(len(pts) - 1):
        if cum[i + 1] >= target:
            t = 0.0 if cum[i + 1] == cum[i] else (target - cum[i]) / (cum[i + 1] - cum[i])
            a, b = pts[i], pts[i + 1]
            return i, (a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1]))
    return len(pts) - 2, tuple(pts[-1])


class Graph:
    """GRIT lines split at the anchor snap points, so shortest paths carry their own geometry."""

    def __init__(self, lines, cuts):
        self.adj = defaultdict(list)
        for li, line in enumerate(lines):
            stops = sorted(cuts.get(li, {}).items(), key=lambda item: item[1])     # {key: along_km}
            chain = [(('N', line['up']), 0.0)] + [(('P', key), along) for key, along in stops] + [(('N', line['down']), line['length_km'])]
            for (a, ka), (b, kb) in zip(chain, chain[1:]):
                ia, pa = line_point(line, ka)
                ib, pb = line_point(line, kb)
                geom = [list(pa)] + [list(p) for p in line['pts'][ia + 1:ib + 1]] + [list(pb)]
                weight = max(kb - ka, 1e-6)
                self.adj[a].append((b, weight, geom))
                self.adj[b].append((a, weight, geom[::-1]))

    def from_source(self, source):
        dist, prev, queue = {source: 0.0}, {}, [(0.0, 0, source)]
        tick = 0
        while queue:
            d, _, node = heapq.heappop(queue)
            if d > dist[node]:
                continue
            for other, weight, geom in self.adj[node]:
                nd = d + weight
                if nd < dist.get(other, math.inf):
                    dist[other], prev[other] = nd, (node, geom)
                    tick += 1
                    heapq.heappush(queue, (nd, tick, other))
        return dist, prev

    @staticmethod
    def path(prev, source, target):
        geom, node = [], target
        while node != source:
            node, piece = prev[node]
            geom = piece + geom[1:] if geom else list(piece)
        return [[round(x, 6), round(y, 6)] for x, y in geom]


# ------------------------------------------------------------------ time series
PREP = ROOT / 'data/staging/sondoc_research_20261204'


def build_series(out, obs, mrc):
    """One gzip CSV (time,value) per series, at source resolution; times are local (UTC+7) except where noted."""
    out.mkdir(parents=True, exist_ok=True)
    (out / '.gitignore').write_text('*' + chr(10), encoding='utf-8')
    meta = []

    def add(sid, label, series, unit, resolution, kind, source, licence, rights, point='', note=''):
        series = series.dropna()
        series = series[~series.index.duplicated()].sort_index()
        name = f'series_{sid}.csv.gz'
        stamp = '%Y-%m-%d' if resolution == 'daily' else '%Y-%m-%dT%H:%M'
        pd.DataFrame({'time': series.index.strftime(stamp), 'value': series.to_numpy().round(4)}).to_csv(out / name, index=False, compression={'method': 'gzip', 'mtime': 0})
        meta.append(dict(id=sid, label=label, unit=unit, resolution=resolution, kind=kind, source=source, licence=licence, rights_class=rights,
                         point=point, note=note, file=name, rows=int(len(series)), first=str(series.index.min())[:10], last=str(series.index.max())[:10]))

    sondoc = obs[obs.unit == 'SONDOC']
    two = sondoc[sondoc.statistic == 'instantaneous_2hourly']
    add('sondoc_salinity_2h', 'Độ mặn Sơn Đốc (2 giờ)', pd.Series(two.value_native.astype(float).to_numpy(), index=pd.to_datetime(two.day + ' ' + two.observation_time_local.str[:5])),
        'g/L', '2h', 'MEASURED', 'Apel 2024, doi:10.5880/GFZ.4.4.2024.004', 'CC BY 4.0', 'PUBLIC', 'SONDOC',
        'Múi giờ chưa xác minh (giả định UTC+7); độ sâu lấy mẫu hai tài liệu mô tả khác nhau')
    day = sondoc[sondoc.statistic == 'daily_max_derived_from_2hourly']
    add('sondoc_salinity_daily_max', 'Độ mặn Sơn Đốc: cực đại ngày (dẫn xuất)', pd.Series(day.value_native.astype(float).to_numpy(), index=pd.to_datetime(day.day)),
        'g/L', 'daily', 'DERIVED', 'Nhóm dẫn xuất từ doi:10.5880/GFZ.4.4.2024.004', 'CC BY 4.0, đã chỉnh sửa', 'PUBLIC', 'SONDOC')
    drivers = pd.read_csv(PREP / 'drivers_hourly_1996_2016.csv.gz', parse_dates=['time_local_utc7']).set_index('time_local_utc7')
    add('fes_ham_luong', 'Triều thiên văn FES ngoài cửa Hàm Luông', drivers.tide_fes_ham_luong_cm, 'cm', 'hourly', 'MODEL', 'FES2022b', 'giấy phép atlas FES', 'INTERNAL',
        'FES_HAM_LUONG', 'Triều thiên văn phía biển, tái dựng hồi cứu; không phải mực nước tại Sơn Đốc')
    add('q_tanchau', 'Lưu lượng Tân Châu', drivers.q_tanchau_m3s, 'm³/s', 'hourly', 'MEASURED', 'bộ dữ liệu Hull', 'điều kiện sử dụng chưa xác nhận', 'INTERNAL', 'HYDRO_TAN_CHAU', 'Múi giờ nguồn không khai')
    add('q_mythuan', 'Lưu lượng Mỹ Thuận', drivers.q_mythuan_m3s, 'm³/s', 'hourly', 'MEASURED', 'bộ dữ liệu Hull', 'điều kiện sử dụng chưa xác nhận', 'INTERNAL', 'HYDRO_MY_THUAN', 'Múi giờ nguồn không khai')
    add('sea_level_vungtau', 'Mực nước biển Vũng Tàu', drivers.sea_level_vungtau_cm, 'cm', 'hourly', 'MEASURED', 'UHSLC 383B', 'theo điều khoản UHSLC, chưa rà', 'INTERNAL', 'UHSLC_VUNG_TAU')
    daily = pd.read_csv(PREP / 'drivers_daily_1996_2016.csv', parse_dates=['date_local']).set_index('date_local')
    add('wl_mythuan', 'Mực nước Mỹ Thuận (ngày)', daily.wl_mythuan_daily_mean_m, 'm', 'daily', 'MEASURED', 'MRC', 'điều khoản MRC chưa xác minh', 'INTERNAL', 'HYDRO_MY_THUAN')
    era = pd.read_csv(PREP / 'era5/era5_primary_hourly_features.csv.gz', parse_dates=['time_local_utc7']).set_index('time_local_utc7').loc['1996':'2016']
    point = 'ERA5_HL_10.0_106.75'
    for sid, col, label, unit in (('era5_onshore', 'wind_onshore_ms', 'Gió thành phần vào bờ (ERA5)', 'm/s'), ('era5_alongshore', 'wind_alongshore_ms', 'Gió thành phần dọc bờ (ERA5)', 'm/s'),
                                  ('era5_pressure', 'msl_hpa', 'Áp suất mực biển (ERA5)', 'hPa')):
        add(sid, label, era[col], unit, 'hourly', 'REANALYSIS', 'ERA5, doi:10.24381/1cf1ad76 (đã chỉnh sửa)', 'CC BY 4.0', 'PUBLIC', point,
            'Tái phân tích, không phải quan trắc; hướng vào bờ 297°' if col != 'msl_hpa' else 'Tái phân tích, không phải quan trắc')
    om = pd.read_csv(ROOT / 'data/raw/meteorology/openmeteo/openmeteo_all_stations_daily.csv', encoding='utf-8-sig', parse_dates=['date'])
    for station, g in om.groupby('station'):
        g = g.set_index('date')
        for sid, col, label, unit in (('rain', 'precipitation_sum', 'Mưa ngày', 'mm'), ('temp', 'temperature_2m_mean', 'Nhiệt độ trung bình ngày', '°C')):
            add(f'{sid}_{station.lower()}', f'{label} {station} (Open-Meteo)', g[col], unit, 'daily', 'REANALYSIS', 'Open-Meteo', 'CC BY 4.0', 'PUBLIC', f'OPENMETEO_{station.upper()}',
                'Tái phân tích, vị trí đại diện')
    return meta


# ------------------------------------------------------------------ main
def main():
    ac.GPKG = GPKG
    pool = model.load_pool()
    entities = {r['entity_id']: r for r in read_csv(R5 / 'station_entities.csv')}
    v5 = read_csv(V5)
    polys = rings()
    obs = pd.read_csv(R5 / 'observations_candidate.csv', low_memory=False)
    total_candidates = len(obs)
    excluded = {k: int((obs.source_dataset == k).sum()) for k in EXCLUDED_DATASETS}
    obs = obs[~obs.source_dataset.isin(EXCLUDED_DATASETS)]
    conflicts = obs.quality_flag.astype(str).str.startswith('IDENTITY_CONFLICT')
    n_conflict = int(conflicts.sum())
    obs = obs[~conflicts].copy()
    survey = obs[obs.source_dataset.str.startswith('bdj_')]
    obs = obs[~obs.source_dataset.str.startswith('bdj_')].copy()
    obs['unit'] = obs.canonical_entity_id.where(obs.canonical_entity_id.notna() & (obs.canonical_entity_id != ''), obs.source_station_id)
    # identical rows loaded twice are one observation
    key = ['unit', 'observation_date', 'observation_time_local', 'period_start', 'period_end', 'statistic', 'parameter', 'value_native', 'depth_m', 'source_dataset']
    n_dup = int(obs.duplicated(key).sum())
    obs = obs.drop_duplicates(key)

    # ---- location candidates per unit
    entity_members = defaultdict(set)
    for r in read_csv(R5 / 'location_candidates.csv'):
        entity_members[r['entity_id']].add(r['candidate_id'])

    def candidates_for(unit):
        if unit in entities:
            ids = set(entity_members.get(unit, ()))
            rep = entities[unit]['representative_candidate_id']
            if rep:
                ids.add(rep)
            return [pool[i] for i in sorted(ids) if i in pool], rep
        cands = [c for c in pool.values() if c.source_key == 'station_location_v5' and norm(c.name) == norm(unit)]
        return cands, ''

    kinds = {r['location_id']: r for r in v5}
    quality_rank = {'VERIFIED': 0, 'APPROXIMATE': 1, 'PENDING': 2, 'UNKNOWN': 3}

    def usable(c):
        return c.quality != 'REJECTED' and c.lat is not None and c.lon is not None and math.isfinite(float(c.lat)) and math.isfinite(float(c.lon))

    stations = {}
    for unit, g in obs.groupby('unit'):
        cands, rep = candidates_for(unit)
        good = [c for c in cands if usable(c)]
        chosen, why = None, ''
        if rep and rep in pool and usable(pool[rep]):
            chosen, why = pool[rep], 'đại diện đã đối soát của thực thể (03/12)'
        elif good:
            approved = [c for c in good if c.review_state == 'OWNER_APPROVED']
            scope = set(g.source_dataset)
            scoped = [c for c in good if scope & set(str(c.scope_source_ids or '').split(';'))]
            ordered = sorted(approved or scoped or good, key=lambda c: (quality_rank.get(c.quality, 9), c.candidate_id))
            chosen = ordered[0]
            why = 'tọa độ v5 đã được duyệt' if approved else 'ứng viên v5 không bị bác bỏ, chất lượng cao nhất'
        branches = g.branch[g.branch.notna() & (g.branch != 'UNASSIGNED_OR_OTHER')]
        branch = entities[unit]['branch'] if unit in entities else (branches.mode().iloc[0] if len(branches) else '')
        name = DISPLAY_NAMES.get(unit) or (entities[unit]['vn_name'] if unit in entities else str(unit).replace('_', ' ').title())
        loc = None
        if chosen is not None:
            row = kinds.get(chosen.source_station_id, {}) if chosen.source_key == 'station_location_v5' else {}
            loc = dict(candidate_id=chosen.candidate_id, lat=round(float(chosen.lat), 8), lon=round(float(chosen.lon), 8),
                       coordinate_quality=chosen.quality or 'PENDING', location_kind=row.get('location_kind', ''),
                       original_review_state=chosen.review_state or '', link_status=row.get('link_status', '') or 'NONE', basis=why,
                       province=province_relation(float(chosen.lon), float(chosen.lat), polys))
        stations[unit] = dict(station_id=unit, name=name, is_entity=unit in entities, branch=branch, location=loc,
                              candidates=[dict(candidate_id=c.candidate_id, lat=c.lat, lon=c.lon, quality=c.quality, review_state=c.review_state,
                                               used=bool(chosen is not None and c.candidate_id == chosen.candidate_id)) for c in cands],
                              source_codes=sorted(set(g.source_station_id.astype(str))))

    # ---- snap, river system, anchor eligibility
    lines, nodes = ac.load_grit()
    outlets = json.loads(OUTLETS.read_text(encoding='utf-8'))['mouth_outlet_candidates']
    daily_stats = {'fixed_time_07h', 'tidal_peak_am', 'tidal_peak_pm', 'max_to_morning', 'period_max'}
    snaps = {}
    for unit, s in stations.items():
        loc = s['location']
        if loc:
            best = gc.snap_all(lines, loc['lon'], loc['lat'])[0]
            line = lines[best[1]]
            snaps[unit] = best
            loc.update(snap_km=round(best[0], 3), grit_line=int(line['gid']), grit_name=line['name_local'] or line['name'] or '',
                       boundary_km=round(boundary_km(loc['lon'], loc['lat'], polys), 2))
    system_of = {label: system for system, (_, labels, _) in SYSTEMS.items() for label in labels}
    for unit, s in stations.items():
        loc, reasons = s['location'], []
        stats = set(obs.statistic[obs.unit == unit])
        link = PROVISIONAL_LINKS.get(unit)
        s['branch_evidence'], s['branch_link'] = '', ''
        if link and not s['branch']:
            s['branch'], s['branch_evidence'] = link[0], link[2]
            s['branch_link'] = 'PROVISIONAL_RESEARCH_20261204' if link[0] else 'NOT_LINKED'
        if not loc:
            reasons.append('NO_COORDINATE')
        elif loc['location_kind'] == 'COMMUNE_REF':
            reasons.append('COMMUNE_REFERENCE_ONLY')
        elif loc['snap_km'] > SNAP_MAX_KM:
            reasons.append('FAR_FROM_RIVER_NETWORK')
        if link and link[1]:
            reasons.append(link[1])
        elif s['branch'] not in system_of:
            reasons.append('RIVER_BRANCH_UNKNOWN')
        if not stats & daily_stats:
            reasons.append('NO_COMPATIBLE_SERIES')
        s['river_system'] = system_of.get(s['branch'], '')
        s['expanded'] = dict(eligible=not reasons, reasons=reasons, in_benchmark=unit in BENCHMARK_UNITS, braid_parallel=unit in BRAID_UNITS)

    anchors = {u: s for u, s in stations.items() if s['expanded']['eligible']}
    cuts = defaultdict(dict)
    for unit in anchors:
        cuts[snaps[unit][1]][unit] = snaps[unit][2]
    graph = Graph(lines, cuts)
    node_ids = {('N', n) for n in nodes}
    outlet_nodes = {name: ('N', next(n for n in nodes if int(n) == int(v['global_id'])) if any(int(n) == int(v['global_id']) for n in nodes) else None)
                    for name, v in outlets.items()}
    coastal = [('N', n) for n, v in nodes.items() if v['type'] == 'coastal_outlet' and ('N', n) in node_ids]
    paths_from = {u: graph.from_source(('P', u)) for u in anchors}

    def outlet_node(name):
        v = outlets[name]
        best = min(coastal, key=lambda k: math.hypot(nodes[k[1]]['pt'][0] - v['lon'], nodes[k[1]]['pt'][1] - v['lat']))
        return best

    systems = {}
    for system, (label, labels, mouth) in SYSTEMS.items():
        members = [u for u, s in anchors.items() if s['river_system'] == system]
        if not members:
            continue
        if mouth:
            ref = outlet_node(mouth)
        else:                                   # the coastal outlet nearest (along the network) to any member
            ref = min(coastal, key=lambda k: min(paths_from[u][0].get(k, math.inf) for u in members))
        for u in members:
            d = paths_from[u][0].get(ref)
            anchors[u]['chainage_km'] = None if d is None else round(d, 3)
        members = sorted((u for u in members if anchors[u]['chainage_km'] is not None), key=lambda u: anchors[u]['chainage_km'])
        pairs = []
        for i, a in enumerate(members):
            dist, prev = paths_from[a]
            for b in members[i + 1:]:
                network_km = dist.get(('P', b))
                diff = anchors[b]['chainage_km'] - anchors[a]['chainage_km']
                if network_km is None or diff <= 1e-6 or abs(network_km - diff) > ROUTE_TOL_KM:
                    continue
                pairs.append(dict(a=a, b=b, km=round(diff, 3), network_km=round(network_km, 3), geometry=graph.path(prev, ('P', a), ('P', b))))
        systems[system] = dict(label=label, anchors=members, pairs=pairs, reference_outlet=int(ref[1]))
    for unit, s in stations.items():
        s.setdefault('chainage_km', None)

    # ---- summaries, rights, capabilities
    monthly = set(json.loads((ROOT / 'data/models/multivariate_registry.json').read_text(encoding='utf-8'))['models'])
    daily_models = set(json.loads((ROOT / 'data/models/daily_registry.json').read_text(encoding='utf-8'))['models'])
    obs['rights_class'] = obs.rights_status.map(lambda r: 'PUBLIC' if r in PUBLIC_RIGHTS else 'INTERNAL')
    obs['day'] = obs.observation_date.fillna(obs.period_end).astype(str).str[:10]
    source_chainage = obs[obs.source_chainage_km.notna()].groupby('unit').source_chainage_km.median()
    for unit, s in stations.items():
        g = obs[obs.unit == unit]
        series = g.groupby(['source_dataset', 'parameter_family', 'statistic', 'rights_status', 'rights_class']).agg(
            rows=('day', 'size'), first=('day', 'min'), last=('day', 'max'), days=('day', 'nunique')).reset_index()
        s['series'] = series.to_dict('records')
        s['rows'], s['days'] = int(len(g)), int(g.day.nunique())
        s['first'], s['last'] = str(g.day.min()), str(g.day.max())
        s['public_rows'] = int((g.rights_class == 'PUBLIC').sum())
        s['source_chainage_km'] = float(source_chainage[unit]) if unit in source_chainage.index else None
        forecast = [k for k, keys in (('monthly', monthly), ('daily', daily_models)) if norm(unit) in {norm(x) for x in keys}]
        s['capabilities'] = dict(A=True, B=s['location'] is not None, C=s['rows'] > 0, D=bool(s['location'] and s['river_system']),
                                 E=s['expanded']['eligible'], F=bool(forecast), G=False)
        s['forecast'] = forecast

    # ---- surveys (BDJ, CC0): points, not fixed stations
    surveys = []
    for code, g in survey.groupby('source_station_id'):
        r = g.iloc[0]
        surveys.append(dict(point=code, lat=float(r.source_lat), lon=float(r.source_lon), province=province_relation(float(r.source_lon), float(r.source_lat), polys),
                            rows=int(len(g)), first=str(g.observation_date.min()), last=str(g.observation_date.max()),
                            values=[dict(date=str(x.observation_date), salinity=float(x.value_native), unit=str(x.unit_native),
                                         depth_m=None if pd.isna(x.depth_m) else float(x.depth_m), statistic=x.statistic) for x in g.itertuples()]))

    # ---- hydrological, meteorological and model points
    points = []

    def point(pid, name, kind, lat, lon, source, data, period, access):
        points.append(dict(id=pid, name=name, kind=kind, lat=lat, lon=lon, source=source, data=data, period=period, access=access,
                           province=province_relation(lon, lat, polys)))

    mrc = {r['canonical_station']: r for r in v5 if r['location_id'].endswith('__MRC') and r['coordinate_quality'] == 'VERIFIED'}
    for code, label, data, period in (('TAN_CHAU', 'Tân Châu', 'lưu lượng theo giờ (Hull); mực nước (MRC)', '1996–2018'),
                                      ('MY_THUAN', 'Mỹ Thuận', 'lưu lượng theo giờ (Hull); mực nước ngày (MRC)', '1985–2018')):
        if code in mrc:
            point(f'HYDRO_{code}', f'{label}: thủy văn', 'GAUGE_HYDRO', float(mrc[code]['lat']), float(mrc[code]['lon']), 'MRC, bộ Hull', data, period, 'INTERNAL')
    point('UHSLC_VUNG_TAU', 'Vũng Tàu: mực nước biển', 'GAUGE_TIDE', 10.34, 107.0716, 'UHSLC 383B', 'mực nước theo giờ', '2007–', 'INTERNAL')
    fes = json.loads((ROOT / 'data/external/fes2022b_mouths_20261129/manifest.json').read_text(encoding='utf-8'))['grid_selection']
    for key, p in fes.items():
        point(f'FES_{key.upper()}', f'FES triều thiên văn ({key})', 'MODEL_TIDE', p['lat'], p['lon'], 'FES2022b', 'triều thiên văn theo giờ', '2015–2027; Hàm Luông tái dựng 1996–2016', 'INTERNAL')
    om = pd.read_csv(ROOT / 'data/raw/meteorology/openmeteo/openmeteo_all_stations_daily.csv', encoding='utf-8-sig').groupby('station')[['lat', 'lon']].first()
    for name, r in om.iterrows():
        point(f'OPENMETEO_{name.upper()}', f'Khí tượng đại diện {name}', 'REANALYSIS_MET', float(r.lat), float(r.lon), 'Open-Meteo', 'mưa, nhiệt, gió theo ngày', '1985–2026', 'INTERNAL')
    gtsm = sorted((ROOT / 'data/raw/oceanography/gtsm_reanalysis_v3_mouths_20261202/extract').glob('total_water_level_hourly_2016*_v3.csv'))
    if gtsm:
        g = pd.read_csv(gtsm[0]).groupby('station')[['lat', 'lon']].first()
        for sid, r in g.iterrows():
            point(f'GTSM_{sid}', f'GTSM {sid}', 'MODEL_SEA_LEVEL', float(r.lat), float(r.lon), 'GTSM v3', 'mực nước tổng, nước dâng', 'các tháng chọn 2016–2024', 'INTERNAL')
    for lat in (9.75, 10.0):
        for lon in (106.75, 107.0):
            point(f'ERA5_HL_{lat}_{lon}', 'Ô ERA5 ngoài Hàm Luông' + (' (ô chính)' if (lat, lon) == (10.0, 106.75) else ''), 'REANALYSIS_CELL', lat, lon,
                  'ERA5 (CC BY 4.0)', 'gió u10/v10, áp suất theo giờ', '10/1995–2016', 'INTERNAL')
    cm = ROOT / 'data/external/copernicus_marine_cuatieu_20261129/daily.csv'
    if cm.exists():
        d = pd.read_csv(cm)
        if {'lat', 'lon'} <= set(d.columns) or {'grid_lat', 'grid_lon'} <= set(d.columns):
            la, lo = ('grid_lat', 'grid_lon') if 'grid_lat' in d.columns else ('lat', 'lon')
            for pid, r in d.groupby('point_id')[[la, lo]].first().iterrows():
                point(f'CMEMS_{pid}', f'Copernicus Marine {pid}', 'MODEL_OCEAN', float(r[la]), float(r[lo]), 'Copernicus Marine', 'độ mặn, nhiệt biển theo ngày', '2015–', 'INTERNAL')

    series_meta = build_series(OUT, obs, mrc)

    # ---- source-chainage data are DEFERRED: only describing facts, no value
    all_rows = pd.read_csv(R5 / 'observations_candidate.csv', low_memory=False)
    ch = all_rows[all_rows.coordinate_tier == 'SOURCE_CHAINAGE']
    source_chainage = dict(status='DEFERRED_RIGHTS_UNCLEAR', datasets=sorted(ch.source_dataset.unique()),
                           by_branch=[dict(branch=b, stations=int(g.source_station_id.nunique()), rows=int(len(g)),
                                           km_min=float(g.source_chainage_km.min()), km_max=float(g.source_chainage_km.max()),
                                           periods=int(g.period_end.fillna(g.observation_date).nunique())) for b, g in ch.groupby('branch')])

    # ---- benchmark (existing results, not recomputed)
    bm = pd.read_csv(R5 / 'sontien_loso_metrics.csv')
    keep = bm[(bm.stratum == 'interior_common_set') & bm.config.isin(['Conservative', 'Expanded', 'Expanded_without_braid', 'Source_chainage'])]
    sens = pd.read_csv(R5 / 'sontien_loso_sensitivity.csv')
    benchmark = dict(protocol='docs/research/anchor_density_benchmark_protocol_2026-12-03.md', river='Sông Tiền (tới Cửa Tiểu)',
                     metrics=json.loads(keep[['config', 'stream', 'method', 'n', 'stations', 'MAE', 'RMSE', 'bias', 'POD4', 'FAR4']].round(4).to_json(orient='records')),
                     coordinate_shift_1500m=json.loads(sens[['scenario', 'config', 'stream', 'method', 'delta']].round(4).to_json(orient='records')),
                     units=list(BENCHMARK_UNITS), value_unit='g/L',
                     limitations=['Chỉ 3 trạm làm được điểm kiểm nội suy trong cấu hình Expanded.',
                                  'Mọi phương pháp đánh giá thấp đỉnh; tuyến tính bắt 31–38% trường hợp ≥ 4 g/L, mọi trường hợp ở Hòa Định.',
                                  'Dịch tọa độ ±1,5 km đổi sai số ngang chênh lệch giữa các phương pháp.',
                                  'Không dùng để xét an toàn lấy nước.'])

    # ---- write
    LOC_DIR.mkdir(parents=True, exist_ok=True)
    loc_path = LOC_DIR / 'station_location_research_v2.csv'
    cols = ['station_id', 'name', 'branch', 'river_system', 'lat', 'lon', 'coordinate_quality', 'location_kind', 'original_review_state', 'link_status',
            'research_use', 'candidate_id', 'basis', 'snap_km', 'chainage_km', 'province', 'boundary_km', 'branch_link', 'branch_evidence', 'expanded_eligible', 'exclusion_reasons']
    with loc_path.open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=cols)
        writer.writeheader()
        for unit in sorted(stations):
            s, loc = stations[unit], stations[unit]['location'] or {}
            writer.writerow(dict({k: loc.get(k, '') for k in cols}, station_id=unit, name=s['name'], branch=s['branch'], river_system=s['river_system'],
                                 research_use='RESEARCH_APPROVED_20261204' if loc else '', branch_link=s['branch_link'], branch_evidence=s['branch_evidence'], chainage_km=s['chainage_km'] if s['chainage_km'] is not None else '',
                                 expanded_eligible=s['expanded']['eligible'], exclusion_reasons=';'.join(s['expanded']['reasons'])))
    (LOC_DIR / 'README.md').write_text(
        '# station_location_research_v2 (04/12/2026): thêm liên kết nhánh tạm có căn cứ (cột branch_evidence)\n\nChủ dự án phê duyệt **sử dụng nghiên cứu** các tọa độ này. Đây KHÔNG phải xác minh: cột `coordinate_quality` và '
        '`original_review_state` giữ nguyên giá trị gốc. Không dùng tọa độ REJECTED. `station_location_v5` không đổi.\nTạo bằng `scripts/research/build_station_research_snapshot.py`.\n',
        encoding='utf-8')
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / '.gitignore').write_text('*\n', encoding='utf-8')
    columns = ['unit', 'day', 'observation_date', 'observation_time_local', 'period_start', 'period_end', 'observation_class', 'statistic', 'parameter_family', 'parameter',
               'value_native', 'unit_native', 'value_ec_mS_m_in_ec_unified', 'depth_m', 'source_dataset', 'source_station_id', 'quality_flag', 'rights_status', 'rights_class', 'source_chainage_km', 'branch']
    with gzip.open(OUT / 'observations.csv.gz', 'wt', encoding='utf-8', newline='') as stream:
        obs.sort_values(['unit', 'day', 'observation_time_local'])[columns].to_csv(stream, index=False)
    files = {'catalog.json': dict(version=VERSION, stations=sorted(stations.values(), key=lambda s: s['station_id']), citations=CITATIONS,
                                  excluded_datasets={k: dict(rows=excluded[k], reason=v) for k, v in EXCLUDED_DATASETS.items()},
                                  source_chainage=source_chainage,
                                  province_rule=dict(boundary='GADM v4.1, Đồng Tháp (mới) = Đồng Tháp + Tiền Giang (data/raw/spatial/boundaries/dong_thap_boundary.geojson)',
                                                     inside='điểm nằm trong đa giác', near=f'ngoài đa giác, cách đường ranh ≤ {NEAR_PROVINCE_KM:g} km')),
             'systems.json': systems, 'surveys.json': surveys, 'points.json': points, 'benchmark.json': benchmark, 'series.json': series_meta}
    for name, payload in files.items():
        (OUT / name).write_text(json.dumps(payload, ensure_ascii=False, allow_nan=False, default=str).replace('NaN', 'null'), encoding='utf-8')
    manifest = dict(version=VERSION, built_at_utc=datetime.now(timezone.utc).isoformat(),
                    inputs={p.relative_to(ROOT).as_posix(): sha(p) for p in (R5 / 'observations_candidate.csv', R5 / 'station_entities.csv', R5 / 'location_candidates.csv', V5, GPKG, PROVINCE)},
                    files={n: sha(OUT / n) for n in [*files, 'observations.csv.gz', *[m['file'] for m in series_meta]]},
                    location_file=dict(path=loc_path.relative_to(ROOT).as_posix(), sha256=sha(loc_path)),
                    reconciliation=dict(candidate_rows=total_candidates, excluded_by_dataset=excluded, identity_conflict_rows=n_conflict, survey_rows=int(len(survey)),
                                        exact_duplicate_rows=n_dup, station_rows=int(len(obs))))
    (OUT / 'manifest.json').write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding='utf-8')
    r = manifest['reconciliation']
    assert r['candidate_rows'] == sum(excluded.values()) + n_conflict + r['survey_rows'] + n_dup + r['station_rows'], r
    print(json.dumps(r))
    s = list(stations.values())
    print('stations', len(s), 'with coordinate', sum(bool(x['location']) for x in s), 'expanded eligible', sum(x['expanded']['eligible'] for x in s), 'surveys', len(surveys), 'points', len(points))
    print('province', pd.Series([x['location']['province'] for x in s if x['location']]).value_counts().to_dict())
    for k, v in systems.items():
        print(k, len(v['anchors']), 'pairs', len(v['pairs']), [(u, stations[u]['chainage_km']) for u in v['anchors']])


if __name__ == '__main__':
    main()
