"""Staging supplement for the research station layer (internal only). Does not touch ec_unified or any model input.

Sources (read-only):
  A. App ĐBSCL V2 (SIWRR) daily max read from chart tooltips
       data/staging/app_pilot_20261208/pilot_rows_hist_20261208.csv   (1 525 rows)
       data/staging/app_pilot_20261208/pilot_rows_batch2_20261208.csv (Vàm Kênh salinity_daily_max, recheck batch)
  M. App MEKONG (Rynan) instant readings, Đồng Tháp list (old Đồng Tháp inland points + Cống Xuân Hòa CG-TG)
       data/staging/app_pilot_20261208/pilot_rows_mekong.csv
       data/staging/app_pilot_20261208/pilot_rows_batch2_20261208.csv  (MEKONG rows: Xuân Hòa 15-min marks 06–07/12/2026,
                                                                         Tân Nhuận Đông hourly samples 07/12/2026)
  B. Bến Tre / Vĩnh Long 'XMAN' bulletins, measured period maxima (‰ ≈ g/L)
       data/staging/bentre_archive_20261203/bentre_period_max.csv
       data/staging/vinhlong_20261203/xman_period_max.csv
       data/staging/vilo_xman_20261203/period_max_observed.csv          (same source as B2: deduplicated)
  C. Nam Măng Thít campaign samples (SIWRP weekly bulletins)
       data/staging/siwrp_20261203/nmt_observations.csv
       data/staging/nammangthit_20261203/observations.csv              (same source as C1: deduplicated)

Writes data/derived/staging_supplement_20261210/:
  observations.csv   rows in the research snapshot schema plus provenance columns (one row per value, never merged)
  stations.json      stations that are not in the research catalogue
  reconciliation.csv per source × station × year × parameter: raw rows, days, record and station-day classes
  excluded.csv       rows not integrated and why
  manifest.json      sha256 of inputs and outputs, rules, counts

Rules
- Station mapping only by exact name (A) or by name + river + distance agreeing with the catalogue (B). No coordinates are
  invented: new stations take coordinates only from the Zenodo 23497554 station table or the Nam Măng Thít station table;
  MEKONG points and the app's Mỹ Tho have none and are kept as their own stations.
- App 'Mỹ Tho' is its own station APP_MYTHO (display name 'Mỹ Tho', app daily max), handled by the common pipeline like any
  other station; no coordinates or chainage until its position is documented (owner decision 10/12/2026).
- MEKONG 'Cống Xuân Hòa' stays separate from catalogue Xuân Hòa until its position is verified; overlap is counted
  (linked_station_overlap_days) but never merged.
- Duplicates are judged per record on (station, parameter, statistic, measuring window, source):
    DUPLICATE_RECORD                 same station, statistic, window and source as a warehouse row          -> excluded
    SAME_STATISTIC_OTHER_SOURCE      same station, statistic and window, other source                       -> kept, own series
    COMPARABLE_TIDAL_PEAKS_BOTH      app daily max (continuous sensor, whole day) vs bulletin AM+PM tidal peaks
                                     of the same day: comparable, NOT the same quantity                     -> kept, own series
    COMPARABLE_ONE_TIDAL_PEAK        only one of the two bulletin peaks exists that day                     -> kept
    COMPARABLE_OTHER_WINDOW          bulletin 'max to morning' (12:00->12:00 / up to the morning): other window -> kept
    OTHER_STATISTIC_SAME_DAY         station already has an unrelated salinity statistic that day (e.g. 07h) -> kept
    NEW_STATION_DAY                  no salinity value for that station and day in snapshot or live store   -> kept
  Within the supplement, the same MEKONG mark (station, parameter, timestamp) read in two files is one record:
  the first file wins and a different value is reported in excluded.csv.
  'New station-days' = distinct (station, day) with class NEW_STATION_DAY (salinity only).
  'New records' = every integrated row (all parameters), since none is a DUPLICATE_RECORD of the warehouse.
- Forecast rows: none are present in these files (bulletin forecast tables were not extracted); a column check is kept.
"""
from __future__ import annotations

import csv
import gzip
import hashlib
import json
import re
import unicodedata
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STAGING = ROOT / 'data/staging'
SNAPSHOT = ROOT / 'data/derived/station_research_v2_20261204'
LIVE = ROOT / 'data/live/ec_live_2026_27.csv'
OUT = ROOT / 'data/derived/staging_supplement_20261210'
G_L_TO_EC = 1 / 0.0064

APP_HIST = STAGING / 'app_pilot_20261208/pilot_rows_hist_20261208.csv'
APP_BATCH2 = STAGING / 'app_pilot_20261208/pilot_rows_batch2_20261208.csv'
MEKONG = STAGING / 'app_pilot_20261208/pilot_rows_mekong.csv'
BT = STAGING / 'bentre_archive_20261203/bentre_period_max.csv'
VL = STAGING / 'vinhlong_20261203/xman_period_max.csv'
VX = STAGING / 'vilo_xman_20261203/period_max_observed.csv'
NMT = STAGING / 'siwrp_20261203/nmt_observations.csv'
NMT_W03 = STAGING / 'nammangthit_20261203/observations.csv'
NMT_ST = STAGING / 'nammangthit_20261203/stations.csv'
ZEN_ST = STAGING / 'research_20261203r5/zenodo_23497554/stations.csv'

