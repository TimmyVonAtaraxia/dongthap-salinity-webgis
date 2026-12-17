"""Staff-triggered live bulletin sync (thuyloitiengiang.vn) and manual bulletin import/commit.

Stores append-only observations in `data/live/ec_live_2026_27.csv` with immutable run evidence folders
under `data/live/tiengiang/` and `data/live/tiengiang_manual/`. Never touches model training artifacts.
"""
from __future__ import annotations

import base64
import binascii
import csv
from datetime import date, datetime, timedelta, timezone
import hashlib
from html.parser import HTMLParser
import io
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo

from backend.services import gate_screening_context, station_page, trained_daily
from backend.paths import DATA_ROOT, REPO_ROOT as ROOT
from backend.repositories import web_files
from backend.services.workspace import WorkspaceError

VN_TZ = ZoneInfo('Asia/Ho_Chi_Minh')
LIVE_ROOT = ROOT / 'data/live'
LIVE_EC_FILE = LIVE_ROOT / 'ec_live_2026_27.csv'
ALIAS_CSV = ROOT / 'data/metadata/stations/station_aliases_20261210.csv'

EC_COLUMNS = (
    'station',
    'observation_date',
    'observation_time_local',
    'aggregation',
    'ec_mS_m',
    'source_id',
    'source_file',
    'source_row',
    'retrieved_at_utc',
    'first_seen_utc',
    'revised',
)

SEARCH_URL = (
    'http://thuyloitiengiang.vn/tim-kiem?p_p_id=IPORTALSEARCHWEB_INSTANCE_yvfi'
    '&p_p_lifecycle=2&p_p_state=normal&p_p_mode=view&p_p_resource_id=searchArticle&p_p_cacheability=cacheLevelPage'
)
ARTICLE_URL = 'http://thuyloitiengiang.vn/web/thuyloitiengiang/chi-tiet-tin-tuc?id={}'

MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_TEXT_CHARS = 200_000
MAX_COMMIT_ROWS = 500
VALID_AGGREGATIONS = frozenset(('spot_07h', 'tidal_peak_am', 'tidal_peak_pm', 'max_to_morning'))
AGG_ALIASES = {
    'spot_07h': 'spot_07h',
    'fixed_time_07h': 'spot_07h',
    '07h': 'spot_07h',
    '7h': 'spot_07h',
    '7h00': 'spot_07h',
    'h07': 'spot_07h',
    'tidal_peak_am': 'tidal_peak_am',
    'tidal_peak_sang': 'tidal_peak_am',
    'sang': 'tidal_peak_am',
    'am': 'tidal_peak_am',
    'dinh_sang': 'tidal_peak_am',
    'tidal_peak_pm': 'tidal_peak_pm',
    'tidal_peak_chieu': 'tidal_peak_pm',
    'chieu': 'tidal_peak_pm',
    'pm': 'tidal_peak_pm',
    'dinh_chieu': 'tidal_peak_pm',
    'max_to_morning': 'max_to_morning',
    'reported_max_to_morning': 'max_to_morning',
    'morning': 'max_to_morning',
}

KNOWN_STATION_MAP = {
    'VAM_KENH': 'VAM_KENH',
    'LONG_HAI': 'LONG_HAI',
    'RACH_VACH': 'RACH_VACH',
    'VAM_GIONG': 'VAM_GIONG',
    'RACH_MUONG': 'RACH_MUONG',
    'MY_DIEN': 'MY_DIEN',
    'RACH_BANG': 'RACH_BANG',
    'CONG_SO_3_ST': 'CONG_SO_3_ST',
    'SO_3_ST': 'CONG_SO_3_ST',
    'CONG_SO_3': 'CONG_SO_3_ST',
    'CONG_SO_1_ST': 'CONG_SO_1_ST',
    'HOA_DINH': 'HOADINH',
    'HOADINH': 'HOADINH',
    'XUAN_HOA': 'XUAN_HOA',
    'CONG_XUAN_HOA': 'XUAN_HOA',
    'TAN_MY_CHANH': 'TAN_MY_CHANH',
    'CAU_BINH_DUC': 'CAU_BINH_DUC',
    'BINH_DUC': 'CAU_BINH_DUC',
    'SONG_THUAN': 'SONG_THUAN',
    'AN_DINH': 'AN_DINH',
    'HOA_BINH': 'HOA_BINH',
    'DONG_TAM': 'DONG_TAM',
    'MY_THO': 'MY_THO',
    'MYTHO': 'MY_THO',
}

_DATE_TITLE_RE = re.compile(r'ngày\s*(\d{1,2})/(\d{1,2})/(20\d{2})', re.I)
_DATE_07H_RE = re.compile(r'7h00\s*(\d{1,2})/(\d{1,2})/(20\d{2})', re.I)
_HEADER_RE = re.compile(r'(Sáng|Chiều)\s+(\d{1,2})/(\d{1,2})', re.I)
_VALUE_RE = re.compile(r'^\s*(\d+(?:[,.]\d+)?)\s*(?:\(([^)]*)\))?')
_PEAK_TOKEN_RE = re.compile(r'(\d+(?:[,.]\d+)?)\s*\(\s*(\d{1,2}h\d{0,2})\s*\)', re.I)
_DECIMAL_RE = re.compile(r'\d+(?:[,.]\d+)?')

