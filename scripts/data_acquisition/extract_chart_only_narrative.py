"""WP-F: the 74 SIWRP bulletins classified MEASURED_CHART_ONLY have no table of the salinity/Cl- curve,
but their narrative text (extractable PDF text, not a pixel reading of the chart) states the min-max
range of the campaign and sometimes names which station reached the extreme. This is read directly, not
digitized from pixels, so it is layer REPORTED_OBSERVATION (range or named extreme), not DIGITIZED_ESTIMATE.

No chart-with-matching-table pair was found in the 222-document corpus (checked against several
MEASURED_TABLE_EXTRACTED bulletins: their embedded images are forecast charts, not a chart of the
measured table), so a pixel-digitization pilot with an error estimate could not be run; this script
takes the extractable-text alternative instead and says so.
"""
import csv
import re
from pathlib import Path

import pdfplumber

ROOT = Path(__file__).resolve().parents[2]
ST = ROOT / 'data/staging/siwrp_20261203'
RAW = ST / 'raw'
OUT = ROOT / 'outputs/data_acquisition_20261203/round5'

RANGE_RE = re.compile(r'[Đđ]ộ\s*mặn\s*(?:vùng|tại các vị trí quan trắc|khu vực)?[^.]{0,40}?(?:biến thiên|dao động|khoảng|từ)\s*([\d,.]+)\s*(?:-|–|đến)\s*([\d,.]+)\s*(mg/L|g/L|‰)', re.I)
STATION_RE = re.compile(r'\b(MT\s?\d{1,2})\b')


def sentences(text):
    """Split on '.' (Vietnamese decimals use a comma, so '.' is a true sentence end here) and drop any
    sentence that also talks about Cl- or EC right before the number, so a salinity-range regex never
    picks up the chloride range that is printed in the neighbouring sentence under the same subheading."""
    for s in re.split(r'\.(?:\s|$)', text):
        if re.search(r'\bCl-|\(EC', s):
            continue
        yield s


def num(s):
    """Vietnamese decimal comma to float; returns None (never guesses) if the token has more than
    one decimal separator, e.g. two numbers glued together by a missed space in the source text."""
    s = s.replace(',', '.')
    if s.count('.') > 1:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def main():
    rows = {r['file']: r for r in csv.DictReader((ST / 'classification_222.csv').open(encoding='utf-8-sig'))}
    chart_only = [f for f, r in rows.items() if r['class'] == 'MEASURED_CHART_ONLY']
    out = []
    no_text, no_range = 0, 0
    for fname in chart_only:
        path = RAW / fname
        if not path.exists():
            continue
        try:
            with pdfplumber.open(path) as pdf:
                text = '\n'.join((p.extract_text() or '') for p in pdf.pages)
        except Exception as e:  # noqa: BLE001 - keep the campaign log complete even if one file fails
            out.append({'file': fname, 'measure_date': rows[fname]['measure_date'], 'status': f'open_error:{e}'})
            continue
        if not text.strip():
            no_text += 1
            out.append({'file': fname, 'measure_date': rows[fname]['measure_date'], 'status': 'no_extractable_text'})
            continue
        text_norm = re.sub(r'\s+', ' ', text)
        m = next((hit for s in sentences(text_norm) if (hit := RANGE_RE.search(s))), None)
        if not m:
            no_range += 1
            out.append({'file': fname, 'measure_date': rows[fname]['measure_date'], 'status': 'no_salinity_range_sentence_found'})
            continue
        lo, hi, unit = num(m.group(1)), num(m.group(2)), m.group(3)
        if lo is None or hi is None:
            out.append({'file': fname, 'measure_date': rows[fname]['measure_date'], 'status': 'range_parse_ambiguous:' + m.group(0)[:60]})
            continue
        # stations named as extreme, in the matched sentence plus the next ~300 chars of the full text
        pos = text_norm.find(m.group(0))
        window = text_norm[max(0, pos - 20):pos + len(m.group(0)) + 300]
        stations = sorted(set(STATION_RE.findall(window)))
        out.append({'file': fname, 'measure_date': rows[fname]['measure_date'], 'status': 'range_extracted', 'min': lo, 'max': hi, 'unit_as_printed': unit,
                     'stations_named_nearby': ';'.join(stations)})
    OUT.mkdir(parents=True, exist_ok=True)
    with (OUT / 'chart_only_narrative_ranges.csv').open('w', encoding='utf-8-sig', newline='') as f:
        cols = ['file', 'measure_date', 'status', 'min', 'max', 'unit_as_printed', 'stations_named_nearby']
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        w.writerows({c: r.get(c, '') for c in cols} for r in out)
    extracted = [r for r in out if r['status'] == 'range_extracted']
    print('chart-only files:', len(chart_only), '| ranges extracted:', len(extracted), '| no text:', no_text, '| no range sentence:', no_range)
    for r in extracted[:8]:
        print(' ', r['file'], r['measure_date'], r['min'], '-', r['max'], r['unit_as_printed'], r['stations_named_nearby'])


if __name__ == '__main__':
    main()