APP_STATIONS = {  # app name -> (station id, mapping status)
    'Vàm Giồng': ('VAM_GIONG', 'NAME_MATCH'),
    'Xuân Hòa': ('XUAN_HOA', 'NAME_MATCH'),
    'Vàm Kênh': ('VAM_KENH', 'NAME_MATCH'),
    'Mỹ Tho': ('APP_MYTHO', 'APP_STATION_NO_COORDINATES'),
}
APP_UNMAPPED_REASON = {
    'Kim Sơn': 'Tên trùng nhiều điểm (Cầu Kim Sơn, Rạch Gầm – Kim Sơn); app không có tọa độ',
    'Tam Bình': 'Có thể là Phà Tam Bình (Cai Lậy) hoặc Tam Bình (Vĩnh Long); app không có tọa độ',
    'Măng Thít': 'Không có trạm cùng tên trong danh mục; app không có tọa độ',
    'Bến Tre': 'Không có trạm cùng tên trong danh mục; app không có tọa độ',
}
# separate stations and the catalogue station they may coincide with (overlap is reported, never merged)
LINKED = {'MEKONG_CONG_XUAN_HOA_CG_TG': 'XUAN_HOA'}
MEKONG_NAMES = {  # raw name -> (station id, display name, branch)
    'Bình Thạnh Cao Lãnh - Đồng Tháp': ('MEKONG_BINH_THANH_CAO_LANH', 'Bình Thạnh (Cao Lãnh)', 'Đồng Tháp cũ (nội đồng)'),
    'Cầu Cả Dứa - Bình Điền': ('MEKONG_CAU_CA_DUA_BINH_DIEN', 'Cầu Cả Dứa – Bình Điền', 'Đồng Tháp cũ (nội đồng)'),
    'Cầu liên ấp - An Thuận - Đồng Tháp': ('MEKONG_CAU_LIEN_AP_AN_THUAN', 'Cầu liên ấp An Thuận', 'Đồng Tháp cũ (nội đồng)'),
    'Mỹ Xương Cao Lãnh - Đồng Tháp': ('MEKONG_MY_XUONG_CAO_LANH', 'Mỹ Xương (Cao Lãnh)', 'Đồng Tháp cũ (nội đồng)'),
    'Tân Bình CT-ĐT': ('MEKONG_TAN_BINH_CT_DT', 'Tân Bình (CT-ĐT)', 'Đồng Tháp cũ (nội đồng)'),
    'Tân Nhuận Đông CT - ĐT': ('MEKONG_TAN_NHUAN_DONG_CT_DT', 'Tân Nhuận Đông (CT-ĐT)', 'Đồng Tháp cũ (nội đồng)'),
    'Tân Nhuận Đông - CT - ĐT': ('MEKONG_TAN_NHUAN_DONG_CT_DT', 'Tân Nhuận Đông (CT-ĐT)', 'Đồng Tháp cũ (nội đồng)'),
    'Định Yên Lấp Vò - Đồng Tháp': ('MEKONG_DINH_YEN_LAP_VO', 'Định Yên (Lấp Vò)', 'Đồng Tháp cũ (nội đồng)'),
    'Cống Xuân Hòa - CG - TG': ('MEKONG_CONG_XUAN_HOA_CG_TG', 'Cống Xuân Hòa CG-TG (phao MEKONG)', 'Kênh Chợ Gạo'),
    'Cống Xuân Hòa CG-TG': ('MEKONG_CONG_XUAN_HOA_CG_TG', 'Cống Xuân Hòa CG-TG (phao MEKONG)', 'Kênh Chợ Gạo'),
}
MEKONG_PARAM = {  # variable -> (parameter, family, unit)
    'salinity': ('salinity', 'SALINITY_APP_REPORTED', 'g/L'),
    'water_level': ('water_level', 'WATER_LEVEL_APP_REPORTED', 'cm (hệ cao độ chưa ghi)'),
    'pH': ('ph', 'WATER_QUALITY_APP_REPORTED', 'pH'),
}
# Bến Tre / Vĩnh Long bulletin names that are already catalogue stations (name + river + distance from the mouth agree)
XMAN_TO_CATALOG = {
    'An Hiệp': 'ANHIEP', 'An Thuận': 'AN_THUAN', 'Bình Đại': 'BINHDAI', 'Bến Trại': 'BEN_TRAI', 'Lộc Thuận': 'LOC_THUAN',
    'Hương Mỹ': 'HUONGMY', 'Hưng Mỹ': 'HUNG_MY', 'Mỹ Hóa': 'MYHOA', 'Sơn Đốc': 'SONDOC', 'Vàm Mơn': 'VAMMON_GROUP',
    'Cầu Quan': 'CAU_QUAN', 'Trà Kha': 'TRA_KHA', 'Trà Vinh': 'TRA_VINH',
    'Hòa Nghĩa': 'HOA_NGHIA_BEN_PHA_TAN_PHU_72KM_CACH_SONG_TIEN_2KM',
}
NAME_FIX = {'Hương M ỹ': 'Hương Mỹ', 'Vàm M ơn': 'Vàm Mơn', 'Phú Khánlì': 'Phú Khánh', 'Câm Sơn': 'Cẩm Sơn',
            'Cầu Ba Lai 1': 'Ba Lai 1', 'Giao Hoà': 'Giao Hòa', 'Hoà Nghĩa': 'Hòa Nghĩa', 'Mỹ Hoá': 'Mỹ Hóa'}
