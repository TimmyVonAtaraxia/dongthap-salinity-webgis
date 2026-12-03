"""Extract JICA WUP-2004 Table 4.6 (hourly salinity, 2001 report / stations dated 2000) and Table 4.9
(historic salinity 1935-1942) from the public PDF already downloaded to data/staging.

Output is a separate HISTORICAL_OBSERVATION dataset (docs/research), never merged into ec_unified or
any served forecast input. Hyphens '-' are kept as missing, never turned into 0. Each station/table
keeps the Year field exactly as printed in that block, not the report title year.
"""
import re
from pathlib import Path

import pdfplumber

ROOT = Path(__file__).resolve().parents[2]
PDF = ROOT / 'data/staging/research_20261203r5/jica_11755576/11755576_04.pdf'
OUT = ROOT / 'outputs/data_acquisition_20261203/round5'

HOURS = [f'{h:02d}' for h in range(1, 25)]
T46_COLS = ['Month', 'Day'] + HOURS + ['Max', 'Min']


def num_or_none(tok):
    if tok is None:
        return None
    tok = tok.strip()
    if tok in ('', '-', '—', '–'):
        return None
    tok = tok.replace(',', '.')
    try:
        return float(tok)
    except ValueError:
        return None


def words_by_row(page, y_tol=2.2):
    words = page.extract_words(keep_blank_chars=False, x_tolerance=1.5)
    rows = []
    for w in sorted(words, key=lambda w: w['top']):
        if rows and abs(w['top'] - rows[-1][0]['top']) <= y_tol:
            rows[-1].append(w)
        else:
            rows.append([w])
    for r in rows:
        r.sort(key=lambda w: w['x0'])
    return rows


def header_bounds(rows):
    """Find the 'Month Day 01 02 ... 24 Max Min' header row and return x0 of each of its 28 tokens."""
    for r in rows:
        toks = [w['text'] for w in r]
        if toks[:2] == ['Month', 'Day'] and '24' in toks and 'Max' in toks:
            xs = [w['x0'] for w in r]
            # 28 columns expected; pad Max/Min boundary with page width if short
            return xs + [9999] * (len(T46_COLS) + 1 - len(xs))
    return None


def assign_columns(row_words, bounds):
    """Each data row may have fewer tokens than 28 slots (merged hyphens or missing cols); assign
    each token to the nearest column by x0, but never let two tokens collide on the same column -
    first-come wins by reading order, later tokens shift right into free columns."""
    cells = [None] * len(T46_COLS)
    for w in row_words:
        idx = min(range(len(T46_COLS)), key=lambda i: abs(w['x0'] - bounds[i]))
        while cells[idx] is not None and idx < len(cells) - 1:
            idx += 1
        cells[idx] = w['text']
    return cells


def extract_table46():
    records = []
    issues = []
    with pdfplumber.open(PDF) as pdf:
        station = year = None
        bounds = None
        for pno in range(8, 13):  # pages 8-12 hold Table 4.6 (1/9..9/9)
            page = pdf.pages[pno - 1]
            rows = words_by_row(page)
            b = header_bounds(rows)
            if b:
                bounds = b
            month = None
            for r in rows:
                line = ' '.join(w['text'] for w in r)
                m = re.match(r'^Station:\s*(.+)$', line)
                if m:
                    station = m.group(1).strip()
                    continue
                m = re.match(r'^Year:\s*(\d{4})$', line)
                if m:
                    year = int(m.group(1))
                    continue
                if not bounds or r[0]['text'] in ('Month', 'Date') or line.startswith('Source:') or 'Table 4.6' in line or 'WUP-JICA' in line or 'Vol. II' in line:
                    continue
                first = r[0]['text']
                if re.match(r'^[A-Za-z.]+$', first) and first not in ('February', 'March', 'April', 'May', 'June', 'July'):
                    continue
                # a data row starts with a month name (optional) then a day number
                toks = [w['text'] for w in r]
                month_name = None
                if re.match(r'^[A-Za-z.]+$', toks[0]):
                    month_name, toks, r = toks[0], toks[1:], r[1:]
                    month = month_name
                if not toks or not re.match(r'^\d{1,2}$', toks[0]):
                    issues.append(f'{station}|{year}|p{pno}|unparsed:{line}')
                    continue
                cells = assign_columns(r, bounds)
                day = cells[1]
                if day is None or not re.match(r'^\d{1,2}$', day or ''):
                    issues.append(f'{station}|{year}|p{pno}|bad_day:{line}')
                    continue
                for h, col in zip(HOURS, cells[2:26]):
                    v = num_or_none(col)
                    if v is not None:
                        records.append((station, year, month, int(day), h, v, 'hour', pno))
                for label, col in (('max', cells[26]), ('min', cells[27])):
                    v = num_or_none(col)
                    if v is not None:
                        records.append((station, year, month, int(day), label, v, 'daily_extreme', pno))
    return records, issues


