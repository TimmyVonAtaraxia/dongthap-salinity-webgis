"""Tach bang do man tren song trong cac ban tin thuyloitiengiang.vn da luu (HTTP, chua xac thuc). Chi doc raw/, ghi csv canh no."""
import csv, glob, hashlib, html, re, sys
from pathlib import Path
BASE = Path('data/staging/public_supplement_20261208_http')
G = re.compile(r'(?:\d+,\d+\(\d+h\d+\)\s+){3,4}')
G1 = re.compile(r'(\d+,\d+)\((\d+h\d+)\)')
def txt(t):
    t = re.sub(r'<script.*?</script>|<style.*?</style>', '', t, flags=re.S)
    t = re.sub(r'<[^>]+>', ' ', t)
    return re.sub(r'\s+', ' ', html.unescape(t).replace('\xa0', ' '))
rows = []
for p in sorted((BASE / 'raw').glob('thuyloitiengiang_id*.html')):
    raw = p.read_bytes(); t = txt(raw.decode('utf-8'))
    d = re.search(r'ngày (\d\d)/(\d\d)/(\d{4})', t); year = d[3]; date = f'{d[3]}-{d[2]}-{d[1]}'
    s = t.find('ĐỘ MẶN TRÊN SÔNG'); e = t.find('MỰC NƯỚC ĐỒNG', s); sec = t[s:e]
    hdr = re.search(r'7h00 (\d\d)/(\d\d)/(\d{4})\s+((?:(?:Sáng|Chiều) \d\d/\d\d\s*)+)', sec)
    lab = re.findall(r'(Sáng|Chiều) (\d\d)/(\d\d)', hdr.group(4)) if hdr else []
    labels = [f"{year}-{m}-{dd} {'AM' if k == 'Sáng' else 'PM'}" for k, dd, m in lab]
    d07 = f'{hdr[3]}-{hdr[2]}-{hdr[1]}' if hdr else ''
    ms = list(G.finditer(sec)); prev = sec[hdr.end():ms[0].start()].strip()
    for k, m in enumerate(ms):
        vals = G1.findall(m.group(0)); end = ms[k + 1].start() if k + 1 < len(ms) else len(sec)
        seg = sec[m.end():end]; nums = list(re.finditer(r'\d+,\d+', seg)); v = nums[-1] if nums else None
        name = re.sub(r'^Trên sông (Tiền|cửa Trung)\s+', '', prev); name = re.sub(r'^Trên sông Soài Rạp, Vàm Cỏ và kênh Chợ Gạo\s+', '', name)
        mapped = len(vals) == len(labels)
        row = dict(report_date=date, station=name, date_07h=d07, value_07h_g_per_l=v[0].replace(',', '.') if v else '', n_readings=len(vals), labels_mapped=mapped)
        for i in range(4):
            row[f'peak{i+1}_label'] = labels[i] if mapped and i < len(labels) else ''
            row[f'peak{i+1}_g_per_l'] = vals[i][0].replace(',', '.') if i < len(vals) else ''
            row[f'peak{i+1}_time'] = vals[i][1] if i < len(vals) else ''
        row.update(source_file=p.name, source_sha256=hashlib.sha256(raw).hexdigest(), transport='http_unverified')
        rows.append(row); prev = seg[v.end():].strip() if v else ''
rows.sort(key=lambda r: (r['report_date'], r['station']))
out = BASE / 'salinity_river_bulletins.csv'
with out.open('w', newline='', encoding='utf-8') as f:
    w = csv.DictWriter(f, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
print(len(rows), 'rows', len({r['report_date'] for r in rows}), 'reports')