# warehouse statistics measuring the same quantity over the same window as a supplement statistic
PEAKS = {'tidal_peak_am', 'tidal_peak_pm'}
OTHER_WINDOW = {'max_to_morning'}

SNAPSHOT_FIELDS = ['unit', 'day', 'observation_date', 'observation_time_local', 'period_start', 'period_end', 'observation_class',
                   'statistic', 'parameter_family', 'parameter', 'value_native', 'unit_native', 'value_ec_mS_m_in_ec_unified',
                   'depth_m', 'source_dataset', 'source_station_id', 'quality_flag', 'rights_status', 'rights_class',
                   'source_chainage_km', 'branch']
EXTRA_FIELDS = ['source_app', 'source_file', 'source_ref', 'evidence_ref', 'captured_at_local', 'extraction_method',
                'time_precision', 'record_kind', 'region_scope', 'mapping_status', 'linked_station', 'duplicate_class',
                'comparable_value', 'comparable_statistics', 'linked_station_has_day', 'value_note']


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path: Path) -> list[dict]:
    with path.open(encoding='utf-8-sig', newline='') as stream:
        return list(csv.DictReader(stream))


def nfc(text: str) -> str:
    text = unicodedata.normalize('NFC', (text or '').strip())
    return NAME_FIX.get(text, text)


def slug(text: str) -> str:
    basic = unicodedata.normalize('NFKD', text.replace('Đ', 'D').replace('đ', 'd'))
    basic = ''.join(c for c in basic if not unicodedata.combining(c))
    return re.sub(r'[^A-Z0-9]+', '_', basic.upper()).strip('_')


def num(text):
    try:
        value = float(str(text).replace(',', '.'))
    except (TypeError, ValueError):
        return None
    return value if value == value else None


def warehouse() -> tuple[dict, set]:
    """{(unit, day): [dict(statistic, period_start, period_end, source, value_g_l)]} for salinity in snapshot + live store."""
    files = json.loads((SNAPSHOT / 'manifest.json').read_text(encoding='utf-8'))['files']
    data = (SNAPSHOT / 'observations.csv.gz').read_bytes()
    if hashlib.sha256(data).hexdigest() != files['observations.csv.gz']:
        raise SystemExit('snapshot checksum mismatch')
    index = defaultdict(list)
    for row in csv.DictReader(gzip.decompress(data).decode('utf-8').splitlines()):
        if row['parameter_family'].startswith(('SALINITY', 'EC')):
            ec = num(row['value_ec_mS_m_in_ec_unified'])
            index[(row['unit'], row['day'])].append(dict(statistic=row['statistic'], period_start=row['period_start'],
                                                         period_end=row['period_end'], source=row['source_dataset'],
                                                         value_g_l=None if ec is None else ec * 0.0064))
    if LIVE.is_file():
        for row in read(LIVE):
            if row.get('observation_date'):
                ec = num(row['ec_mS_m'])
                index[(row['station'], row['observation_date'])].append(dict(
                    statistic=row['aggregation'], period_start='', period_end='', source=f"live:{row['source_id']}",
                    value_g_l=None if ec is None else ec * 0.0064))
    catalog = json.loads((SNAPSHOT / 'catalog.json').read_text(encoding='utf-8'))
    return index, {s['station_id'] for s in catalog['stations']}


def classify(row: dict, index: dict) -> None:
    """Set duplicate_class / same_quantity_value / linked_station_has_day on a supplement row (see module rules)."""
    if row['parameter'] != 'salinity':
        row['duplicate_class'] = 'NOT_SALINITY_NEW_RECORD'
        return
    here = index.get((row['unit'], row['day']), [])
    same_window = [w for w in here if w['statistic'] == row['statistic']
                   and (w['period_start'][:16], w['period_end'][:16]) == (row['period_start'][:16], row['period_end'][:16])]
    peaks = [w for w in here if w['statistic'] in PEAKS]
    other_window = [w for w in here if w['statistic'] in OTHER_WINDOW]

    def compare(found, cls):
        row['duplicate_class'] = cls
        row['comparable_statistics'] = '+'.join(sorted({w['statistic'] for w in found}))
        values = [w['value_g_l'] for w in found if w['value_g_l'] is not None]
        if values:
            row['comparable_value'] = f'{max(values):.3f}'

    if any(w['source'] == row['source_dataset'] for w in same_window):
        row['duplicate_class'] = 'DUPLICATE_RECORD'
    elif same_window:
        compare(same_window, 'SAME_STATISTIC_OTHER_SOURCE')
    elif row['statistic'] == 'app_daily_max' and peaks:
        both = {w['statistic'] for w in peaks} == PEAKS
        compare(peaks, 'COMPARABLE_TIDAL_PEAKS_BOTH' if both else 'COMPARABLE_ONE_TIDAL_PEAK')
    elif row['statistic'] == 'app_daily_max' and other_window:
        compare(other_window, 'COMPARABLE_OTHER_WINDOW')
    elif here:
        row['duplicate_class'] = 'OTHER_STATISTIC_SAME_DAY'
    else:
        row['duplicate_class'] = 'NEW_STATION_DAY'
    linked = LINKED.get(row['unit'])
    if linked:
        row['linked_station'] = linked
        row['linked_station_has_day'] = 'yes' if index.get((linked, row['day'])) else 'no'