_SYNC_LOCK = threading.Lock()


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _stamp(now: datetime) -> str:
    return now.astimezone(timezone.utc).isoformat(timespec='microseconds').replace('+00:00', 'Z')


def _live_store_path() -> Path:
    return Path(os.environ.get('WEBGIS_EC_LIVE_FILE') or LIVE_EC_FILE)


def _live_root_for_runs() -> Path:
    store = _live_store_path()
    return LIVE_ROOT if store == LIVE_EC_FILE else store.parent


def _ascii_slug(text: str) -> str:
    basic = unicodedata.normalize('NFKD', (text or '').replace('Đ', 'D').replace('đ', 'd'))
    basic = ''.join(ch for ch in basic if not unicodedata.combining(ch))
    return re.sub(r'[^A-Z0-9]+', '_', basic.upper()).strip('_')


def _load_alias_map() -> dict[str, str]:
    aliases = dict(KNOWN_STATION_MAP)
    if ALIAS_CSV.is_file():
        with ALIAS_CSV.open(encoding='utf-8-sig', newline='') as f:
            for row in csv.DictReader(f):
                src = (row.get('alias_code') or '').strip().upper()
                target = (row.get('canonical_station') or '').strip().upper()
                scope = (row.get('scope') or '').strip()
                if src and target and scope in ('REMAP_NEW_ROWS', 'CATALOG_DUPLICATE'):
                    aliases[src] = target
    return aliases


def _canonical_station_id(name: str) -> str:
    slug = _ascii_slug(name)
    if not slug:
        return ''
    aliases = _load_alias_map()
    if slug in aliases:
        return aliases[slug]
    no_prefix = slug.removeprefix('TG_')
    if no_prefix in aliases:
        return aliases[no_prefix]
    for phrase, target in KNOWN_STATION_MAP.items():
        if len(phrase) >= 6 and phrase in no_prefix:
            return target
    return no_prefix


def _parse_number_cell(cell: str) -> tuple[float | None, str]:
    m = _VALUE_RE.match(cell or '')
    if not m:
        return None, ''
    try:
        val = float(m.group(1).replace(',', '.'))
    except ValueError:
        return None, ''
    return (val, (m.group(2) or '').strip()) if math.isfinite(val) else (None, '')


def _peak_date(report: date, day: int, month: int) -> str | None:
    year = report.year - 1 if report.month == 1 and month == 12 else report.year
    try:
        return date(year, month, day).isoformat()
    except ValueError:
        return None


def _infer_report_date(text: str, explicit: str | None = None) -> date | None:
    if explicit:
        try:
            return date.fromisoformat(explicit)
        except ValueError as exc:
            raise WorkspaceError(422, 'Ngày bản tin phải theo dạng YYYY-MM-DD.') from exc
    for rx in (_DATE_07H_RE, _DATE_TITLE_RE):
        m = rx.search(text)
        if m:
            d, mo, y = map(int, m.groups())
            try:
                return date(y, mo, d)
            except ValueError:
                continue
    return None


