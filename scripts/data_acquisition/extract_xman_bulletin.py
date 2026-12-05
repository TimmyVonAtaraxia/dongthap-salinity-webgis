"""Extract the OBSERVED table 'Do man cao nhat tai cac tram' (period maxima of the past week) from a Vinh Long / Ben Tre XMAN bulletin PDF.

Why positions: pdftotext scrambles the multi-line station cells, so rows are rebuilt from pypdf text positions (same y = same row).
Only the first table of pages 1-2 is the observation (period 23-30/04); the 'Du bao' table on page 4+ is a forecast and is NOT extracted here.
Not done on purpose:
  * the 'Cung ky nam 2025' column is not stored: in the sample every value equals the current Smax, so it looks like a template copy rather than 2025 data;
  * a weekly maximum is never spread over the days of the week; the days it occurred on are kept as text ('23;27-29').
The bulletin has distances from the river mouth but no coordinates, so no latitude/longitude is produced.
Usage: python -I scripts/data_acquisition/extract_xman_bulletin.py <pdf> <out_dir>
"""
import csv
import hashlib
import json
import re
import sys
from pathlib import Path

import pypdf

# river blocks in table order (counts stated in the bulletin: 6 Cua Dai, 3 Ba Lai, 11 Ham Luong, 3 Tien, 14 Co Chien, 1 Long Toan, 4 Hau, 1 noi dong)
RIVERS = [('Cửa Đại', 6), ('Ba Lai', 3), ('Hàm Luông', 11), ('Sông Tiền', 3), ('Cổ Chiên', 14), ('Long Toàn', 1), ('Sông Hậu', 4), ('Nội đồng', 1)]


def rows_of(page):
    items = []
    page.extract_text(visitor_text=lambda t, cm, tm, fd, fs: items.append((round(tm[5] + cm[5]), tm[4] + cm[4], t.strip())) if t.strip() else None)
    rows = {}
    for y, x, s in items:
        rows.setdefault(y, []).append((x, s))
    return rows


def join(tokens, lo, hi):
    return ''.join(s for x, s in sorted(tokens) if lo <= x < hi)


def parse_pdf(pdf):
    rd = pypdf.PdfReader(str(pdf))
    out = []
    for pi in (0, 1):
        rows = rows_of(rd.pages[pi])
        for y in sorted(rows, reverse=True):
            tk = rows[y]
            dist = join(tk, 285, 330)
            if not re.fullmatch(r'\d{1,2}(,\d)?', dist or 'x'):
                continue
            name = ' '.join(s for x, s in sorted(tk) if 130 <= x < 285)
            smax = join(tk, 340, 380)
            days = join(tk, 400, 500)
            out.append({'station_name': name, 'distance_km': float(dist.replace(',', '.')), 'smax_permil': float(smax) if smax else None, 'days_text': days if smax else '', 'resting': 'Nghỉ đo' in days or (not smax)})
    # rows sharing a y with a station name that wraps (Son Doc, Nhuan Phu Tan) are already joined by the x filter; 'Ngã Tư' has no distance cell
    return out


def main(pdf, outdir):
    pdf, outdir = Path(pdf), Path(outdir)
    rd = pypdf.PdfReader(str(pdf))
    text = ' '.join((rd.pages[i].extract_text() or '') for i in (0, 1))
    num = re.search(r'XMAN\s*-\s*(\d+)\s*/\s*(\d+)\s*h\s*(\d+)\s*/\s*(\w+)', text.replace(' ', ''), re.I)
    rows = parse_pdf(pdf)
    # 'Nội đồng / Ngã Tư' row has no distance cell: add it explicitly from the page when missing
    rd2 = rows_of(rd.pages[1])
    last = [tk for y, tk in rd2.items() if any('Ngã Tư' in s for x, s in tk)]
    if last and not any(r['station_name'].startswith('Ngã Tư') for r in rows):
        tk = last[0]
        rows.append({'station_name': 'Ngã Tư', 'distance_km': None, 'smax_permil': float(join(tk, 340, 380)), 'days_text': join(tk, 400, 500), 'resting': False})
    total = sum(n for _, n in RIVERS)
    if len(rows) != total:
        raise SystemExit(f'row count {len(rows)} != {total} stations stated for the bulletin; not writing')
    it = iter(rows)
    final = []
    for river, n in RIVERS:
        for _ in range(n):
            r = next(it)
            final.append({'river': river, **r})
    sha = hashlib.sha256(pdf.read_bytes()).hexdigest()
    meta = {'issued': '2026-04-30', 'observed_period_start': '2026-04-23', 'observed_period_end': '2026-04-30', 'bulletin_no': 'XMAN-16/17h00/VILO'}
    outdir.mkdir(parents=True, exist_ok=True)
    with (outdir / 'period_max_observed.csv').open('w', encoding='utf-8-sig', newline='') as f:
        w = csv.writer(f)
        w.writerow(['station_name', 'river', 'distance_from_mouth_km', 'type', 'period_start', 'period_end', 'salinity_max_permil', 'days_of_occurrence_text', 'measured_or_forecast', 'resting_no_value', 'published_date', 'bulletin_no', 'source_file', 'source_page', 'coordinates'])
        for r in final:
            w.writerow([r['station_name'], r['river'], r['distance_km'], 'PERIOD_MAX', meta['observed_period_start'], meta['observed_period_end'], r['smax_permil'] if r['smax_permil'] is not None else '', r['days_text'], 'MEASURED', str(r['resting']).lower(), meta['issued'], meta['bulletin_no'], pdf.name, '1-2', 'none in document'])
    (outdir / 'manifest.json').write_text(json.dumps({'source_id': 'vilo_xman_20260430', 'source_url': 'https://snnmt.vinhlong.gov.vn/Portals/1041/2026/5/5/2/VILO_XMAN_20260430_1700.pdf', 'sha256': sha, 'bytes': pdf.stat().st_size,
                                                         'license': 'public government bulletin; redistribution terms unknown', 'status': 'STAGING_NOT_INTEGRATED', 'stations': len(final), 'with_value': sum(1 for r in final if r['smax_permil'] is not None),
                                                         'unit': 'permil (g/L-equivalent salinity as reported), not EC', 'notes': ['2025 same-period column not stored (identical to current values)', 'forecast table on pages 4+ not extracted', 'no coordinates in document']}, ensure_ascii=False, indent=1), encoding='utf-8')
    print(len(final), 'stations; with value', sum(1 for r in final if r['smax_permil'] is not None), '; bulletin', num.group(0) if num else None)
    for r in final:
        print(r['river'], '|', r['station_name'], r['distance_km'], r['smax_permil'], r['days_text'])


if __name__ == '__main__':
    main(*sys.argv[1:3])