def base_row(**kw) -> dict:
    row = {k: '' for k in SNAPSHOT_FIELDS + EXTRA_FIELDS}
    row.update(depth_m='', observation_class='OBSERVATION', rights_class='INTERNAL', record_kind='OBSERVATION')
    row.update(kw)
    return row


# ------------------------------------------------------------------ A. app ĐBSCL V2 daily max
def app_rows():
    hist = read(APP_HIST)
    batch2 = [r for r in read(APP_BATCH2) if r['variable'] == 'salinity_daily_max']
    rows, excluded, raw_stats = [], [], []
    b2_days = {(r['station_name_raw'], r['observed_at_local'][:10]) for r in batch2}
    for origin, items in (('app_dbscl_v2_hist_20261208', hist), ('app_dbscl_v2_batch2_20261208', batch2)):
        for line, r in enumerate(items, 2):
            name, day = nfc(r['station_name_raw']), r['observed_at_local'][:10]
            parameter = 'salinity' if r['variable'].startswith('salinity') else r['variable']
            raw_stats.append(dict(source=origin, station_raw=name, parameter=parameter, day=day))
            if r['variable'] != 'salinity_daily_max':
                excluded.append(dict(source=origin, line=line, station_raw=name, day=day, reason=f"Không phải độ mặn ({r['variable']}, {r['unit_raw']}); chưa tích hợp"))
                continue
            if name not in APP_STATIONS:
                excluded.append(dict(source=origin, line=line, station_raw=name, day=day, reason=APP_UNMAPPED_REASON.get(name, 'Không ánh xạ được trạm')))
                continue
            if origin.endswith('hist_20261208') and (r['station_name_raw'], day) in b2_days:
                excluded.append(dict(source=origin, line=line, station_raw=name, day=day, reason='Thay bằng số đọc lại ở batch2 (cùng trạm, ngày, loại, nguồn app)'))
                continue
            value = num(r['value'])
            if value is None:
                excluded.append(dict(source=origin, line=line, station_raw=name, day=day, reason='Không có giá trị'))
                continue
            sid, status = APP_STATIONS[name]
            # owner decision 10/12/2026: keep Vàm Giồng 0,1 g/L readings, flagged as app-displayed and unverified
            unverified = sid == 'VAM_GIONG' and abs(value - 0.1) < 1e-9
            rows.append(base_row(
                unit=sid, day=day, observation_date=day, observation_time_local='', period_start=f'{day}T00:00', period_end=f'{day}T23:59',
                statistic='app_daily_max', parameter_family='SALINITY_APP_REPORTED', parameter='salinity',
                value_native=f'{value:g}', unit_native='g/L', value_ec_mS_m_in_ec_unified=f'{value * G_L_TO_EC:.4f}',
                source_dataset=origin, source_station_id=name, quality_flag=r['qc_status'] + (';APP_DISPLAYED_UNVERIFIED' if unverified else ''),
                value_note='giá trị app hiển thị, chưa kiểm chứng' if unverified else '',
                rights_status='App Thủy Lợi ĐBSCL V2 (SIWRR); quyền tái phân phối chưa rõ; chỉ dùng nội bộ',
                source_app=r['source_app'], source_file=(APP_HIST if 'hist' in origin else APP_BATCH2).relative_to(ROOT).as_posix(),
                source_ref=f'line {line}', evidence_ref=r['evidence_ref'], captured_at_local=r['captured_at_local'],
                extraction_method=r['extraction_method'], time_precision='DAY (cực đại cả ngày, giờ đỉnh không ghi)',
                region_scope='CORE', mapping_status=status, branch='Sông Tiền' if sid == 'APP_MYTHO' else ''))
    return rows, excluded, raw_stats


