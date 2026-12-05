"""Observed period maxima from archived Ben Tre bulletins: 2024 (table) and 2017 (prose). Only section I (observed) is read; section II is forecast.

Documents came from public Internet Archive captures of bentre.gov.vn (the live host timed out); both original and archive URL are recorded.
The 2017 files carry an imperfect text layer: a value that is not a clean number is kept as UNREADABLE, never guessed.
Usage: python -X utf8 scripts/data_acquisition/extract_bentre.py"""
import csv
import hashlib
import re
from pathlib import Path

D = Path(__file__).resolve().parents[2] / 'data/staging/bentre_archive_20261203'
DOCS = [
    ('btre.txt', 'raw/BTRE_XMAN_20240411_1600.pdf', 'table', '2024-04-04', '2024-04-11', 'https://bentre.gov.vn/Documents/BTRE_XMAN_20240411_1600.pdf', 'https://web.archive.org/web/20250503194114/https://bentre.gov.vn/Documents/BTRE_XMAN_20240411_1600.pdf'),
    ('unz/KTTV_Doman_25417.txt', 'unz/KTTV_Doman_25417.pdf', 'prose', '2017-04-18', '2017-04-25', 'http://www.bentre.gov.vn/Documents/KTTV_Doman_25417.zip', 'https://web.archive.org/web/20170626034635/http://www.bentre.gov.vn/Documents/KTTV_Doman_25417.zip'),
    ('unz/KTTV_Doman_17517.txt', 'unz/KTTV_Doman_17517.pdf', 'prose', '2017-05-09', '2017-05-16', 'http://www.bentre.gov.vn/Documents/Taive_KTTV_Doman_17517.zip', 'https://web.archive.org/web/20170627110731/http://www.bentre.gov.vn/Documents/Taive_KTTV_Doman_17517.zip'),
]
RIVER = re.compile(r'(?:➢|>)?\s*Trên sông\s+([^:\n,]+?)\s*:\s*$')
RIVERS = {'cửa đai': 'Cửa Đại', 'cửa đại': 'Cửa Đại', 'hàm luông': 'Hàm Luông', 'cổ chiên': 'Cổ Chiên', 'c ổ chiên': 'Cổ Chiên', 'ba lai': 'Ba Lai'}


def observed_section(text):
    cut = re.search(r'^\s*(II|ĨI|1I)\s*/', text, re.M)
    return text[:cut.start()] if cut else text


def river_of(line):
    m = RIVER.search(line)
    if not m:
        return None
    key = re.sub(r'\s+', ' ', m.group(1)).strip().lower()
    return RIVERS.get(key, m.group(1).strip())


def table_rows(text):
    river = ''
    for line in observed_section(text).splitlines():
        r = river_of(line)
        if r:
            river = r
        m = re.match(r'^\s*(.+?)\s{1,}(\d{1,2})\s?km\s+(\d{1,2}\.\d)\s+([\d;\-]+)(?:\s+(\S.*))?$', line)
        if m:
            yield river, m.group(1).strip(), m.group(2), m.group(3), m.group(4)
            continue
        m = re.match(r'^\s*(Cầu Ba Lai 1 \([^)]*\))\s+(\d{1,2}\.\d)\s+([\d;\-]+)', line)
        if m:
            yield river, m.group(1), '', m.group(2), m.group(3)


def prose_rows(text):
    flat_river = ''
    body = observed_section(text)
    chunks = re.split(r'(?m)^\s*(?=[>➢]\s*Trên sông|\+\s*Tại)', body)
    for chunk in chunks:
        head = river_of(chunk.strip().splitlines()[0]) if chunk.strip() else None
        if head:
            flat_river = head
            continue
        one = re.sub(r'\s+', ' ', chunk).strip()
        m = re.match(r'\+\s*Tại\s+(.+?\))\s*:\s*(.+)', one)
        if not m:
            continue
        tail = m.group(2)
        v = re.match(r'(\d{1,2}[.,]\d)\s*%\s*[0o]\s*ngày\s*([\d;\-]+)', tail)
        if v:
            yield flat_river, m.group(1), '', v.group(1).replace(',', '.'), v.group(2)
        else:
            yield flat_river, m.group(1), '', '', 'KHONG_DO' if re.match(r'không đo', tail, re.I) else 'UNREADABLE'


def main():
    out = []
    for txt, pdf, kind, start, end, original, archive in DOCS:
        text = (D / txt).read_text(encoding='utf-8', errors='replace')
        sha = hashlib.sha256((D / pdf).read_bytes()).hexdigest()
        rows = list((table_rows if kind == 'table' else prose_rows)(text))
        for river, station, dist, value, days in rows:
            name = re.sub(r'^(Tại)\s+', '', station.split('(')[0]).strip()
            where = station[station.find('(') + 1:].rstrip(')') if '(' in station else ''
            out.append({'period_start': start, 'period_end': end, 'type': 'PERIOD_MAX', 'measured_or_forecast': 'MEASURED', 'river': river, 'station_name': name, 'location_text': where,
                        'distance_km_doc': dist, 'salinity_max_permil': value, 'days_text': days, 'source_url': original, 'archive_url': archive, 'sha256': sha, 'file': Path(pdf).name})
        print(txt, 'rows', len(rows), 'with value', sum(1 for r in rows if r[3]))
    with (D / 'bentre_period_max.csv').open('w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=list(out[0]))
        w.writeheader()
        w.writerows(out)
    for r in out[:3] + out[-3:]:
        print(r['period_end'], r['river'], '|', r['station_name'], '|', r['salinity_max_permil'], r['days_text'])


if __name__ == '__main__':
    main()
