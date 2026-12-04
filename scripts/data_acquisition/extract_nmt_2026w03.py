"""Extract the Nam Mang Thit bulletin of week 03/2026 (measurement campaign 01/04/2026) into staging CSVs.

Source: https://siwrp.org.vn/admin/upload/03-BT_NMT_tuan_03_2026_gsdb_signed.pdf (already downloaded into data/staging/nammangthit_20261203/raw/).
Station table 1 (page 3) gives X/Y without a stated datum. The document never says which system; the check below shows that
X=600450 / Y=1101604 (MT12 'Song Mang Thit, Tra On') only lands on Tra On if the central meridian is 105 E, so the values are read as
UTM-like transverse Mercator, WGS84 ellipsoid, central meridian 105 E, k0=0.9996, false easting 500000. The error against a VN-2000
provincial zone (k0=0.9999) is below about 100 m. Status is APPROXIMATE, not VERIFIED, until the owner or the publisher confirms the datum.

Salinity (g/L) comes from table 2 (pages 4-7), one row per station. pdftotext scrambles row order, so the row of each station is matched by
the y position of the 'MTn' label and the value in the 'Do man' column (x about 212), using pypdf's text visitor.
Run with the project venv: python -I scripts/data_acquisition/extract_nmt_2026w03.py
"""
import csv
import hashlib
import json
import math
import re
from pathlib import Path

import pypdf

ROOT = Path(__file__).resolve().parents[2]
D = ROOT / 'data/staging/nammangthit_20261203'
PDF = D / 'raw/03-BT_NMT_tuan_03_2026_gsdb_signed.pdf'
URL = 'https://siwrp.org.vn/admin/upload/03-BT_NMT_tuan_03_2026_gsdb_signed.pdf'

STATIONS = {  # code: (name, X, Y, commune, kind)
    'MT1': ('Đầu sông Trà Ngoa', 607966, 1107801, 'Trà Côn', 'canal_head'),
    'MT2': ('Kênh Bưng Trường, Cống Bàu Xếp', 621886, 1117202, 'Hiếu Phụng', 'canal_inside_gate'),
    'MT3': ('Đầu kênh Bông Bốt', 611764, 1091528, 'An Phú Tân', 'canal_head'),
    'MT4': ('Kênh Mây Tức – Ngã Hậu', 633059, 1106117, 'Trung Ngãi', 'canal'),
    'MT5': ('Kênh Trà Ngoa', 625008, 1096756, 'Tam Ngãi', 'canal'),
    'MT6': ('Cống Láng Thé', 643446, 1104839, 'Nhị Long', 'canal_inside_gate'),
    'MT7': ('Rạch Cần Chông', 640652, 1084401, 'Hùng Hòa', 'canal'),
    'MT8': ('Cống Cần Chông', 625998, 1079177, 'Tân Hòa', 'canal_inside_gate'),
    'MT9': ('Cống Trà Cú', 638320, 1072074, 'Trà Cú', 'canal_inside_gate'),
    'MT10': ('Cống La Bang', 651316, 1068315, 'Đôn Châu', 'canal_inside_gate'),
    'MT11': ('Kênh Ba So', 655796, 1082521, 'Nhị Trường', 'canal'),
    'MT12': ('Sông Măng Thít', 600450, 1101604, 'Trà Ôn', 'river_mang_thit'),
    'MT13': ('Sông Măng Thít', 627688, 1123852, 'Quới An', 'river_mang_thit'),
}
SALINITY_G_L = {'MT1': 0.10, 'MT2': 0.20, 'MT3': 0.10, 'MT4': 0.20, 'MT5': 0.20, 'MT6': 0.30, 'MT7': 0.30, 'MT8': 0.50, 'MT9': 0.50, 'MT10': 0.50, 'MT11': 0.70, 'MT12': 0.10, 'MT13': 0.10}


def utm_inverse(easting, northing, lon0=105.0, k0=0.9996, fe=500000.0):
    a, f = 6378137.0, 1 / 298.257223563
    n = f / (2 - f)
    A = a / (1 + n) * (1 + n * n / 4 + n ** 4 / 64)
    beta = [n / 2 - 2 * n ** 2 / 3 + 37 * n ** 3 / 96, n ** 2 / 48 + n ** 3 / 15, 17 * n ** 3 / 480]
    delta = [2 * n - 2 * n ** 2 / 3 - 2 * n ** 3, 7 * n ** 2 / 3 - 8 * n ** 3 / 5, 56 * n ** 3 / 15]
    xi, eta = northing / (k0 * A), (easting - fe) / (k0 * A)
    xi1 = xi - sum(beta[j] * math.sin(2 * (j + 1) * xi) * math.cosh(2 * (j + 1) * eta) for j in range(3))
    eta1 = eta - sum(beta[j] * math.cos(2 * (j + 1) * xi) * math.sinh(2 * (j + 1) * eta) for j in range(3))
    chi = math.asin(math.sin(xi1) / math.cosh(eta1))
    lat = chi + sum(delta[j] * math.sin(2 * (j + 1) * chi) for j in range(3))
    lon = math.radians(lon0) + math.atan2(math.sinh(eta1), math.cos(xi1))
    return math.degrees(lat), math.degrees(lon)