class _HtmlTableParser(HTMLParser):
    """Extract tables as lists of rows of plain text cells using stdlib only."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tables: list[list[list[str]]] = []
        self._table: list[list[str]] | None = None
        self._row: list[str] | None = None
        self._cell: list[str] | None = None
        self._skip_depth = 0
        self._text_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs) -> None:
        del attrs
        t = tag.lower()
        if t in ('script', 'style'):
            self._skip_depth += 1
            return
        if self._skip_depth:
            return
        if t == 'table' and self._table is None:
            self._table = []
        elif t == 'tr' and self._table is not None:
            self._row = []
        elif t in ('td', 'th') and self._row is not None:
            self._cell = []

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in ('script', 'style') and self._skip_depth:
            self._skip_depth -= 1
            return
        if self._skip_depth:
            return
        if t in ('td', 'th') and self._cell is not None and self._row is not None:
            text = re.sub(r'\s+', ' ', ''.join(self._cell)).strip()
            self._row.append(text)
            self._cell = None
        elif t == 'tr' and self._row is not None and self._table is not None:
            if any(self._row):
                self._table.append(self._row)
            self._row = None
        elif t == 'table' and self._table is not None:
            self.tables.append(self._table)
            self._table = None

    def handle_data(self, data: str) -> None:
        if self._skip_depth:
            return
        self._text_parts.append(data)
        if self._cell is not None:
            self._cell.append(data)

    @property
    def plain_text(self) -> str:
        return re.sub(r'\s+', ' ', ''.join(self._text_parts)).strip()


def extract_tiengiang_html(raw_bytes: bytes, explicit_date: str | None = None) -> tuple[list[dict], list[str], str | None]:
    """Parse Section II (ĐỘ MẶN TRÊN SÔNG) from a thuyloitiengiang.vn HTML bulletin."""
    html_str = raw_bytes.decode('utf-8', errors='replace')
    parser = _HtmlTableParser()
    parser.feed(html_str)
    parser.close()

    report_dt = _infer_report_date(parser.plain_text, explicit_date)
    if report_dt is None:
        return [], ['Không nhận diện được ngày báo cáo trong trang HTML (ví dụ: ngày 13/12/2026).'], None
    report_iso = report_dt.isoformat()

    extracted: list[dict] = []
    warnings: list[str] = []
    for table in parser.tables:
        section = False
        headers: list[tuple[str, str | None]] = []
        for cells in table:
            joined = ' '.join(cells).upper()
            if 'ĐỘ MẶN TRÊN SÔNG' in joined:
                section = True
                continue
            if section and ('III.' in joined or 'MỰC NƯỚC ĐỒNG' in joined):
                break
            if not section:
                continue
            found = _HEADER_RE.findall(' '.join(cells))
            if len(found) >= 2:
                headers = []
                for phase, day_s, mon_s in found:
                    phase_key = 'am' if phase.lower().startswith('s') else 'pm'
                    headers.append((phase_key, _peak_date(report_dt, int(day_s), int(mon_s))))
                continue
            if len(cells) < 5 or not cells[0] or 'điểm đo' in cells[0].lower():
                continue
            station_name = cells[0].strip(' -')
            station_id = _canonical_station_id(station_name)
            if not station_id:
                continue
            for col_idx in range(1, min(5, len(cells))):
                val, clock = _parse_number_cell(cells[col_idx])
                if val is None or col_idx - 1 >= len(headers):
                    continue
                phase_key, obs_day = headers[col_idx - 1]
                if not obs_day:
                    continue
                extracted.append({
                    'station': station_id,
                    'station_label': station_name,
                    'observation_date': obs_day,
                    'aggregation': f'tidal_peak_{phase_key}',
                    'value_g_l': round(val, 4),
                    'ec_mS_m': round(val / 0.0064, 4),
                    'clock_text': clock,
                })
            if len(cells) >= 8:
                val, clock = _parse_number_cell(cells[7])
                if val is not None:
                    extracted.append({
                        'station': station_id,
                        'station_label': station_name,
                        'observation_date': report_iso,
                        'aggregation': 'spot_07h',
                        'value_g_l': round(val, 4),
                        'ec_mS_m': round(val / 0.0064, 4),
                        'clock_text': clock or '07h00',
                    })
    if not extracted:
        warnings.append('Không tìm thấy dòng số đo nào trong mục II. ĐỘ MẶN TRÊN SÔNG của trang HTML.')
    return extracted, warnings, report_iso


def extract_tiengiang_text(text: str, explicit_date: str | None = None) -> tuple[list[dict], list[str], str | None]:
    """Parse pasted text from Section II (ĐỘ MẶN TRÊN SÔNG) of a Tiền Giang PDF/HTML bulletin."""
    normalized = unicodedata.normalize('NFC', (text or '').replace('\xa0', ' '))
    report_dt = _infer_report_date(normalized, explicit_date)
    if report_dt is None:
        return [], ['Không nhận diện được ngày báo cáo (hãy nhập vào ô Ngày bản tin hoặc dán kèm dòng "7h00 DD/MM/YYYY" / "ngày DD/MM/YYYY").'], None
    report_iso = report_dt.isoformat()

    upper = normalized.upper()
    start = upper.find('ĐỘ MẶN TRÊN SÔNG')
    if start < 0:
        start = 0
    end_candidates = [idx for marker in ('III.', 'MỰC NƯỚC ĐỒNG') if (idx := upper.find(marker, start + 1)) > 0]
    sec = normalized[start:min(end_candidates)] if end_candidates else normalized[start:]

    header_matches = _HEADER_RE.findall(sec)
    headers: list[tuple[str, str | None]] = []
    for phase, day_s, mon_s in header_matches[:4]:
        phase_key = 'am' if phase.lower().startswith('s') else 'pm'
        headers.append((phase_key, _peak_date(report_dt, int(day_s), int(mon_s))))
    if len(headers) < 2:
        return [], ['Chưa thấy các cột đỉnh triều (ví dụ: Chiều 11/12, Sáng 12/12, Chiều 12/12, Sáng 13/12). Hãy dán từ đầu mục II. ĐỘ MẶN TRÊN SÔNG.'], report_iso

    extracted: list[dict] = []
    warnings: list[str] = []
    lines = [re.sub(r'\s+', ' ', ln).strip() for ln in sec.splitlines() if ln.strip()]
    for ln in lines:
        peaks = list(_PEAK_TOKEN_RE.finditer(ln))
        if len(peaks) < 2:
            continue
        station_raw = ln[:peaks[0].start()].strip(' -:|')
        if not station_raw or 'điểm đo' in station_raw.lower():
            continue
        station_id = _canonical_station_id(station_raw)
        if not station_id:
            continue
        for idx, m in enumerate(peaks[:len(headers)]):
            val = float(m.group(1).replace(',', '.'))
            phase_key, obs_day = headers[idx]
            if not obs_day:
                continue
            extracted.append({
                'station': station_id,
                'station_label': station_raw,
                'observation_date': obs_day,
                'aggregation': f'tidal_peak_{phase_key}',
                'value_g_l': round(val, 4),
                'ec_mS_m': round(val / 0.0064, 4),
                'clock_text': m.group(2),
            })
        tail = ln[peaks[-1].end():].strip()
        tail_clean = re.sub(r'(?:giảm|tăng|tương đương|g/l)[^0-9]*', ' ', tail, flags=re.I)
        nums = _DECIMAL_RE.findall(tail_clean)
        if nums:
            val_07 = float(nums[-1].replace(',', '.'))
            extracted.append({
                'station': station_id,
                'station_label': station_raw,
                'observation_date': report_iso,
                'aggregation': 'spot_07h',
                'value_g_l': round(val_07, 4),
                'ec_mS_m': round(val_07 / 0.0064, 4),
                'clock_text': '07h00',
            })
    if not extracted:
        warnings.append('Không tách được dòng trạm nào từ đoạn văn bản đã dán.')
    return extracted, warnings, report_iso


def _normalize_aggregation(raw: str) -> str | None:
    key = _ascii_slug(raw).lower()
    return AGG_ALIASES.get(key)


def _pick_col(headers: list[str], candidates: tuple[str, ...]) -> int | None:
    norm_headers = [_ascii_slug(h).lower() for h in headers]
    for cand in candidates:
        if cand in norm_headers:
            return norm_headers.index(cand)
    return None


def extract_tabular(raw_bytes: bytes, filename: str) -> tuple[list[dict], list[str], str | None]:
    """Extract bulletin rows from a .csv or .xlsx file."""
    ext = Path(filename or '').suffix.lower()
    table_rows: list[list[str]] = []
    if ext == '.csv':
        text = raw_bytes.decode('utf-8-sig', errors='replace')
        table_rows = [[str(c).strip() for c in row] for row in csv.reader(io.StringIO(text)) if any(str(c).strip() for c in row)]
    elif ext in ('.xlsx', '.xlsm'):
        try:
            import openpyxl
            wb = openpyxl.load_workbook(io.BytesIO(raw_bytes), read_only=True, data_only=True)
            ws = wb.active
            for row in ws.iter_rows(values_only=True):
                vals = ['' if c is None else str(c).strip() for c in row]
                if any(vals):
                    table_rows.append(vals)
            wb.close()
        except Exception as exc:
            raise WorkspaceError(422, f'Không đọc được file Excel: {exc}') from exc
    else:
        raise WorkspaceError(422, f'Định dạng {ext or "tệp"} chưa hỗ trợ.')

    if len(table_rows) < 2:
        return [], ['Bảng dữ liệu phải có dòng tiêu đề và ít nhất 1 dòng số đo.'], None

    headers = table_rows[0]
    i_st = _pick_col(headers, ('station', 'station_id', 'tram', 'diem_do', 'ma_tram'))
    i_dt = _pick_col(headers, ('observation_date', 'date', 'ngay', 'ngay_do'))
    i_agg = _pick_col(headers, ('aggregation', 'aggregation_type', 'kieu_do', 'loai_do', 'stat', 'statistic'))
    i_gl = _pick_col(headers, ('value_g_l', 'salinity_g_l', 'salinity', 'do_man', 'value', 'gia_tri'))
    i_ec = _pick_col(headers, ('ec_mS_m'.lower(), 'ec', 'ec_ms_m'))

    if i_st is None or i_dt is None or (i_gl is None and i_ec is None):
        return [], [
            'Bảng CSV/Excel cần các cột: trạm (station/tram), ngày (date/ngay), kiểu đo (aggregation/loai_do, mặc định 07h), và độ mặn g/L (value_g_l/do_man) hoặc EC (ec_mS_m).'
        ], None

    extracted: list[dict] = []
    warnings: list[str] = []
    for idx, r in enumerate(table_rows[1:], 2):
        st_raw = r[i_st] if i_st < len(r) else ''
        dt_raw = r[i_dt] if i_dt < len(r) else ''
        agg_raw = r[i_agg] if i_agg is not None and i_agg < len(r) and r[i_agg] else 'spot_07h'
        st_id = _canonical_station_id(st_raw)
        agg = _normalize_aggregation(agg_raw)
        if not st_id:
            warnings.append(f'Dòng {idx}: thiếu tên/mã trạm.')
            continue
        if not agg:
            warnings.append(f'Dòng {idx}: kiểu đo "{agg_raw}" không hợp lệ (dùng spot_07h, tidal_peak_am, tidal_peak_pm, max_to_morning).')
            continue
        day_iso = dt_raw[:10]
        if '/' in dt_raw and not re.match(r'^\d{4}-\d{2}-\d{2}', dt_raw):
            m = re.match(r'^(\d{1,2})/(\d{1,2})/(\d{4})$', dt_raw.strip())
            if m:
                day_iso = f'{m.group(3)}-{int(m.group(2)):02d}-{int(m.group(1)):02d}'
        val_gl: float | None = None
        val_ec: float | None = None
        if i_ec is not None and i_ec < len(r) and r[i_ec]:
            try:
                val_ec = float(r[i_ec].replace(',', '.'))
                val_gl = val_ec * 0.0064
            except ValueError:
                pass
        if val_gl is None and i_gl is not None and i_gl < len(r) and r[i_gl]:
            try:
                val_gl = float(r[i_gl].replace(',', '.'))
                val_ec = val_gl / 0.0064
            except ValueError:
                pass
        if val_gl is None or not math.isfinite(val_gl):
            warnings.append(f'Dòng {idx}: thiếu hoặc sai định dạng giá trị độ mặn.')
            continue
        extracted.append({
            'station': st_id,
            'station_label': st_raw,
            'observation_date': day_iso,
            'aggregation': agg,
            'value_g_l': round(val_gl, 4),
            'ec_mS_m': round(val_ec, 4),
            'clock_text': '',
        })
    latest_dt = max((item['observation_date'] for item in extracted), default=None)
    return extracted, warnings, latest_dt


def extract_pdf(raw_bytes: bytes, explicit_date: str | None = None) -> tuple[list[dict], list[str], str | None]:
    """Extract Section II table from a text-layered PDF when optional `pypdf` is available."""
    try:
        import pypdf
    except ImportError as exc:
        raise WorkspaceError(
            422,
            'Môi trường Python hiện chưa cài gói pypdf để đọc trực tiếp file PDF. '
            'Bạn có thể mở file PDF, copy phần bảng "II. ĐỘ MẶN TRÊN SÔNG" rồi dán vào ô văn bản bên dưới '
            '(hoặc tải file HTML / CSV / Excel).',
        ) from exc
    reader = pypdf.PdfReader(io.BytesIO(raw_bytes))
    text = '\n'.join((page.extract_text() or '') for page in reader.pages)
    if not text.strip():
        raise WorkspaceError(
            422,
            'File PDF không có lớp chữ (PDF scan ảnh). Hãy nhập số đo qua CSV/Excel hoặc gõ/dán bảng vào ô văn bản.',
        )
    return extract_tiengiang_text(text, explicit_date)


def _validate_rows(rows: list[dict]) -> tuple[list[dict], list[str]]:
    today_iso = trained_daily.today().isoformat()
    valid: list[dict] = []
    warnings: list[str] = []
    for idx, row in enumerate(rows, 1):
        st_id = _canonical_station_id(str(row.get('station') or ''))
        if not st_id or not re.fullmatch(r'[A-Z0-9_]{2,64}', st_id):
            warnings.append(f'Dòng {idx}: mã trạm không hợp lệ ({row.get("station")}).')
            continue
        obs_date = str(row.get('observation_date') or '').strip()
        try:
            parsed_day = date.fromisoformat(obs_date)
        except ValueError:
            warnings.append(f'Dòng {idx} ({st_id}): ngày "{obs_date}" không đúng YYYY-MM-DD.')
            continue
        if parsed_day.isoformat() > today_iso:
            warnings.append(f'Dòng {idx} ({st_id}): bỏ qua ngày tương lai {obs_date} (> {today_iso}).')
            continue
        agg = _normalize_aggregation(str(row.get('aggregation') or ''))
        if not agg or agg not in VALID_AGGREGATIONS:
            warnings.append(f'Dòng {idx} ({st_id}): kiểu đo "{row.get("aggregation")}" không được hỗ trợ.')
            continue
        try:
            val_gl = float(row['value_g_l']) if row.get('value_g_l') is not None else float(row['ec_mS_m']) * 0.0064
        except (KeyError, TypeError, ValueError):
            warnings.append(f'Dòng {idx} ({st_id}): giá trị độ mặn không hợp lệ.')
            continue
        if not math.isfinite(val_gl) or val_gl < 0.0 or val_gl > 45.0:
            warnings.append(f'Dòng {idx} ({st_id}): độ mặn {val_gl} g/L ngoài khoảng hợp lệ [0, 45].')
            continue
        valid.append({
            'station': st_id,
            'station_label': str(row.get('station_label') or st_id),
            'observation_date': obs_date,
            'aggregation': agg,
            'value_g_l': round(val_gl, 4),
            'ec_mS_m': round(val_gl / 0.0064, 4),
            'clock_text': str(row.get('clock_text') or ''),
        })
    return valid, warnings


def _read_csv_rows(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    with path.open(encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))


def _write_csv_rows(path: Path, rows: list[dict], columns: tuple[str, ...]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('w', encoding='utf-8', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=list(columns), extrasaction='ignore', lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)


def _merge_live_rows(incoming: list[dict], store: Path) -> dict:
    """Append only genuinely new or revised observations into `ec_live_2026_27.csv`."""
    existing = _read_csv_rows(store)

    def identity(r: dict) -> tuple[str, ...]:
        return tuple(str(r.get(k, '')) for k in ('station', 'observation_date', 'aggregation', 'ec_mS_m', 'retrieved_at_utc', 'source_file', 'source_row'))

    known = {identity(r) for r in existing}
    first: dict[tuple[str, str, str], str] = {}
    latest: dict[tuple[str, str, str], float] = {}
    added: list[dict] = []

    for r in sorted(existing + incoming, key=lambda x: x['retrieved_at_utc']):
        when = str(r.get('retrieved_at_utc') or '')
        if not when.endswith('Z'):
            raise ValueError('retrieved_at_utc must end in Z')
        datetime.fromisoformat(when.replace('Z', '+00:00'))
        key = (r['station'], r['observation_date'], r['aggregation'])
        val = float(r['ec_mS_m'])
        if not math.isfinite(val) or val < 0:
            raise ValueError('Invalid EC value')
        first.setdefault(key, when)
        changed = key not in latest or abs(val - latest[key]) > 1e-6
        revised = key in latest
        latest[key] = val
        if identity(r) in known or not changed:
            continue
        r = dict(r)
        r['revised'] = str(revised)
        r['first_seen_utc'] = first[key]
        known.add(identity(r))
        added.append(r)

    if added or not store.exists():
        store.parent.mkdir(parents=True, exist_ok=True)
        write_header = not store.exists() or store.stat().st_size == 0
        with store.open('a', encoding='utf-8', newline='') as f:
            writer = csv.DictWriter(f, fieldnames=list(EC_COLUMNS), extrasaction='ignore', lineterminator='\n')
            if write_header:
                writer.writeheader()
            writer.writerows(added)

    return {'added': len(added), 'total': len(existing) + len(added), 'new_dates': sorted({r['observation_date'] for r in added})}


def publish_to_web() -> None:
    """In the running web server, load the new readings into PostgreSQL and refresh the server's copy."""
    if not os.getenv('WEBGIS_DATA_ROOT'):
        return
    env = {k: v for k, v in os.environ.items() if k not in ('WEBGIS_DATA_ROOT', 'WEBGIS_RESEARCH_MODE')}
    done = subprocess.run([sys.executable, '-X', 'utf8', str(ROOT / 'scripts/db/sync_web_data.py'), '--apply'],
                          env=env, capture_output=True, timeout=600)
    if done.returncode:
        raise WorkspaceError(503, 'Đã lưu số đo mới nhưng chưa nạp được vào PostgreSQL; bản đồ chưa đổi.')
    web_files.ensure_current(0)