# ------------------------------------------------------------------ M. app MEKONG instant readings
def mekong_rows():
    rows, excluded, raw_stats, stations, seen = [], [], [], {}, {}
    items = [('mekong_rynan_20261208', MEKONG, line, r) for line, r in enumerate(read(MEKONG), 2)]
    items += [('mekong_rynan_batch2_20261208', APP_BATCH2, line, r) for line, r in enumerate(read(APP_BATCH2), 2)
              if 'MEKONG' in (r['source_app'] or '')]
    for origin, path, line, r in items:
        name, stamp = nfc(r['station_name_raw']), r['observed_at_local']
        day = stamp[:10]
        parameter, family, unit = MEKONG_PARAM.get(r['variable'], (r['variable'], '', r['unit_raw']))
        raw_stats.append(dict(source=origin, station_raw=name, parameter=parameter, day=day))
        if name not in MEKONG_NAMES or not family:
            excluded.append(dict(source=origin, line=line, station_raw=name, day=day, reason='Không ánh xạ được trạm hoặc biến'))
            continue
        value = num(r['value'])
        if value is None:
            excluded.append(dict(source=origin, line=line, station_raw=name, day=day, reason='Không có giá trị'))
            continue
        sid, display, branch = MEKONG_NAMES[name]
        key = (sid, parameter, stamp)
        if key in seen:
            first_origin, first_line, first_value = seen[key]
            note = 'cùng giá trị' if abs(first_value - value) < 1e-9 else f'GIÁ TRỊ KHÁC: {first_value:g} và {value:g}, giữ bản đọc trước'
            excluded.append(dict(source=origin, line=line, station_raw=name, day=day,
                                 reason=f'Trùng mốc đo với {first_origin} line {first_line} (cùng điểm, thông số, giờ, app MEKONG); {note}'))
            continue
        seen[key] = (origin, line, value)
        if parameter == 'water_level':
            unit = 'cm (theo cao độ quốc gia, app ghi)' if 'quốc gia' in (r['unit_raw'] or '') else 'cm (hệ cao độ chưa ghi)'
        stations.setdefault(sid, dict(name=display, branch=branch, raw_names=set()))['raw_names'].add(name)
        rows.append(base_row(
            unit=sid, day=day, observation_date=day, observation_time_local=stamp[11:16], period_start=stamp, period_end=stamp,
            statistic='app_instant', parameter_family=family, parameter=parameter, value_native=f'{value:g}', unit_native=unit,
            value_ec_mS_m_in_ec_unified=f'{value * G_L_TO_EC:.4f}' if parameter == 'salinity' else '',
            source_dataset=origin, source_station_id=name,
            time_precision={'15min': '15 phút (giờ app ghi)', 'hour': 'giờ (bảng danh sách)',
                            'hourly_sample_from_15min_series': 'mốc giờ lấy từ chuỗi 15 phút (giờ app ghi)'}.get(r['time_precision'], r['time_precision']),
            quality_flag=r['qc_status'] + (';TIME_NOT_07H' if parameter == 'salinity' and stamp[11:16] != '07:00' else ''),
            rights_status='App MEKONG (Rynan Technologies), tài khoản chủ dự án; quyền tái phân phối chưa rõ; chỉ dùng nội bộ',
            source_app=r['source_app'], source_file=path.relative_to(ROOT).as_posix(), source_ref=f'{origin} line {line}',
            evidence_ref=r['evidence_ref'], captured_at_local=r['captured_at_local'], extraction_method=r['extraction_method'],
            region_scope='CORE', mapping_status='NO_COORDINATES_IN_APP' + (';SEPARATE_UNTIL_VERIFIED' if sid in LINKED else ''),
            branch=branch))
    return rows, excluded, raw_stats, stations


# ------------------------------------------------------------------ B. Bến Tre / Vĩnh Long period maxima
def xman_rows(zen):
    sources = [('bentre_xman_archive_20261203', BT, 'station_name', 'salinity_max_permil', 'file', 'distance_km_doc'),
               ('vinhlong_xman_20261203', VL, 'station_name', 'salinity_max_permil', 'bulletin_file', 'distance_km_doc'),
               ('vilo_xman_20261203', VX, 'station_name', 'salinity_max_permil', 'source_file', 'distance_from_mouth_km')]
    rows, excluded, raw_stats, new_stations, seen = [], [], [], {}, {}
    for origin, path, name_col, value_col, file_col, dist_col in sources:
        for line, r in enumerate(read(path), 2):
            name = nfc(r[name_col])
            if not name:
                continue
            end, start = r['period_end'], r['period_start']
            raw_stats.append(dict(source=origin, station_raw=name, parameter='salinity', day=end))
            kind = (r.get('measured_or_forecast') or '').upper()
            if kind != 'MEASURED':
                excluded.append(dict(source=origin, line=line, station_raw=name, day=end, reason=f'Không phải số đo ({kind or "trống"})'))
                continue
            value = num(r[value_col])
            if value is None:
                excluded.append(dict(source=origin, line=line, station_raw=name, day=end, reason='Bản tin không ghi giá trị (trạm nghỉ hoặc ô trống)'))
                continue
            key = (name, start, end)
            if key in seen:
                excluded.append(dict(source=origin, line=line, station_raw=name, day=end,
                                     reason=f'Trùng bản ghi với {seen[key]} (cùng trạm, kỳ đo, loại cực đại kỳ, cùng bản tin VILO_XMAN)'))
                continue
            seen[key] = f'{origin} line {line}'
            sid = XMAN_TO_CATALOG.get(name)
            status = 'CATALOG_NAME_RIVER_DISTANCE' if sid else 'NEW_STATION'
            if not sid:
                sid = 'XMAN_' + slug(name)
                if sid not in new_stations:
                    z = zen.get(name)
                    location = None
                    if z:
                        location = dict(candidate_id=f'zenodo23497554:{slug(name)}', lat=float(z['lat']), lon=float(z['lon']),
                                        coordinate_quality='APPROXIMATE', location_kind='MEASUREMENT_POINT', province='OUTSIDE',
                                        basis=f"Zenodo 23497554 stations.csv ({z['coord_source']}); tỉnh cũ Bến Tre/Trà Vinh, nay Vĩnh Long")
                    new_stations[sid] = dict(name=name, branch=r.get('river') or '', location=location)
            rows.append(base_row(
                unit=sid, day=end, observation_date=end, period_start=start, period_end=end, statistic='period_max',
                parameter_family='SALINITY_REPORTED', parameter='salinity', value_native=f'{value:g}', unit_native='‰ (≈ g/L)',
                value_ec_mS_m_in_ec_unified=f'{value * G_L_TO_EC:.4f}', source_dataset=origin, source_station_id=name,
                quality_flag='SOURCE_REPORTED_PERIOD_MAX' + (';PREVIOUS_YEAR_IDENTICAL_IN_BULLETIN' if r.get('previous_year_identical_in_bulletin') == 'True' else ''),
                rights_status='Bản tin XMAN Bến Tre/Vĩnh Long; quyền tái phân phối chưa rõ; chỉ dùng nội bộ',
                source_file=r[file_col], source_ref=f"{path.relative_to(ROOT).as_posix()} line {line}", evidence_ref=r.get('archive_url') or r.get('source_url') or r[file_col],
                time_precision='PERIOD (cực đại trong kỳ bản tin, ngày = cuối kỳ)',
                region_scope='EXPANDED', mapping_status=status, branch=r.get('river') or '', source_chainage_km=r.get(dist_col) or ''))
    return rows, excluded, raw_stats, new_stations


