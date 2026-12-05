"""Download documents listed in a url_inventory.csv with rate limit, bounded retry, size cap, SHA-256 and a per-row status log.
No identity switching and no proxy: HTTP 403 is final; 5xx and timeouts are retried twice and then recorded as blocker.
Usage: python -X utf8 download_inventory.py <inventory.csv> <scheme or ALL> [max_files]"""
import csv
import hashlib
import sys
import time
from pathlib import Path
from urllib.parse import unquote

import requests

H = {'User-Agent': 'research-fetch/1.0'}
MAX_BYTES = 40 * 1024 * 1024


def fetch(url):
    last = ''
    for attempt in range(3):
        try:
            r = requests.get(url, headers=H, timeout=60, stream=True)
            if r.status_code == 200:
                data = b''
                for chunk in r.iter_content(65536):
                    data += chunk
                    if len(data) > MAX_BYTES:
                        return 200, None, 'over_size_cap'
                return 200, data, ''
            if r.status_code in (401, 403, 404, 410):
                return r.status_code, None, 'http_%d' % r.status_code
            last = 'http_%d' % r.status_code
        except requests.RequestException as e:
            last = type(e).__name__
        time.sleep(3 * (attempt + 1))
    return 0, None, last


def main(inventory, scheme, limit=10000):
    inventory = Path(inventory)
    raw = inventory.parent / 'raw'
    raw.mkdir(exist_ok=True)
    rows = list(csv.DictReader(inventory.open(encoding='utf-8-sig')))
    rows = [r for r in rows if scheme == 'ALL' or r['scheme'] == scheme][:int(limit)]
    log_path = inventory.parent / ('download_log_%s.csv' % scheme)
    done = {}
    if log_path.exists():
        done = {r['document_url']: r for r in csv.DictReader(log_path.open(encoding='utf-8-sig')) if r['status'] == 'ok'}
    out, failures_in_row = [], 0
    for i, r in enumerate(rows):
        url = r['document_url']
        if url in done:
            out.append(done[url])
            continue
        name = unquote(url.rsplit('/', 1)[-1].split('?')[0]).replace('/', '_')[:120]
        code, data, err = fetch(url)
        rec = {'document_url': url, 'title': r.get('title', ''), 'file': '', 'http': code, 'bytes': '', 'sha256': '', 'status': err or 'ok'}
        if data is not None:
            if not data.startswith(b'%PDF') and name.lower().endswith('.pdf'):
                rec['status'] = 'not_a_pdf'
            else:
                sha = hashlib.sha256(data).hexdigest()
                path = raw / name
                if path.exists() and hashlib.sha256(path.read_bytes()).hexdigest() != sha:
                    path = raw / (sha[:8] + '_' + name)
                path.write_bytes(data)
                rec.update(file=path.name, bytes=len(data), sha256=sha)
        failures_in_row = 0 if rec['status'] == 'ok' else failures_in_row + 1
        out.append(rec)
        with log_path.open('w', encoding='utf-8-sig', newline='') as f:
            w = csv.DictWriter(f, fieldnames=['document_url', 'title', 'file', 'http', 'bytes', 'sha256', 'status'])
            w.writeheader()
            w.writerows(out)
        if (i + 1) % 25 == 0:
            print(i + 1, '/', len(rows), flush=True)
        if failures_in_row >= 12:
            print('stopping: 12 failures in a row', flush=True)
            break
        time.sleep(1)
    ok = sum(1 for r in out if r['status'] == 'ok')
    print('ok', ok, 'of', len(out), 'distinct sha', len({r['sha256'] for r in out if r['sha256']}))


if __name__ == '__main__':
    main(*sys.argv[1:])