def _invalidate_caches() -> None:
    publish_to_web()
    gate_screening_context.clear_cache()
    station_page._load_live_ec.cache_clear()
    trained_daily._load_live_targets.cache_clear()
    trained_daily._INFER_CACHE.clear()


def status() -> dict:
    store = _live_store_path()
    # the web reports what PostgreSQL holds; collectors keep writing `store` in the repository
    shown = DATA_ROOT / 'data/live/ec_live_2026_27.csv' if store == LIVE_EC_FILE else store
    rows = [r for r in _read_csv_rows(shown) if (r.get('source_id') or '').strip() in ('tiengiang', 'tiengiang_manual', '')]
    dates = sorted({r['observation_date'] for r in rows if r.get('observation_date')})
    stations = sorted({r['station'] for r in rows if r.get('station')})
    retrieved = [r['retrieved_at_utc'] for r in rows if r.get('retrieved_at_utc')]
    today_dt = trained_daily.today()
    latest_date = dates[-1] if dates else None
    age_days = (today_dt - date.fromisoformat(latest_date)).days if latest_date else None
    try:
        import pypdf  # noqa: F401
        pdf_support = True
    except ImportError:
        pdf_support = False
    from backend.services import scrape_scheduler
    return {
        'store_path': store.relative_to(ROOT).as_posix() if store.is_relative_to(ROOT) else str(store),
        'latest_observation_date': latest_date,
        'earliest_observation_date': dates[0] if dates else None,
        'row_count': len(rows),
        'station_count': len(stations),
        'stations': stations,
        'latest_retrieved_at_utc': max(retrieved) if retrieved else None,
        'today_vn': today_dt.isoformat(),
        'age_days': age_days,
        'overlay_active': True,
        'pdf_support': pdf_support,
        'scheduler': scrape_scheduler.scheduler_status(),
    }