def check_salinity_rows():
    """Re-derive the salinity column from the PDF and compare with the table above (guards against transcription error)."""
    rd = pypdf.PdfReader(str(PDF))
    found = {}
    for pi in range(3, 8):
        items = []
        rd.pages[pi].extract_text(visitor_text=lambda t, cm, tm, fd, fs: items.append((tm[5] + cm[5], tm[4] + cm[4], t.strip())) if t.strip() else None)
        labels = sorted([(y, s) for y, x, s in items if re.fullmatch(r'MT\d+', s) and x < 100], reverse=True)
        vals = [(y, float(s.replace(',', '.'))) for y, x, s in items if 200 < x < 225 and re.fullmatch(r'\d,\d{2}', s)]
        for y, code in labels:  # the label sits a little above or at the row of its values
            near = min(vals, key=lambda v: abs(v[0] - y + 14), default=None)
            if near:
                found[code] = near[1]
    return found


def main():
    sha = hashlib.sha256(PDF.read_bytes()).hexdigest()
    check = check_salinity_rows()
    mismatch = {k: (v, check.get(k)) for k, v in SALINITY_G_L.items() if check.get(k) != v}
    stations, obs = [], []
    for code, (name, x, y, commune, kind) in STATIONS.items():
        lat, lon = utm_inverse(x, y)
        stations.append({'station_code': 'NMT_' + code, 'doc_code': code, 'name': name, 'x_m': x, 'y_m': y, 'lat_wgs84_approx': round(lat, 5), 'lon_wgs84_approx': round(lon, 5),
                         'commune': commune, 'province_doc': 'Vĩnh Long', 'position_kind': kind,
                         'coordinate_status': 'APPROXIMATE_DATUM_UNSTATED', 'main_river_anchor_eligible': 'false', 'anchor_note': 'sông Măng Thít: nhánh nối Cổ Chiên – Hậu, ngoài phạm vi sông Tiền chính; mở rộng nghiên cứu' if kind == 'river_mang_thit' else 'kênh hoặc cống nội đồng: không dùng làm neo sông'})
        obs.append({'station_code': 'NMT_' + code, 'observation_date': '2026-04-01', 'observation_time_local': '', 'type': 'CAMPAIGN_OBSERVATION', 'salinity_g_L': f'{SALINITY_G_L[code]:.2f}',
                    'ec_mS_m': '', 'measured_or_forecast': 'MEASURED', 'published_date': '2026-04-09', 'bulletin': 'Bản tin tuần 03/2026, Viện Quy hoạch Thủy lợi miền Nam',
                    'source_file': PDF.name, 'source_url': URL, 'source_page': '4-7 (table 2)', 'note': 'Giờ lấy mẫu không ghi; độ mặn đo thực, không quy đổi từ EC'})
    for name, rows in (('stations.csv', stations), ('observations.csv', obs)):
        with (D / name).open('w', encoding='utf-8-sig', newline='') as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
    manifest = {'source_id': 'nammangthit_bulletin_2026_w03', 'source_url': URL, 'retrieved_by': 'Claude Code at project owner request', 'sha256': sha, 'bytes': PDF.stat().st_size,
                'license': 'public page; redistribution terms unknown (Viện Quy hoạch Thủy lợi miền Nam / Trung tâm Quy hoạch và Điều tra TNN quốc gia)', 'status': 'STAGING_NOT_INTEGRATED',
                'rows': len(obs), 'salinity_recheck_mismatch': mismatch, 'datum_statement': 'none in document; read as UTM-like CM 105E k0 0.9996 (see script header)'}
    (D / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding='utf-8')
    print('stations', len(stations), 'obs', len(obs), 'recheck mismatches', mismatch)
    for s in stations:
        print(s['station_code'], s['lat_wgs84_approx'], s['lon_wgs84_approx'], s['commune'])


if __name__ == '__main__':
    main()