# ------------------------------------------------------------------ C. Nam Măng Thít campaign samples
def nmt_rows():
    rows, excluded, raw_stats, seen = [], [], [], {}
    for origin, path in (('siwrp_nmt_2024_2026', NMT), ('nammangthit_w03_2026', NMT_W03)):
        for line, r in enumerate(read(path), 2):
            code, day = r['station_code'], r['observation_date']
            raw_stats.append(dict(source=origin, station_raw=code, parameter='salinity', day=day))
            kind = (r.get('measured_or_forecast') or 'MEASURED').upper()
            if kind != 'MEASURED' or r['type'] != 'CAMPAIGN_OBSERVATION':
                excluded.append(dict(source=origin, line=line, station_raw=code, day=day, reason=f"Không phải số đo ({r['type']}/{kind})"))
                continue
            value = num(r['salinity_g_L'])
            if value is None:
                excluded.append(dict(source=origin, line=line, station_raw=code, day=day, reason='Không có giá trị'))
                continue
            if (code, day) in seen:
                prev = seen[(code, day)]
                note = '' if abs(prev[1] - value) < 1e-9 else f' (giá trị khác: {prev[1]:g} và {value:g})'
                excluded.append(dict(source=origin, line=line, station_raw=code, day=day,
                                     reason=f'Trùng bản ghi với {prev[0]} (cùng điểm, ngày lấy mẫu, loại mẫu đợt, cùng bản tin SIWRP){note}'))
                continue
            seen[(code, day)] = (f'{origin} line {line}', value)
            rows.append(base_row(
                unit=code, day=day, observation_date=day, observation_time_local=r.get('observation_time_local') or '',
                period_start='', period_end='',   # one sample; only the day is known (not a daily max or mean)
                time_precision='DAY_ONLY (một mẫu, chỉ biết ngày lấy mẫu, giờ không ghi)',
                statistic='campaign_sample', parameter_family='SALINITY_MEASURED', parameter='salinity', value_native=f'{value:g}',
                unit_native='g/L', value_ec_mS_m_in_ec_unified=f'{value * G_L_TO_EC:.4f}', source_dataset=origin, source_station_id=code,
                quality_flag='CAMPAIGN_SAMPLE_TIME_NOT_STATED', rights_status='Bản tin SIWRP Nam Măng Thít; quyền tái phân phối chưa rõ; chỉ dùng nội bộ',
                source_file=r['source_file'], source_ref=f"{path.relative_to(ROOT).as_posix()} line {line} page {r.get('page') or r.get('source_page')}",
                evidence_ref=r['source_url'], region_scope='EXPANDED', mapping_status='NEW_STATION', branch='Nam Măng Thít (nội đồng)'))
    return rows, excluded, raw_stats


def station_entry(sid, name, branch, location, rows, kind_note, region='EXPANDED', province_doc=None, linked=None):
    days = sorted({r['day'] for r in rows})
    series = defaultdict(list)
    for r in rows:
        series[(r['source_dataset'], r['statistic'], r['parameter_family'])].append(r['day'])
    return dict(
        station_id=sid, name=name, is_entity=False, branch=branch, river_system=None, chainage_km=None, location=location,
        candidates=[], source_codes=[sid], branch_evidence='', branch_link='', supplement=True, region_scope=region,
        province_doc=province_doc, linked_station=linked, supplement_note=kind_note,
        expanded=dict(eligible=False, reasons=['STAGING_SUPPLEMENT_' + region], in_benchmark=False, braid_parallel=False),
        series=[dict(source_dataset=ds, parameter_family=fam, statistic=st, rights_status='internal only', rights_class='INTERNAL',
                     rows=len(d), first=min(d), last=max(d), days=len(set(d)))
                for (ds, st, fam), d in sorted(series.items())],
        rows=len(rows), days=len(days), first=days[0], last=days[-1], public_rows=0, source_chainage_km=None,
        capabilities=dict(A=True, B=location is not None, C=True, D=False, E=False, F=False, G=False), forecast=[])


