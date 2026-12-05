"""Classify every downloaded Nam Mang Thit PDF (222) by what measured salinity it really carries. Text-based, no digitising of charts.
Run: python -X utf8 scripts/data_acquisition/classify_siwrp.py   (pypdf)"""
import csv
import re
import unicodedata
from collections import Counter
from pathlib import Path

import pypdf

D = Path(__file__).resolve().parents[2] / 'data/staging/siwrp_20261203'


def main():
    log = [r for r in csv.DictReader((D / 'download_log_nam_mang_thit.csv').open(encoding='utf-8-sig'))]
    status = {r['file']: r for r in csv.DictReader((D / 'extraction_status.csv').open(encoding='utf-8-sig'))}
    obs = list(csv.DictReader((D / 'nmt_observations.csv').open(encoding='utf-8-sig')))
    extracted_dates = {r['observation_date'] for r in obs}
    out = []
    for r in log:
        name, title = r['file'], r['title']
        try:
            pages = pypdf.PdfReader(str(D / 'raw' / name)).pages
            text = unicodedata.normalize('NFC', re.sub(r'\s+', ' ', ' '.join((p.extract_text() or '') for p in pages[:14])))
        except Exception as e:
            out.append({'file': name, 'title': title, 'class': 'ERROR_UNREADABLE', 'measure_date': '', 'detail': type(e).__name__, 'pages': ''})
            continue
        m = re.search(r'đợt đo ngày\s*(\d{1,2})\s*/\s*(\d{1,2})\s*/\s*(20\d\d)', text, re.I)
        date = '%s-%02d-%02d' % (m.group(3), int(m.group(2)), int(m.group(1))) if m else ''
        summary = bool(re.search(r'tổng hợp|tổng kết|BCTH|Tong hop', name + ' ' + title, re.I))
        measured_section = bool(re.search(r'(Kết quả|Giám sát)[^.]{0,40}(giám sát|quan trắc|đo đạc|đo)[^.]{0,40}ngày', text, re.I))
        salinity_words = bool(re.search(r'độ mặn|Clorua|Cl-', text, re.I))
        chart = bool(re.search(r'Hình\s*\d+\s*[.:]?\s*(Giá trị|Kết quả|Diễn biến)[^.]{0,30}(mặn|Cl|EC)', text, re.I))
        n = int(status.get(name, {}).get('rows') or 0)
        if len(text.strip()) < 400:
            cls = 'SCAN_OR_NO_TEXT'
        elif n:
            cls = 'MEASURED_TABLE_EXTRACTED'
        elif summary:
            cls = 'SUMMARY_REPORT_NOT_EXTRACTED'
        elif measured_section or date:
            if date in extracted_dates:
                cls = 'REPUBLISHES_EXTRACTED_CAMPAIGN'
            elif chart:
                cls = 'MEASURED_CHART_ONLY'
            elif salinity_words and measured_section:
                cls = 'MEASURED_TEXT_OR_UNREAD_TABLE'
            else:
                cls = 'FORECAST_ONLY'
        else:
            cls = 'FORECAST_ONLY'
        year = (re.search(r'20(1[6-9]|2[0-6])', title + ' ' + name) or [''])[0]
        out.append({'file': name, 'title': title, 'class': cls, 'measure_date': date, 'detail': 'year ' + year, 'pages': len(pages)})
    with (D / 'classification_222.csv').open('w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=list(out[0]))
        w.writeheader()
        w.writerows(out)
    print(len(out), dict(Counter(r['class'] for r in out)))
    by = Counter((r['class'], r['detail'][-4:]) for r in out)
    for c in sorted({r['class'] for r in out}):
        print(c, {y: n for (cc, y), n in sorted(by.items()) if cc == c})
    print('summary reports:', [r['file'] for r in out if r['class'] == 'SUMMARY_REPORT_NOT_EXTRACTED'])
    print('unread:', [r['file'] for r in out if r['class'] == 'MEASURED_TEXT_OR_UNREAD_TABLE'][:25])
    inv = list(csv.DictReader((D / 'url_inventory.csv').open(encoding='utf-8-sig')))
    rest = [r for r in inv if r['scheme'] != 'nam_mang_thit']
    systems = Counter('Ô Môn - Xà No' if re.search(r'Ô Môn|OMXN', r['title'] + r['document_url'], re.I) else 'khác' for r in rest)
    print('other documents', len(rest), dict(systems))
    print('other-than-OMXN titles:', [r['title'][:80] for r in rest if not re.search(r'Ô Môn|OMXN', r['title'] + r['document_url'], re.I)][:12])


if __name__ == '__main__':
    main()
