"""Discovery: collect every PDF link (with its title) from the SIWRP category pages that list bulletins, then classify by irrigation scheme.
Polite: one request per category page, 2 s apart. Writes data/staging/siwrp_20261203/url_inventory.csv.
Usage: python -X utf8 scripts/data_acquisition/siwrp_inventory.py   (system Python with requests + beautifulsoup4)"""
import csv
import re
import time
from pathlib import Path
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

OUT = Path(__file__).resolve().parents[2] / 'data/staging/siwrp_20261203'
H = {'User-Agent': 'research-fetch/1.0'}
PAGES = ['https://siwrp.org.vn/news/khu-vuc-dbscl_435.html', 'https://siwrp.org.vn/news/han-han-xam-nhap-man_424.html', 'https://siwrp.org.vn/news/han-han-xam-nhap-man_430.html']
SCHEMES = [('nam_mang_thit', r'Măng Thít|NMT'), ('go_cong', r'Gò Công'), ('bao_dinh', r'Bảo Định'), ('bac_ben_tre', r'Bắc Bến Tre|Ba Lai'), ('nam_ben_tre', r'Nam Bến Tre|Mỏ Cày'),
           ('quan_lo_phung_hiep', r'Quản Lộ|QLPH'), ('cai_lon_cai_be', r'Cái Lớn'), ('tiep_nhat', r'Tiếp Nhật|Long Phú'), ('xam_nhap_man', r'xâm nhập mặn|độ mặn|XNM'), ('other', r'.')]


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    rows = {}
    for page in PAGES:
        r = requests.get(page, headers=H, timeout=90)
        soup = BeautifulSoup(r.content, 'html.parser', from_encoding='utf-8')
        n = 0
        for a in soup.find_all('a', href=True):
            url = urljoin(page, a['href'].strip())
            if not url.lower().split('?')[0].endswith(('.pdf', '.doc', '.docx', '.xls', '.xlsx')):
                continue
            title = (a.get('title') or a.get_text(' ', strip=True)).strip()
            if url not in rows or (title and not rows[url]['title']):
                rows[url] = {'source': 'siwrp', 'parent_page': page, 'document_url': url, 'title': title, 'scheme': ''}
                n += 1
        print(page, r.status_code, 'new links', n)
        time.sleep(2)
    for row in rows.values():
        text = row['title'] + ' ' + row['document_url'].rsplit('/', 1)[-1]
        row['scheme'] = next(name for name, pat in SCHEMES if re.search(pat, text, re.I))
        m = re.search(r'(20[12]\d)', row['title']) or re.search(r'(20[12]\d)', row['document_url'])
        row['year_hint'] = m.group(1) if m else ''
    with (OUT / 'url_inventory.csv').open('w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=['source', 'parent_page', 'document_url', 'title', 'scheme', 'year_hint'])
        w.writeheader()
        w.writerows(sorted(rows.values(), key=lambda x: (x['scheme'], x['year_hint'], x['document_url'])))
    import collections
    print(len(rows), 'documents')
    for k, v in sorted(collections.Counter((r['scheme'], r['year_hint']) for r in rows.values()).items()):
        print(k, v)


if __name__ == '__main__':
    main()
