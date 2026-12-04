"""Check an owner-filled gate_review_decisions.csv. Without --apply it only reports.

--apply writes data/derived/gate_review_v1/owner_decisions.json (a versioned display file). It never changes a
database, a source coordinate or station_location_v5; applying to business data needs a separate approval.
"""
import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from backend.services.gate_review import DEFAULT_DIR, check_decision_file  # noqa: E402

PACKAGE = ROOT / 'outputs/gate_reconciliation_20261205'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('csv', type=Path)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    manifest = json.loads((PACKAGE / 'package_manifest.json').read_text(encoding='utf-8'))
    current = json.loads((DEFAULT_DIR / 'manifest.json').read_text(encoding='utf-8'))['package']
    if current != manifest['decisions_sha256_blank']:
        raise SystemExit('Gói hiển thị và gói xét duyệt khác phiên bản. Tạo lại trước khi áp dụng.')
    content = args.csv.read_text(encoding='utf-8-sig')
    accepted, errors = check_decision_file(content, manifest)
    for error in errors:
        print(error)
    counts = {}
    for item in accepted.values():
        counts[item['owner_decision']] = counts.get(item['owner_decision'], 0) + 1
    print(f'Hợp lệ: {len(accepted)} quyết định {counts}; lỗi: {len(errors)}.')
    if errors:
        raise SystemExit(1)
    if not args.apply:
        print('Chạy thử: chưa ghi gì. Thêm --apply để ghi tệp quyết định hiển thị.')
        return
    target = DEFAULT_DIR / 'owner_decisions.json'
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    if target.exists():
        target.replace(DEFAULT_DIR / f'owner_decisions.{stamp}.bak.json')
    target.write_text(json.dumps({'package': current, 'applied_at_utc': stamp,
                                  'decision_file_sha256': hashlib.sha256(args.csv.read_bytes()).hexdigest(),
                                  'gates': accepted}, ensure_ascii=False, indent=1), encoding='utf-8')
    print(f'Đã ghi {target}')


if __name__ == '__main__':
    main()
