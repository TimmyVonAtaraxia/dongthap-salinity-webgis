"""Extract MEASURED salinity (g/L) of stations MT1..MT13 from every downloaded Nam Mang Thit bulletin.

Only a table whose caption/header says it is a measurement result ('Ket qua do/quan trac ... ngay d/m/y') is read; forecast tables ('Ket qua du bao') never are.
The salinity column is located from the header word 'man'; the row from the cell holding the MT code. Values outside 0..40 are rejected.
Deduplicated on (station, measurement date): a bulletin that republishes an earlier campaign is not a new measurement; disagreements are listed.
Usage: python -X utf8 scripts/data_acquisition/extract_nmt_series.py   (needs pdfplumber)"""
import csv
import hashlib
import re
from collections import Counter, defaultdict
from pathlib import Path

import pdfplumber

D = Path(__file__).resolve().parents[2] / 'data/staging/siwrp_20261203'
CAP = re.compile(r'Kết quả\s+(đo đạc|đo|quan trắc|giám sát|phân tích)[^\n]{0,60}?ngày\s*(\d{1,2})\s*/\s*(\d{1,2})\s*/\s*(20\d\d)', re.I)
CHECK_W03 = [0.10, 0.20, 0.10, 0.20, 0.20, 0.30, 0.30, 0.50, 0.50, 0.50, 0.70, 0.10, 0.10]


def num(s):
    s = (s or '').strip().replace(',', '.')
    return float(s) if re.fullmatch(r'\d{1,2}(\.\d+)?', s) else None


def salinity_column(table):
    for r in table[:6]:
        for i, c in enumerate(r):
            if c and re.search(r'\bmặn\b|S\s*‰', c.replace('\n', ' '), re.I):
                return i
    return None


def parse(path):
    out, captions, date, col = [], 0, None, None
    with pdfplumber.open(path) as pdf:
        for pi, page in enumerate(pdf.pages):
            text = page.extract_text() or ''
            m = CAP.search(text)
            if m:
                captions += 1
                date = '%s-%02d-%02d' % (m.group(4), int(m.group(3)), int(m.group(2)))
            if not date:
                continue
            if re.search(r'Kết quả dự báo', text, re.I) and not m:
                break   # the measured section has ended
            for table in page.extract_tables():
                c = salinity_column(table)
                if c is not None:
                    col = c
                if col is None:
                    continue
                for r in table:
                    code = None
                    for cell in r[:3]:
                        mm = re.search(r'\bMT\s?(\d{1,2})\b', cell or '')
                        if mm:
                            code = int(mm.group(1))
                            break
                    if code:
                        # merged header cells shift columns between bulletins, so read the row itself: pH, water temperature, salinity are consecutive numbers
                        values = [x for x in (num(c) for c in r[1:] if c and 'MT' not in c) if x is not None]
                        for i in range(len(values) - 2):
                            if 4 <= values[i] <= 10 and 20 <= values[i + 1] <= 36 and 0 <= values[i + 2] <= 40:
                                out.append((code, date, values[i + 2], pi + 1))
                                break
    return out, captions


def main():
    log = {r['file']: r for r in csv.DictReader((D / 'download_log_nam_mang_thit.csv').open(encoding='utf-8-sig')) if r['status'] == 'ok'}
    rows, status = [], []
    for name in sorted(log):
        try:
            found, captions = parse(D / 'raw' / name)
        except Exception as e:  # a broken PDF must not stop the batch; it is reported
            status.append((name, 'error:' + type(e).__name__, 0))
            continue
        state = 'extracted' if found else ('caption_but_no_values' if captions else 'no_measurement_table')
        status.append((name, state, len(found)))
        for code, date, v, page in found:
            rows.append({'station_code': 'NMT_MT%d' % code, 'observation_date': date, 'type': 'CAMPAIGN_OBSERVATION', 'salinity_g_L': v, 'source_file': name, 'source_url': log[name]['document_url'], 'sha256': log[name]['sha256'], 'page': page})
    seen, conflicts = {}, []
    for r in rows:
        k = (r['station_code'], r['observation_date'])
        if k not in seen:
            seen[k] = r
        elif seen[k]['salinity_g_L'] != r['salinity_g_L']:
            conflicts.append((k, seen[k]['source_file'], seen[k]['salinity_g_L'], r['source_file'], r['salinity_g_L']))
    uniq = sorted(seen.values(), key=lambda r: (r['observation_date'], int(r['station_code'].rsplit('MT', 1)[1])))
    with (D / 'nmt_observations.csv').open('w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=list(uniq[0]))
        w.writeheader()
        w.writerows(uniq)
    with (D / 'extraction_status.csv').open('w', encoding='utf-8-sig', newline='') as f:
        w = csv.writer(f)
        w.writerow(['file', 'status', 'rows'])
        w.writerows(status)
    per_date = defaultdict(int)
    for r in uniq:
        per_date[r['observation_date']] += 1
    print('files', len(status), Counter(s for _, s, _ in status))
    print('rows', len(rows), 'unique station-date', len(uniq), 'dates', len(per_date), 'stations/date', Counter(per_date.values()), 'conflicts', len(conflicts))
    for c in conflicts[:6]:
        print(' conflict', c)
    got = {r['station_code']: r['salinity_g_L'] for r in uniq if r['observation_date'] == '2026-04-01'}
    print('check 2026-04-01 vs hand-checked:', [got.get('NMT_MT%d' % i) for i in range(1, 14)] == CHECK_W03, [got.get('NMT_MT%d' % i) for i in range(1, 14)])
    print('years', Counter(d[:4] for d in per_date))


if __name__ == '__main__':
    main()