def _http_fetch(url: str, *, data: dict | None = None, timeout: float = 12.0) -> bytes:
    encoded = urllib.parse.urlencode(data).encode('utf-8') if data is not None else None
    req = urllib.request.Request(
        url,
        data=encoded,
        headers={
            'User-Agent': 'webgis-dongthap/1.0',
            'Accept': 'application/json,text/html,*/*',
        },
        method='POST' if data is not None else 'GET',
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        if resp.status in (401, 403):
            raise WorkspaceError(502, f'Nguồn thuyloitiengiang.vn từ chối truy cập ({resp.status}).')
        raw = resp.read(MAX_FILE_BYTES + 1)
        if len(raw) > MAX_FILE_BYTES:
            raise WorkspaceError(502, 'Phản hồi từ thuyloitiengiang.vn vượt giới hạn 5 MB.')
        return raw


def sync_tiengiang(since_days: int = 30, max_articles: int = 15, actor: str = 'staff', _record_log: bool = True) -> dict:
    """Fetch unseen/recent daily salinity bulletins from thuyloitiengiang.vn and merge into the live store."""
    from backend.services import scrape_scheduler

    started_dt = _utcnow()
    try:
        result = _sync_tiengiang_inner(since_days=since_days, max_articles=max_articles, actor=actor)
    except Exception as exc:
        if _record_log:
            finished_dt = _utcnow()
            scrape_scheduler.append_run({
                'trigger': 'MANUAL',
                'actor': actor,
                'started_at_utc': started_dt.isoformat(timespec='seconds').replace('+00:00', 'Z'),
                'started_at_vn': started_dt.astimezone(VN_TZ).isoformat(timespec='seconds'),
                'finished_at_utc': finished_dt.isoformat(timespec='seconds').replace('+00:00', 'Z'),
                'finished_at_vn': finished_dt.astimezone(VN_TZ).isoformat(timespec='seconds'),
                'status': 'FAILED',
                'fetched_articles': 0,
                'added_rows': 0,
                'new_dates': [],
                'error': str(exc)[:300],
            })
        raise
    if _record_log:
        finished_dt = _utcnow()
        scrape_scheduler.append_run({
            'trigger': 'MANUAL',
            'actor': actor,
            'started_at_utc': started_dt.isoformat(timespec='seconds').replace('+00:00', 'Z'),
            'started_at_vn': started_dt.astimezone(VN_TZ).isoformat(timespec='seconds'),
            'finished_at_utc': finished_dt.isoformat(timespec='seconds').replace('+00:00', 'Z'),
            'finished_at_vn': finished_dt.astimezone(VN_TZ).isoformat(timespec='seconds'),
            'status': 'SUCCESS',
            'fetched_articles': int(result.get('fetched_articles') or 0),
            'added_rows': int(result.get('added_rows') or 0),
            'new_dates': list(result.get('new_dates') or []),
            'error': '; '.join(str(e.get('error') or e) for e in (result.get('errors') or []))[:300] or None,
        })
        result['status'] = status()
    return result


def _sync_tiengiang_inner(since_days: int = 30, max_articles: int = 15, actor: str = 'staff') -> dict:
    with _SYNC_LOCK:
        today_dt = trained_daily.today()
        since = today_dt - timedelta(days=since_days)
        run_root = _live_root_for_runs() / 'tiengiang'

        history: list[int] = []
        failed: set[str] = set()
        if run_root.is_dir():
            for mf in run_root.glob('*/manifest.json'):
                try:
                    prior = json.loads(mf.read_text(encoding='utf-8'))
                except (OSError, ValueError):
                    continue
                for aid in prior.get('article_ids') or []:
                    if str(aid).isdigit():
                        history.append(int(aid))
                for aid in prior.get('failed_article_ids') or []:
                    failed.add(str(aid))

        latest_id = max(history, default=0)
        recent_ids = set(sorted(history)[-3:])

        try:
            search_raw = _http_fetch(SEARCH_URL, data={'keyword': 'mặn', 'dirs': ''})
            search_payload = json.loads(search_raw.decode('utf-8'))
        except (urllib.error.URLError, OSError, ValueError, KeyError) as exc:
            raise WorkspaceError(502, f'Không kết nối được thuyloitiengiang.vn ({exc}). Bạn vẫn có thể dùng mục nhập thủ công bên dưới.') from exc

        targets: list[tuple[dict, date]] = []
        skipped_existing = 0
        for item in search_payload.get('data') or []:
            title = item.get('name') or ''
            if 'Báo cáo tình hình mặn' not in title:
                continue
            m = _DATE_TITLE_RE.search(title)
            if not m:
                continue
            d, mo, y = map(int, m.groups())
            try:
                issued = date(y, mo, d)
            except ValueError:
                continue
            if issued < since:
                continue
            aid = int(item['id'])
            if aid > latest_id or aid in recent_ids or str(aid) in failed:
                targets.append((item, issued))
            else:
                skipped_existing += 1

        targets = sorted(targets, key=lambda pair: int(pair[0]['id']))[-max_articles:]
        if not targets:
            return {
                'fetched_articles': 0,
                'skipped_existing': skipped_existing,
                'added_rows': 0,
                'new_dates': [],
                'errors': [],
                'status': status(),
            }

        now_stamp = _utcnow().strftime('%Y%m%dT%H%M%S%fZ')
        folder = run_root / now_stamp
        (folder / 'raw').mkdir(parents=True, exist_ok=True)
        manifest = {
            'source': 'tiengiang',
            'actor': actor,
            'requested_at_utc': _stamp(_utcnow()),
            'since': since.isoformat(),
            'files': [],
            'article_ids': [],
            'failed_article_ids': [],
            'errors': [],
        }

        incoming_rows: list[dict] = []
        for idx, (item, issued) in enumerate(targets):
            if idx > 0:
                time.sleep(0.35)
            aid = str(item['id'])
            url = ARTICLE_URL.format(aid)
            try:
                raw_html = _http_fetch(url)
            except Exception as exc:
                manifest['failed_article_ids'].append(aid)
                manifest['errors'].append({'article_id': aid, 'error': str(exc)})
                continue
            bin_path = folder / 'raw' / f'{len(manifest["files"]):04d}.bin'
            bin_path.write_bytes(raw_html)
            when = _stamp(_utcnow())
            manifest['files'].append({
                'file': bin_path.relative_to(folder).as_posix(),
                'url': url,
                'retrieved_at_utc': when,
                'sha256': hashlib.sha256(raw_html).hexdigest(),
                'bytes': len(raw_html),
            })
            parsed, _, _ = extract_tiengiang_html(raw_html, explicit_date=issued.isoformat())
            validated, _ = _validate_rows(parsed)
            rel_file = bin_path.relative_to(ROOT).as_posix() if bin_path.is_relative_to(ROOT) else str(bin_path)
            for row_num, r in enumerate(validated, 2):
                incoming_rows.append({
                    'station': r['station'],
                    'observation_date': r['observation_date'],
                    'observation_time_local': r['clock_text'],
                    'aggregation': r['aggregation'],
                    'ec_mS_m': round(r['ec_mS_m'], 6),
                    'source_id': 'tiengiang',
                    'source_file': rel_file,
                    'source_row': row_num,
                    'retrieved_at_utc': when,
                })
            manifest['article_ids'].append(aid)

        deduped: dict[tuple[str, str, str], dict] = {}
        for r in incoming_rows:
            deduped[(r['station'], r['observation_date'], r['aggregation'])] = r
        incoming_rows = list(deduped.values())

        _write_csv_rows(folder / 'normalized.csv', incoming_rows, EC_COLUMNS)
        manifest['normalized_rows'] = len(incoming_rows)
        manifest['completed_at_utc'] = _stamp(_utcnow())
        (folder / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')

        merge_res = _merge_live_rows(incoming_rows, _live_store_path()) if incoming_rows else {'added': 0, 'total': 0, 'new_dates': []}
        if merge_res['added'] > 0:
            _invalidate_caches()
        return {
            'fetched_articles': len(manifest['article_ids']),
            'skipped_existing': skipped_existing,
            'added_rows': merge_res['added'],
            'new_dates': merge_res['new_dates'],
            'errors': manifest['errors'],
            'status': status(),
        }


def preview_manual(
    filename: str | None = None,
    content_base64: str | None = None,
    pasted_text: str | None = None,
    report_date: str | None = None,
) -> dict:
    """Parse uploaded file (.html/.csv/.xlsx/.pdf) or pasted text into a preview list without writing."""
    parsed_date = report_date.strip() if report_date else None
    if content_base64:
        raw_b64 = content_base64.split(',', 1)[-1].strip()
        try:
            raw_bytes = base64.b64decode(raw_b64, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise WorkspaceError(422, 'Nội dung tệp mã hóa không hợp lệ.') from exc
        if len(raw_bytes) > MAX_FILE_BYTES:
            raise WorkspaceError(422, 'Tệp tải lên vượt quá giới hạn 5 MB.')
        ext = Path(filename or '').suffix.lower()
        if ext in ('.html', '.htm'):
            raw_rows, warnings, detected_date = extract_tiengiang_html(raw_bytes, explicit_date=parsed_date)
        elif ext in ('.csv', '.xlsx', '.xlsm'):
            raw_rows, warnings, detected_date = extract_tabular(raw_bytes, filename or '')
        elif ext == '.pdf':
            raw_rows, warnings, detected_date = extract_pdf(raw_bytes, explicit_date=parsed_date)
        else:
            raise WorkspaceError(422, 'Chỉ hỗ trợ tệp .html, .csv, .xlsx hoặc .pdf.')
    elif pasted_text and pasted_text.strip():
        if len(pasted_text) > MAX_TEXT_CHARS:
            raise WorkspaceError(422, 'Văn bản dán vào vượt quá giới hạn 200.000 ký tự.')
        raw_rows, warnings, detected_date = extract_tiengiang_text(pasted_text, explicit_date=parsed_date)
    else:
        raise WorkspaceError(422, 'Hãy chọn một tệp (.html/.csv/.xlsx/.pdf) hoặc dán bảng số đo để xem trước.')

    validated, val_warnings = _validate_rows(raw_rows)
    return {
        'report_date': detected_date or parsed_date,
        'rows': validated,
        'count': len(validated),
        'warnings': warnings + val_warnings,
    }


def commit_manual(rows: list[dict], source_note: str = '', actor: str = 'staff') -> dict:
    """Validate previewed rows, record an immutable manual run, and merge into `ec_live_2026_27.csv`."""
    if not rows:
        raise WorkspaceError(422, 'Chưa có dòng số đo hợp lệ nào để lưu.')
    if len(rows) > MAX_COMMIT_ROWS:
        raise WorkspaceError(422, f'Mỗi lần lưu tối đa {MAX_COMMIT_ROWS} dòng.')
    validated, warnings = _validate_rows(rows)
    if not validated:
        raise WorkspaceError(422, warnings[0] if warnings else 'Không có dòng số đo hợp lệ.')

    with _SYNC_LOCK:
        now_stamp = _utcnow().strftime('%Y%m%dT%H%M%S%fZ')
        run_dir = _live_root_for_runs() / 'tiengiang_manual' / now_stamp
        run_dir.mkdir(parents=True, exist_ok=True)
        when = _stamp(_utcnow())
        rel_norm = (run_dir / 'normalized.csv')
        rel_file = rel_norm.relative_to(ROOT).as_posix() if rel_norm.is_relative_to(ROOT) else str(rel_norm)
        incoming = [
            {
                'station': r['station'],
                'observation_date': r['observation_date'],
                'observation_time_local': r['clock_text'],
                'aggregation': r['aggregation'],
                'ec_mS_m': round(r['ec_mS_m'], 6),
                'source_id': 'tiengiang_manual',
                'source_file': rel_file,
                'source_row': idx,
                'retrieved_at_utc': when,
            }
            for idx, r in enumerate(validated, 2)
        ]
        _write_csv_rows(rel_norm, incoming, EC_COLUMNS)
        manifest = {
            'source': 'tiengiang_manual',
            'actor': actor,
            'source_note': (source_note or '')[:240],
            'retrieved_at_utc': when,
            'normalized_rows': len(incoming),
            'warnings': warnings,
        }
        (run_dir / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        merge_res = _merge_live_rows(incoming, _live_store_path())
        if merge_res['added'] > 0:
            _invalidate_caches()
        return {
            'added_rows': merge_res['added'],
            'total_rows': merge_res['total'],
            'new_dates': merge_res['new_dates'],
            'warnings': warnings,
            'status': status(),
        }
