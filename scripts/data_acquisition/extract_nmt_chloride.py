"""2023 Nam Mang Thit bulletins report MEASURED chloride (Cl-, mg/L), not salinity. Extract it as its own quantity; no conversion to salinity or EC.
Row rule: a cell with MT01..MT13, then pH (4..10), then Cl- as the next number (header of that column must contain 'Cl').
Then refine the 222-document classification with the result.
Run: python -X utf8 scripts/data_acquisition/extract_nmt_chloride.py   (pdfplumber)"""
import csv
import re
import unicodedata
from collections import Counter
from pathlib import Path

import pdfplumber

D = Path(__file__).resolve().parents[2] / 'data/staging/siwrp_20261203'


def num(c):
    s = (c or '').strip()
    if re.fullmatch(r'\d{1,3}(\.\d{3})+', s):   # 2.400 style thousands
        s = s.replace('.', '')
    s = s.replace(',', '.')
    return float(s) if re.fullmatch(r'\d+(\.\d+)?', s) else None


def parse(path):
    out, date, header_ok = [], '', False
    with pdfplumber.open(path) as pdf:
        for pi, page in enumerate(pdf.pages[:9]):
            text = unicodedata.normalize('NFC', page.extract_text() or '')
            m = re.search(r'đợt đo ngày\s*(\d{1,2})\s*/\s*(\d{1,2})\s*/\s*(20\d\d)', text, re.I)
            if m and not date:
                date = '%s-%02d-%02d' % (m.group(3), int(m.group(2)), int(m.group(1)))
            if re.search(r'Kết quả dự báo', text) and out:
                break
            for table in page.extract_tables():
                flat = ' '.join(str(c) for row in table[:3] for c in row if c)
                if re.search(r'pH', flat) and re.search(r'\bCl', flat):
                    header_ok = True
                if not header_ok:
                    continue
                for row in table:
                    code = None
                    for cell in row[:3]:
                        mm = re.fullmatch(r'\s*MT\s?0?(\d{1,2})\s*', cell or '')
                        if mm:
                            code = int(mm.group(1))
                    if not code:
                        continue
                    values = [x for x in (num(c) for c in row[1:] if c and 'MT' not in c) if x is not None]
                    if len(values) > 1 and 4 <= values[0] <= 10:
                        out.append((code, values[1], pi + 1))
    return date, out


def main():
    log = {r['file']: r for r in csv.DictReader((D / 'download_log_nam_mang_thit.csv').open(encoding='utf-8-sig'))}
    cls = list(csv.DictReader((D / 'classification_222.csv').open(encoding='utf-8-sig')))
    rows, got = {}, {}
    for c in cls:
        if '2023' not in c['file'] + c['title'] or c['class'] == 'FORECAST_ONLY':
            continue
        date, found = parse(D / 'raw' / c['file'])
        got[c['file']] = len(found)
        for code, value, page in found:
            rows.setdefault(('NMT_MT%d' % code, date), {'station_code': 'NMT_MT%d' % code, 'observation_date': date, 'type': 'CAMPAIGN_OBSERVATION', 'quantity': 'chloride', 'value': value, 'unit': 'mg/L', 'source_file': c['file'], 'source_url': log[c['file']]['document_url'], 'page': page})
    data = sorted(rows.values(), key=lambda r: (r['observation_date'], int(r['station_code'].rsplit('MT', 1)[1])))
    with (D / 'nmt_chloride_2023.csv').open('w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=list(data[0]))
        w.writeheader()
        w.writerows(data)
    for c in cls:
        year = (re.search(r'20(1[6-9]|2[0-6])', c['title'] + ' ' + c['file']) or [''])[0]
        if got.get(c['file']):
            c['class'] = 'MEASURED_CHLORIDE_TABLE_EXTRACTED'
        elif c['class'] == 'MEASURED_TEXT_OR_UNREAD_TABLE' and year in ('2016', '2017', '2018'):
            c['class'] = 'MEASURED_CHART_ONLY'   # checked on rendered pages: charts without value labels, ranges in prose
    with (D / 'classification_222.csv').open('w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=list(cls[0]))
        w.writeheader()
        w.writerows(cls)
    print('chloride rows', len(data), 'dates', len({r['observation_date'] for r in data}), 'per date', Counter(Counter(r['observation_date'] for r in data).values()))
    print('files', got)
    print('classes', dict(Counter(c['class'] for c in cls)))


if __name__ == '__main__':
    main()