def reconciliation(raw_stats, rows, excluded):
    def blank():
        return dict(raw_rows=0, raw_days=set(), integrated_rows=0, duplicate_records=0, same_statistic_other_source=0,
                    comparable_tidal_peaks_both=0, comparable_one_tidal_peak=0, comparable_other_window=0,
                    other_statistic_same_day=0, new_station_days=set(), new_records=0, linked_overlap_days=set(), excluded_rows=0)
    table = defaultdict(blank)
    for s in raw_stats:
        t = table[(s['source'], s['station_raw'], s['day'][:4], s['parameter'])]
        t['raw_rows'] += 1
        t['raw_days'].add(s['day'])
    for e in excluded:
        param = next((s['parameter'] for s in raw_stats if s['source'] == e['source'] and s['station_raw'] == e['station_raw'] and s['day'] == e['day']), 'salinity')
        table[(e['source'], e['station_raw'], e['day'][:4], param)]['excluded_rows'] += 1
    for r in rows:
        t = table[(r['source_dataset'], r['source_station_id'], r['day'][:4], r['parameter'])]
        t['unit'] = r['unit']
        t['integrated_rows'] += 1
        t['new_records'] += 1
        cls = r['duplicate_class']
        if cls in ('SAME_STATISTIC_OTHER_SOURCE', 'COMPARABLE_TIDAL_PEAKS_BOTH', 'COMPARABLE_ONE_TIDAL_PEAK', 'COMPARABLE_OTHER_WINDOW'):
            t[cls.lower()] += 1
        elif cls == 'OTHER_STATISTIC_SAME_DAY':
            t['other_statistic_same_day'] += 1
        elif cls == 'NEW_STATION_DAY':
            t['new_station_days'].add(r['day'])
        if r['linked_station_has_day'] == 'yes':
            t['linked_overlap_days'].add(r['day'])
    out = []
    for (source, station, year, parameter), t in sorted(table.items()):
        out.append(dict(source=source, station_raw=station, station_id=t.get('unit', ''), year=year, parameter=parameter,
                        raw_rows=t['raw_rows'], raw_days=len(t['raw_days']), integrated_rows=t['integrated_rows'],
                        duplicate_records=t['duplicate_records'], same_statistic_other_source=t['same_statistic_other_source'],
                        comparable_tidal_peaks_both=t['comparable_tidal_peaks_both'], comparable_one_tidal_peak=t['comparable_one_tidal_peak'],
                        comparable_other_window=t['comparable_other_window'],
                        other_statistic_same_day=t['other_statistic_same_day'], new_station_days=len(t['new_station_days']),
                        new_records=t['new_records'], linked_station_overlap_days=len(t['linked_overlap_days']),
                        excluded_rows=t['excluded_rows']))
    return out


