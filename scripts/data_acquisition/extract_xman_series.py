"""Extract the OBSERVED station table (period maxima) from every Vinh Long XMAN bulletin.

Column x positions are taken from each page's own header ('Cach', 'Smax', 'Cung ky'), so layout shifts between bulletins are tolerated.
Only pages before the forecast table ('Du bao do man cao nhat tai cac tram') are read. The observed period is the second 'tu ngay ... den ngay ...'
statement (the first is the forecast window in the title). A weekly maximum is never spread over days; 'days of occurrence' stays as text.
The previous-year column is kept, with a per-bulletin flag when every value equals the current one (looks like a template copy, do not use then).
River of a station is taken from the hand-checked bulletin of 30/04/2026 (name + distance); a name not found there stays UNRESOLVED.
Usage: python -X utf8 scripts/data_acquisition/extract_xman_series.py   (needs pypdf)"""
import csv
import hashlib
import re
import unicodedata
from collections import Counter
from pathlib import Path

import pypdf

ROOT = Path(__file__).resolve().parents[2]
D = ROOT / 'data/staging/vinhlong_20261203'


def norm(s):
    return unicodedata.normalize('NFC', re.sub(r'\s+', ' ', s or '')).strip().lower()


def reference():
    rows = csv.DictReader((ROOT / 'data/staging/vilo_xman_20261203/period_max_observed.csv').open(encoding='utf-8-sig'))
    return {norm(r['station_name']): (r['station_name'], r['river'], r['distance_from_mouth_km']) for r in rows}


def page_items(page):
    items = []
    page.extract_text(visitor_text=lambda t, cm, tm, fd, fs: items.append((round(tm[5] + cm[5]), tm[4] + cm[4], t.strip())) if t.strip() else None)
    return items


def observed_rows(reader, last_page):
    out, cols = [], None
    for pi in range(last_page):
        items = page_items(reader.pages[pi])
        head = {}
        for y, x, s in items:
            for key, pat in (('dist', r'^Cách'), ('smax', r'^Smax|^S$'), ('prev', r'^Cùng')):
                if re.search(pat, s) and key not in head:
                    head[key] = x
        if 'dist' in head and 'smax' in head:
            cols = head
        if not cols:
            continue
        d0, s0 = cols['dist'], cols['smax']
        p0 = cols.get('prev', s0 + 165)
        lines = {}
        for y, x, s in items:
            lines.setdefault(y, []).append((x, s))
        for y in sorted(lines, reverse=True):
            tk = sorted(lines[y])
            join = lambda lo, hi: ''.join(s for x, s in tk if lo <= x < hi)
            dist = join(d0 - 8, s0 - 14)
            name = ' '.join(s for x, s in tk if d0 - 160 <= x < d0 - 8)
            smax = join(s0 - 14, s0 + 30)
            if not re.fullmatch(r'\d{1,2}([.,]\d)?', dist or 'x') or not name or re.search(r'Sông|Trạm|Cửa sông|ngày|đến|/\s*\d', name) or len(name) > 30:
                continue
            value = smax.replace(',', '.')
            out.append({'station_name_doc': name, 'distance_km_doc': dist.replace(',', '.'), 'salinity_max_permil': value if re.fullmatch(r'\d{1,2}(\.\d+)?', value) else '',
                        'days_text': join(s0 + 30, p0 - 12), 'previous_year_text': join(p0 - 12, p0 + 90), 'page': pi + 1})
    return out


def main():
    ref = reference()
    log = {r['file']: r for r in csv.DictReader((D / 'download_log_ALL.csv').open(encoding='utf-8-sig')) if r['status'] == 'ok'}
    rows, summary = [], []
    for name in sorted(n for n in log if n.startswith('VILO_XMAN')):
        path = D / 'raw' / name
        reader = pypdf.PdfReader(str(path))
        texts = [p.extract_text() or '' for p in reader.pages]
        flat = re.sub(r'\s+', ' ', ' '.join(texts))
        periods = re.findall(r'từ ngày\s*(\d{1,2})(?:\s*/\s*(\d{1,2}))?(?:\s*/\s*\d{4})?\s*đến\s*(?:ngày\s*)?(\d{1,2})\s*/\s*(\d{1,2})\s*/\s*(20\d\d)', flat, re.I)
        forecast = next((i for i, t in enumerate(texts) if re.search(r'Dự báo độ mặn cao nhất tại các trạm', re.sub(r'\s+', ' ', t))), None)
        if len(periods) < 2 or forecast is None:
            summary.append({'file': name, 'status': 'no_observed_table_or_period', 'rows': 0, 'with_value': 0, 'period_start': '', 'period_end': '', 'prev_year_identical': ''})
            continue
        d1, m1, d2, m2, year = periods[1]
        start = '%s-%02d-%02d' % (year, int(m1 or m2), int(d1))
        end = '%s-%02d-%02d' % (year, int(m2), int(d2))
        if start > end:   # window crossing a month boundary written without the start month
            start = '%s-%02d-%02d' % (year, int(m2) - 1, int(d1))
        found = observed_rows(reader, forecast)
        pairs = [(r['salinity_max_permil'], r['previous_year_text'].replace(',', '.')) for r in found if r['salinity_max_permil'] and r['previous_year_text']]
        identical = bool(pairs) and all(a == b for a, b in pairs)
        sha = hashlib.sha256(path.read_bytes()).hexdigest()
        for r in found:
            known = ref.get(norm(r['station_name_doc']))
            rows.append({'bulletin_file': name, 'period_start': start, 'period_end': end, 'type': 'PERIOD_MAX', 'measured_or_forecast': 'MEASURED',
                         **r, 'river': known[1] if known else 'UNRESOLVED', 'station_name': known[0] if known else r['station_name_doc'],
                         'distance_matches_reference': '' if not known or known[2] in ('', 'None') else str(abs(float(known[2]) - float(r['distance_km_doc'])) < 0.6).lower(),
                         'previous_year_identical_in_bulletin': str(identical).lower(), 'source_url': log[name]['document_url'], 'sha256': sha})
        summary.append({'file': name, 'status': 'extracted', 'rows': len(found), 'with_value': sum(1 for r in found if r['salinity_max_permil']), 'period_start': start, 'period_end': end, 'prev_year_identical': str(identical).lower()})
    for fname, data in (('xman_period_max.csv', rows), ('xman_extraction_summary.csv', summary)):
        with (D / fname).open('w', encoding='utf-8-sig', newline='') as f:
            w = csv.DictWriter(f, fieldnames=list(data[0]))
            w.writeheader()
            w.writerows(data)
    for s in summary:
        print(s)
    print('rows', len(rows), 'river', Counter(r['river'] for r in rows), 'distance mismatches', sum(1 for r in rows if r['distance_matches_reference'] == 'false'))
    print('unresolved names', sorted({r['station_name_doc'] for r in rows if r['river'] == 'UNRESOLVED'})[:20])
    ref_rows = {norm(r['station_name']): r['salinity_max_permil'] for r in csv.DictReader((ROOT / 'data/staging/vilo_xman_20261203/period_max_observed.csv').open(encoding='utf-8-sig'))}
    got = {norm(r['station_name']): r['salinity_max_permil'] for r in rows if r['bulletin_file'] == 'VILO_XMAN_20260430_1700.pdf'}
    diff = [(k, v, got.get(k)) for k, v in ref_rows.items() if v and (got.get(k) in (None, '') or float(got[k]) != float(v))]
    print('check 30/04 vs hand-checked: differences', diff[:8], len(diff))


if __name__ == '__main__':
    main()
