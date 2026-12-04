"""Crawl the Vinh Long agriculture portal category listing by following its own ASP.NET pager (the same POST a click on the page number sends),
keep salinity articles, open each and collect attached documents. Polite: 1 s between requests, hard page cap.
Writes data/staging/vinhlong_20261203/{articles.csv,url_inventory.csv}. Usage: python -X utf8 vinhlong_crawl.py [max_pages] [category_url...]"""
import csv
import re
import sys
import time
from pathlib import Path
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

OUT = Path(__file__).resolve().parents[2] / 'data/staging/vinhlong_20261203'
BASE = 'https://snnmt.vinhlong.gov.vn'
CATS = [BASE + '/tin-tuc/tinh-hinh-san-xuat/phong-chong-thien-tai-tkcn']
KEY = re.compile(r'xâm nhập mặn|độ mặn|hạn mặn|XMAN|nhập mặn|đo mặn', re.I)
H = {'User-Agent': 'research-fetch/1.0'}
DOC = re.compile(r'\.(pdf|docx?|xlsx?)(\?|$)', re.I)


def soup_of(r):
    return BeautifulSoup(r.content, 'html.parser', from_encoding='utf-8')


def hidden(soup):
    return {i['name']: i.get('value', '') for i in soup.find_all('input', type='hidden') if i.get('name')}


def links_of(soup, page):
    return [(urljoin(page, a['href']), a.get_text(' ', strip=True) or a.get('title', '')) for a in soup.find_all('a', href=True) if not a['href'].startswith('javascript:')]


def crawl_category(s, url, max_pages, found, seen_titles):
    r = s.get(url, headers=H, timeout=60)
    soup, page = soup_of(r), 1
    while True:
        new = 0
        for href, title in links_of(soup, url):
            if 'ID=' in href and title:
                if href not in seen_titles:
                    seen_titles[href] = title
                    new += 1
                    if KEY.search(title):
                        found[href] = title
        print('page', page, 'new articles', new, 'salinity so far', len(found), flush=True)
        if page >= max_pages or new == 0 and page > 1:
            break
        pager = [a for a in soup.find_all('a', href=True) if "DataPager1" in a['href'] and a.get_text(strip=True) == '>']
        if not pager:
            break
        target = re.search(r"__doPostBack\('([^']+)'", pager[0]['href']).group(1)
        data = hidden(soup)
        data.update({'__EVENTTARGET': target, '__EVENTARGUMENT': ''})
        time.sleep(1)
        r = s.post(url, data=data, headers=H, timeout=90)
        if r.status_code != 200:
            print('stop: http', r.status_code)
            break
        soup, page = soup_of(r), page + 1


def main(max_pages=60, *cats):
    OUT.mkdir(parents=True, exist_ok=True)
    s = requests.Session()
    found, seen = {}, {}
    for c in cats or CATS:
        print('category', c)
        crawl_category(s, c, int(max_pages), found, seen)
    docs = []
    for i, (url, title) in enumerate(found.items()):
        try:
            r = s.get(url, headers=H, timeout=60)
        except requests.RequestException as e:
            docs.append({'article_url': url, 'article_title': title, 'document_url': '', 'publication_date': '', 'note': type(e).__name__})
            continue
        soup = soup_of(r)
        date = (re.search(r'\b(\d{1,2}/\d{1,2}/20\d\d)\b', soup.get_text(' ')) or [''])[0]
        hrefs = [urljoin(url, t.get(a)) for tag, a in (('a', 'href'), ('iframe', 'src'), ('embed', 'src'), ('object', 'data')) for t in soup.find_all(tag) if t.get(a)]
        got = [h for h in dict.fromkeys(hrefs) if DOC.search(h)]
        for h in got or ['']:
            docs.append({'article_url': url, 'article_title': title, 'document_url': h, 'publication_date': date, 'note': '' if h else 'no_attachment'})
        time.sleep(1)
    with (OUT / 'articles.csv').open('w', encoding='utf-8-sig', newline='') as f:
        w = csv.writer(f)
        w.writerow(['url', 'title', 'salinity'])
        w.writerows([(u, t, int(u in found)) for u, t in seen.items()])
    with (OUT / 'url_inventory.csv').open('w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=['source', 'scheme', 'article_url', 'article_title', 'document_url', 'title', 'publication_date', 'note'])
        w.writeheader()
        for d in docs:
            if d['document_url']:
                w.writerow({**d, 'source': 'vinhlong', 'scheme': 'xman', 'title': d['article_title']})
    print('articles seen', len(seen), 'salinity', len(found), 'documents', sum(1 for d in docs if d['document_url']))
    for d in docs[:60]:
        print(d['publication_date'], '|', d['article_title'][:80], '|', d['document_url'].rsplit('/', 1)[-1][:70])


if __name__ == '__main__':
    main(*sys.argv[1:])