def extract_table49():
    """Table 4.9: Month Day | km X HW LW | km X HW LW | ... one branch per set of pages, many years.
    pdfplumber word x-grouping is unreliable for this table's irregular spacing (verified by eye in a
    prior read of the .txt dump); here we only recover (branch, year, month, day_or_average, column
    label, HW/LW, value) at a coarse level by reusing the already-vetted text dump rather than
    re-deriving coordinates, since Table 4.9 locations vary per branch block."""
    import subprocess
    txt = ROOT / 'data/staging/research_20261203r5/jica_11755576/jica04.txt'
    if not txt.exists():
        subprocess.run(['pdftotext', '-enc', 'UTF-8', '-layout', str(PDF), str(txt)], check=False)
    lines = txt.read_text(encoding='utf-8', errors='replace').splitlines()
    records = []
    branch = year = locs = None
    loc_re = re.compile(r'km\s*(-?\d+(?:\.\d+)?)')
    for ln in lines:
        m = re.match(r'Mekong River Branch:\s*([A-Za-z .]+?)\s*\(\d/\d\)', ln)
        if m:
            branch = m.group(1).strip()
            continue
        m = re.match(r'Year:\s*(\d{4})', ln)
        if m:
            year = int(m.group(1))
            continue
        if 'Location' in ln and 'Date' in ln:
            continue
        if ln.strip().startswith('km '):
            locs = loc_re.findall(ln)
            continue
        m = re.match(r'^\s*(Average|[A-Za-z.]*\s*\d{1,2})\s+(.+)$', ln)
        if m and branch and year and locs:
            label = m.group(1).strip()
            nums = re.findall(r'-|\d+\.\d+|\d+', m.group(2))
            vals = [None if t == '-' else float(t) for t in nums]
            pairs = list(zip(vals[0::2], vals[1::2]))
            for loc, (hw, lw) in zip(locs, pairs):
                if hw is not None:
                    records.append((branch, year, label, loc, 'HW', hw))
                if lw is not None:
                    records.append((branch, year, label, loc, 'LW', lw))
    return records


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    rows, issues = extract_table46()
    with open(OUT / 'jica_table46_hourly.csv', 'w', encoding='utf-8') as f:
        f.write('station,year,month,day,column,value_g_l,kind,pdf_page\n')
        for r in rows:
            f.write(','.join(str(x) for x in r) + '\n')
    with open(OUT / 'jica_table46_issues.txt', 'w', encoding='utf-8') as f:
        f.write('\n'.join(issues))
    print('Table 4.6 rows:', len(rows), '| unparsed lines:', len(issues))
    stations = sorted({(r[0], r[1]) for r in rows})
    print('stations/years:', stations)

    rows9 = extract_table49()
    with open(OUT / 'jica_table49_historic.csv', 'w', encoding='utf-8') as f:
        f.write('branch,year,day_or_average,km_from_mouth,tide,value_g_l\n')
        for r in rows9:
            f.write(','.join(str(x) for x in r) + '\n')
    print('Table 4.9 rows:', len(rows9))
    branches = sorted({(r[0], r[1]) for r in rows9})
    print('branch/year combos:', len(branches))


if __name__ == '__main__':
    main()