def write_csv(path, rows, fields):
    with path.open('w', encoding='utf-8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    index, catalog_ids = warehouse()
    zen = {nfc(r['station']): r for r in read(ZEN_ST)}
    a_rows, a_exc, a_raw = app_rows()
    m_rows, m_exc, m_raw, m_new = mekong_rows()
    b_rows, b_exc, b_raw, b_new = xman_rows(zen)
    c_rows, c_exc, c_raw = nmt_rows()
    candidates = a_rows + m_rows + b_rows + c_rows
    for row in candidates:
        classify(row, index)
    duplicates = [r for r in candidates if r['duplicate_class'] == 'DUPLICATE_RECORD']
    rows = [r for r in candidates if r['duplicate_class'] != 'DUPLICATE_RECORD']
    exc = a_exc + m_exc + b_exc + c_exc + [dict(source=r['source_dataset'], line=r['source_ref'], station_raw=r['source_station_id'], day=r['day'],
                                                reason='Trùng bản ghi kho: cùng trạm, loại thống kê, khoảng đo và nguồn') for r in duplicates]
    own = {'APP_MYTHO'} | {sid for sid, *_ in MEKONG_NAMES.values()}
    missing = sorted({r['unit'] for r in a_rows + b_rows if not r['unit'].startswith('XMAN_') and r['unit'] not in own} - catalog_ids)
    if missing:
        raise SystemExit(f'mapped to unknown catalogue ids: {missing}')
    clash = sorted(own & catalog_ids)
    if clash:
        raise SystemExit(f'separate station id collides with catalogue: {clash}')

    stations = [station_entry('APP_MYTHO', 'Mỹ Tho', 'Sông Tiền', None,
                              [r for r in rows if r['unit'] == 'APP_MYTHO'],
                              'Điểm "Mỹ Tho" theo app ĐBSCL V2 (SIWRR), cực đại ngày. App không ghi tọa độ nên chưa đặt lên bản đồ; '
                              'mã APP_MYTHO giữ để nhận diện nguồn.', region='CORE', province_doc='Tiền Giang (nay Đồng Tháp)')]
    for sid, meta in sorted(m_new.items()):
        stations.append(station_entry(sid, meta['name'], meta['branch'], None, [r for r in rows if r['unit'] == sid],
                                      'Điểm phao app MEKONG (Rynan), danh sách tỉnh Đồng Tháp. App không ghi tọa độ; không suy tọa độ từ tên. '
                                      f"Tên trong app: {', '.join(sorted(meta['raw_names']))}."
                                      + (' Chưa xác minh trùng vị trí với trạm Xuân Hòa của danh mục nên giữ riêng.' if sid in LINKED else ''),
                                      region='CORE', province_doc='Đồng Tháp' if 'Đồng Tháp cũ' in meta['branch'] else 'Tiền Giang (nay Đồng Tháp)',
                                      linked=LINKED.get(sid)))
    for sid, meta in sorted(b_new.items()):
        stations.append(station_entry(sid, meta['name'], meta['branch'], meta['location'], [r for r in rows if r['unit'] == sid],
                                      'Trạm bản tin XMAN Bến Tre/Vĩnh Long, chưa có trong danh mục nghiên cứu'))
    for r in read(NMT_ST):
        own_rows = [x for x in rows if x['unit'] == r['station_code']]
        if not own_rows:
            continue
        location = dict(candidate_id=f"nmt:{r['station_code']}", lat=float(r['lat_wgs84_approx']), lon=float(r['lon_wgs84_approx']),
                        coordinate_quality='APPROXIMATE', location_kind='MEASUREMENT_POINT', province='OUTSIDE',
                        basis=f"Bản tin SIWRP, tọa độ quy đổi gần đúng ({r['coordinate_status']}); {r['commune']}, {r['province_doc']}")
        stations.append(station_entry(r['station_code'], f"{r['name']} ({r['doc_code']})", 'Nam Măng Thít (nội đồng)', location, own_rows,
                                      'Điểm nội đồng Nam Măng Thít; kênh/cống, không dùng làm neo sông'))

    fields = SNAPSHOT_FIELDS + EXTRA_FIELDS
    rows.sort(key=lambda r: (r['unit'], r['day'], r['parameter'], r['statistic'], r['observation_time_local'], r['source_dataset']))
    write_csv(OUT / 'observations.csv', rows, fields)
    (OUT / 'stations.json').write_text(json.dumps(stations, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    recon = reconciliation(a_raw + m_raw + b_raw + c_raw, rows, exc)
    write_csv(OUT / 'reconciliation.csv', recon, list(recon[0]))
    write_csv(OUT / 'excluded.csv', exc, ['source', 'line', 'station_raw', 'day', 'reason'])

    def counts(part):
        sal = [r for r in part if r['parameter'] == 'salinity']
        classes = defaultdict(int)
        for r in part:
            classes[r['duplicate_class']] += 1
        return dict(new_records=len(part), new_salinity_records=len(sal),
                    new_station_days=len({(r['unit'], r['day']) for r in sal if r['duplicate_class'] == 'NEW_STATION_DAY'}),
                    classes=dict(sorted(classes.items())))
    groups = dict(app_dbscl_v2=a_rows, mekong=m_rows, xman=b_rows, nam_mang_thit=c_rows)
    manifest = dict(
        created_at_utc=datetime.now(timezone.utc).isoformat(timespec='seconds'),
        script='scripts/processing/build_staging_supplement_20261210.py',
        use_role='INTERNAL research display only. Not loaded into ec_unified; not a model input; rights to redistribute unknown.',
        inputs={p.relative_to(ROOT).as_posix(): sha(p) for p in (APP_HIST, APP_BATCH2, MEKONG, BT, VL, VX, NMT, NMT_W03, NMT_ST, ZEN_ST, SNAPSHOT / 'manifest.json', LIVE)},
        duplicate_rule='Per record on (station, statistic, measuring window, source); see module docstring.',
        counts=dict(total=counts(rows), excluded_rows=len(exc), duplicate_records_vs_warehouse=len(duplicates),
                    **{k: counts([r for r in rows if r in v]) for k, v in groups.items()}),
        statistics=dict(app_daily_max='Cực đại ngày đọc từ biểu đồ app ĐBSCL V2 (chưa xác minh)',
                        app_instant='Số đọc tức thời app MEKONG (giờ ghi trên từng dòng)',
                        period_max='Cực đại kỳ theo bản tin XMAN (‰ ≈ g/L), ngày = ngày cuối kỳ',
                        campaign_sample='Mẫu đợt khảo sát Nam Măng Thít (giờ lấy mẫu không ghi)'),
        forecast_rows=0,
        forecast_note='Các tệp nguồn chỉ có dòng MEASURED/CAMPAIGN_OBSERVATION/observation; bảng dự báo của bản tin chưa được trích. Bộ lọc vẫn loại mọi dòng khác số đo.',
        files={name: sha(OUT / name) for name in ('observations.csv', 'stations.json', 'reconciliation.csv', 'excluded.csv')},
    )
    (OUT / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(manifest['counts'], ensure_ascii=False, indent=1))


if __name__ == '__main__':
    main()
