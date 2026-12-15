"""Field-side water level, gate salinity and gate operations from the Tiền Giang irrigation bulletin.

Sections III (west field) and IV (east field) of the daily bulletin list water level at a gate or bridge, and in IV the
salinity at the structure and 200 m inside it. These are field-side readings, not river salinity: they are kept apart
from the river EC series. The closing paragraphs report how each gate was operated that day.
"""
import re
import unicodedata
from datetime import date

ACTIONS = (('lấy nước', 'TAKING_WATER'), ('xả nước', 'DRAINING'), ('tự do', 'FREE_FLOW'), ('đóng', 'CLOSED'))
STATUS_WORDS = {'đang lấy': 'TAKING_WATER', 'đang xả': 'DRAINING', 'đang đóng': 'CLOSED', 'đóng': 'CLOSED', 'tự do': 'FREE_FLOW'}
_DAY = re.compile(r'(\d{1,2})/(\d{1,2})/(\d{4})')


def _text(cell):
    return re.sub(r'\s+', ' ', cell.get_text(' ', strip=True).replace('\xa0', ' ')).strip()


def _day(text):
    m = _DAY.search(text or '')
    if not m:
        return None
    try:
        return date(int(m.group(3)), int(m.group(2)), int(m.group(1))).isoformat()
    except ValueError:
        return None


def number(text):
    text = (text or '').strip().replace(',', '.')
    return float(text) if re.fullmatch(r'-?\d+(\.\d+)?', text) else None


def _range(text):
    parts = re.split(r'-:-', (text or '').replace(' ', ''))
    if len(parts) != 2:
        return None, None
    return number(parts[0]), number(parts[1])


def _change(text):
    text = (text or '').lower()
    if 'tương đương' in text:
        return 0.0
    m = re.search(r'(tăng|giảm)\s*(-?\d+(?:[.,]\d+)?)', text)
    if not m:
        return None
    value = number(m.group(2))
    return -value if m.group(1) == 'giảm' else value


def clean_name(text):
    return re.sub(r'\s+', ' ', re.sub(r'^[-–•\s]+', '', text or '')).strip()


def name_key(text):
    """Spelling-insensitive key: 'Số 3 (ST)' = 'Số 3 Sông Tra'; a leading 'Cống' is dropped, 'Cầu' is not."""
    text = unicodedata.normalize('NFC', clean_name(text)).lower()
    text = re.sub(r'\(\s*st\s*\)', 'sông tra', text)
    text = re.sub(r'^cống\s+', '', text)
    return re.sub(r'[^\w]+', ' ', text).strip()


def match_gates(point_name, gates):
    """Name match against the structure catalogue. Several catalogue records with the same name stay AMBIGUOUS."""
    key = name_key(point_name)
    ids = [g['gate_id'] for g in gates if name_key(g.get('name')) == key]
    if not ids:
        return 'NO_MATCH', []
    return ('MATCHED' if len(ids) == 1 else 'AMBIGUOUS'), ids


def _section(text):
    head = text.split('.')[0].strip()
    if head == 'III':
        return 'WEST'
    if head == 'IV':
        return 'EAST'
    return None


def _operations(text, day, area):
    rows = []
    planned = True
    for sentence in re.split(r'(?<=[.;])\s+', text):
        low = sentence.lower()
        if 'khác kế hoạch' in low:
            planned = False
        elif 'theo kế hoạch' in low:
            planned = True
        for m in re.finditer(r'(?:các\s+)?cống\s+(.+?)\s+vận hành\s+([^.,;(]+)', sentence, flags=re.I):
            action = next((code for word, code in ACTIONS if word in m.group(2).lower()), None)
            if not action:
                continue
            names = re.split(r',|\svà\s', re.sub(r'(?i)^.*?:\s*', '', m.group(1)))
            for name in names:
                name = clean_name(re.sub(r'(?i)^(các\s+)?cống\s+', '', name))
                if name and not name.lower().startswith('còn lại'):
                    rows.append(dict(operation_date=day, area=area, gate_name=name, action=action, planned=planned,
                                     sentence=sentence.strip()))
    return rows


def parse_bulletin(html):
    """Return (readings, operations) from one bulletin page. Values are as printed; nothing is filled in."""
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html, 'html.parser')
    readings, operations = [], []
    section = project = observed = operation_day = None
    two_salinity = False
    in_operations = False
    for table in soup.find_all('table'):
        for tr in table.find_all('tr'):
            cells = [_text(td) for td in tr.find_all(['td', 'th'])]
            if not any(cells):
                continue
            first = cells[0]
            joined = ' '.join(cells)
            if re.match(r'^(I|II|III|IV|V|VI)\.\s', first):
                section, project, two_salinity, in_operations = _section(first), None, False, False
                continue
            if first.startswith('* Vận hành công trình'):
                section, in_operations = None, True
                operation_day = _day(joined) or observed
                continue
            if in_operations:
                text = ' '.join(c for c in cells if c)
                area = re.match(r'^\*\s*([^:]+):', text)
                operations.extend(_operations(text, operation_day, clean_name(area.group(1)) if area else None))
                continue
            if '7h00' in joined and _day(joined):
                # the bulletin's 7h00 date; a section without its own date row keeps the one printed above it
                observed = _day(joined)
                two_salinity = two_salinity or '200' in joined
                continue
            if section is None:
                continue
            if re.sub(r'\s+', '', first).lower().startswith('điểmđo') or 'Mực nước' in first:
                two_salinity = two_salinity or '200' in joined
                continue
            values = cells[1:]
            if first.startswith('*') or first.startswith('Dự án'):
                project = clean_name(first.strip('*: ')).rstrip(':').strip()
                continue
            if len(values) < 3:
                continue
            rain = values[-1]
            if section == 'EAST':
                sal_gate = values[-3] if two_salinity else values[-2]
                sal_200 = values[-2] if two_salinity else ''
                head = values[:-3] if two_salinity else values[:-2]
            else:
                sal_gate = sal_200 = ''
                head = values[:-1]
            head = head + [''] * (3 - len(head))
            level, status = number(head[0]), STATUS_WORDS.get(head[0].lower())
            low, high = _range(head[1])
            readings.append(dict(
                observed_date=observed, section=section, project=project, point_name=clean_name(first),
                water_level_m=level, gate_status=status, level_text=head[0], range_min_m=low, range_max_m=high,
                change_m=_change(head[2]), change_text=head[2], salinity_gate_g_l=number(sal_gate),
                salinity_200m_g_l=number(sal_200), salinity_columns=(2 if two_salinity else 1) if section == 'EAST' else 0,
                rain_mm=number(rain)))
    return readings, operations
