"""Build the field-side gate bulletin store from Tiền Giang irrigation bulletins already on disk.

Reads the archived bulletins (data/external/tiengiang_dry_bulletins_20261129/raw_html) and the pages kept by the live
collector (data/live/tiengiang/*/raw). Downloads nothing. Writes data/derived/tiengiang_gate_bulletin_v1/.

    .venv\\Scripts\\python.exe -I scripts/processing/build_gate_bulletin.py
"""
import csv
import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from backend.domain import gate_bulletin as gb  # noqa: E402

ARCHIVE = ROOT / 'data/external/tiengiang_dry_bulletins_20261129'
LIVE = ROOT / 'data/live/tiengiang'
GATES = ROOT / 'data/derived/gate_review_v1/gates.json'
OUT = ROOT / 'data/derived/tiengiang_gate_bulletin_v1'
READING_COLUMNS = ('report_id', 'observed_date', 'section', 'project', 'point_name', 'point_key', 'water_level_m', 'gate_status',
                   'level_text', 'range_min_m', 'range_max_m', 'change_m', 'change_text', 'salinity_gate_g_l', 'salinity_200m_g_l',
                   'salinity_columns', 'rain_mm', 'source_url', 'source_file')
OPERATION_COLUMNS = ('report_id', 'operation_date', 'area', 'gate_name', 'point_key', 'action', 'planned', 'sentence', 'source_url')
POINT_COLUMNS = ('point_key', 'point_name', 'section', 'project', 'match_status', 'gate_ids', 'first', 'last', 'readings',
                 'salinity_readings')


def _report_id(url):
    m = re.search(r'[?&]id=(\d+)', url or '')
    return m.group(1) if m else None


def sources():
    """(report_id, url, path) per bulletin; the earliest stored copy of a report wins."""
    found = {}
    with (ARCHIVE / 'article_inventory.csv').open(encoding='utf-8-sig', newline='') as stream:
        for row in csv.DictReader(stream):
            path = ARCHIVE / 'raw_html' / f"{row['id']}.html"
            if path.exists():
                found.setdefault(row['id'], (row['url'], path))
    for manifest in sorted(LIVE.glob('*/manifest.json')):
        for item in json.loads(manifest.read_text(encoding='utf-8')).get('files', []):
            report = _report_id(item.get('url'))
            path = manifest.parent / item['file']
            if report and 'chi-tiet-tin-tuc' in item.get('url', '') and path.exists():
                found.setdefault(report, (item['url'], path))
    return found


def _write(path, columns, rows):
    with path.open('w', encoding='utf-8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=columns, extrasaction='ignore', lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)


def build():
    gates = json.loads(GATES.read_text(encoding='utf-8'))['gates']
    readings, operations, empty = [], [], []
    for report, (url, path) in sorted(sources().items()):
        found, ops = gb.parse_bulletin(path.read_bytes())
        if not found:
            empty.append(report)
        relative = path.relative_to(ROOT).as_posix()
        for row in found:
            readings.append({**row, 'report_id': report, 'point_key': gb.name_key(row['point_name']), 'source_url': url, 'source_file': relative})
        for row in ops:
            operations.append({**row, 'report_id': report, 'point_key': gb.name_key(row['gate_name']), 'source_url': url})
    # one value per point and day: a later report repeating a day does not add a second reading
    unique = {}
    for row in sorted(readings, key=lambda r: int(r['report_id'])):
        unique.setdefault((row['observed_date'], row['section'], row['point_key']), row)
    readings = sorted(unique.values(), key=lambda r: (r['observed_date'] or '', r['section'], r['point_key']))
    operations = sorted({(o['operation_date'], o['point_key'], o['action'], o['planned']): o for o in operations}.values(),
                        key=lambda o: (o['operation_date'] or '', o['point_key']))
    points = {}
    for row in readings:
        item = points.setdefault(row['point_key'], dict(point_key=row['point_key'], point_name=row['point_name'], section=row['section'],
                                                        project=row['project'], first=row['observed_date'], readings=0, salinity_readings=0))
        item['last'] = row['observed_date']
        item['readings'] += 1
        item['salinity_readings'] += row['salinity_gate_g_l'] is not None
    for item in points.values():
        status, ids = gb.match_gates(item['point_name'], gates)
        item.update(match_status=status, gate_ids=';'.join(ids))
    OUT.mkdir(parents=True, exist_ok=True)
    _write(OUT / 'readings.csv', READING_COLUMNS, readings)
    _write(OUT / 'operations.csv', OPERATION_COLUMNS, operations)
    _write(OUT / 'points.csv', POINT_COLUMNS, sorted(points.values(), key=lambda p: p['point_key']))
    files = {name: hashlib.sha256((OUT / name).read_bytes()).hexdigest() for name in ('readings.csv', 'operations.csv', 'points.csv')}
    manifest = dict(
        dataset='tiengiang_gate_bulletin_v1', built_at_utc=datetime.now(timezone.utc).isoformat(timespec='seconds'),
        source_dataset='tiengiang_dry_bulletins_20261129 + tiengiang_live_2026_27',
        source_reports=len(sources()), reports_without_rows=empty, readings=len(readings), operations=len(operations), points=len(points),
        first=readings[0]['observed_date'] if readings else None, last=readings[-1]['observed_date'] if readings else None,
        meaning=('Mực nước đồng và độ mặn đo tại cống/cầu và cách cống 200 m phía đồng (mục III, IV bản tin Thủy lợi Tiền Giang); '
                 'không phải độ mặn trên sông, không gộp vào chuỗi EC trạm. Ngày là mốc 7h00 in trong bản tin.'),
        gate_match='Khớp theo tên với data/derived/gate_review_v1/gates.json; AMBIGUOUS khi nhiều hồ sơ cùng tên, chưa duyệt.',
        sha256=files)
    (OUT / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    return manifest


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    result = build()
    print(json.dumps({k: v for k, v in result.items() if k != 'sha256'}, ensure_ascii=False, indent=1))
