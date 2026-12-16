"""Citizen submissions about irrigation structures, kept as private files outside the databases.

A submission never creates or edits an official record. The citizen holds a tracking code (shown once; only its hash
is stored). Reviewers see the content; the public sees nothing.
"""
import hashlib
import hmac
import io
import json
import os
import re
import secrets
import shlex
import shutil
import subprocess
import tempfile
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID, uuid4

from backend.paths import REPO_ROOT
from backend.services.workspace import WorkspaceError

DEFAULT_DIR = REPO_ROOT / 'data/submissions/gates'
OPEN = ('PENDING', 'NEEDS_INFO')
DECISIONS = {'APPROVE': 'APPROVED', 'REJECT': 'REJECTED', 'REQUEST_INFO': 'NEEDS_INFO'}
MAX_FILE_BYTES = 4 * 1024 * 1024
MAX_FILES = 5
MAX_OPEN_SUBMISSIONS = 500
MAX_HISTORY = 100
MAX_NEW_PER_DAY = 100
# Retention after a final decision (proposed policy, see the runbook): contact details first, then the files.
CONTACT_DAYS = 180
REJECTED_FILE_DAYS = 90
# Names that make a PDF run or fetch something when opened. A cheap refusal, not a virus scanner.
PDF_ACTIVE = (b'/JavaScript', b'/JS', b'/Launch', b'/EmbeddedFile', b'/OpenAction', b'/AA', b'/RichMedia',
              b'/SubmitForm', b'/ImportData', b'/XFA', b'/ObjStm', b'/Encrypt')
_lock = threading.Lock()


def _directory():
    return Path(os.getenv('WEBGIS_SUBMISSIONS_DIR') or DEFAULT_DIR)


def _now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def _folder(submission_id):
    try:
        return _directory() / str(UUID(str(submission_id)))
    except ValueError as exc:
        raise WorkspaceError(404, 'Không tìm thấy hồ sơ.') from exc


def _read(folder):
    try:
        return json.loads((folder / 'record.json').read_text(encoding='utf-8'))
    except FileNotFoundError as exc:
        raise WorkspaceError(404, 'Không tìm thấy hồ sơ.') from exc


def _write(folder, record):
    temporary = folder / 'record.tmp'
    temporary.write_text(json.dumps(record, ensure_ascii=False, indent=1), encoding='utf-8')
    temporary.replace(folder / 'record.json')


def _all():
    directory = _directory()
    if not directory.is_dir():
        return []
    return [json.loads(p.read_text(encoding='utf-8')) for p in directory.glob('*/record.json')]


def create(fields):
    code = secrets.token_urlsafe(18)
    submission_id = str(uuid4())
    with _lock:
        today = _now()[:10]
        if sum(r['created_at'].startswith(today) for r in _all()) >= MAX_NEW_PER_DAY:
            raise WorkspaceError(429, 'Đã đạt số hồ sơ tối đa trong ngày. Vui lòng gửi lại vào ngày mai.')
        if sum(r['status'] in OPEN for r in _all()) >= MAX_OPEN_SUBMISSIONS:
            raise WorkspaceError(429, 'Hàng chờ đang đầy. Vui lòng gửi lại sau.')
        folder = _directory() / submission_id
        folder.mkdir(parents=True)
        _write(folder, {'id': submission_id, 'code_sha256': hashlib.sha256(code.encode()).hexdigest(),
                        'status': 'PENDING', 'created_at': _now(), 'updated_at': _now(), 'fields': fields,
                        'files': [], 'history': [{'at': _now(), 'actor': 'Người gửi', 'action': 'SUBMITTED', 'note': ''}]})
    return {'tracking_code': f'{submission_id}.{code}', 'id': submission_id, 'status': 'PENDING'}


def _owned(tracking_code):
    submission_id, _, code = str(tracking_code).partition('.')
    folder = _folder(submission_id)
    record = _read(folder)
    if not code or not hmac.compare_digest(record['code_sha256'], hashlib.sha256(code.encode()).hexdigest()):
        raise WorkspaceError(404, 'Không tìm thấy hồ sơ.')
    return folder, record


def citizen_view(record):
    return {'id': record['id'], 'status': record['status'], 'created_at': record['created_at'],
            'updated_at': record['updated_at'], 'fields': record['fields'],
            'files': [{'name': f['name'], 'bytes': f['bytes']} for f in record['files']],
            # Reviewer identity stays internal.
            'history': [{'at': h['at'], 'actor': h['actor'] if h['actor'] in ('Người gửi', 'Hệ thống') else 'Cán bộ',
                         'action': h['action'], 'note': h['note']} for h in record['history']]}


def track(tracking_code):
    return citizen_view(_owned(tracking_code)[1])


def _require_open(record):
    if record['status'] not in OPEN:
        raise WorkspaceError(409, 'Hồ sơ đã được xử lý; không bổ sung được nữa.')
    if len(record['history']) >= MAX_HISTORY:
        raise WorkspaceError(409, 'Hồ sơ đã đạt giới hạn số lần bổ sung.')


def supplement(tracking_code, note):
    with _lock:
        folder, record = _owned(tracking_code)
        _require_open(record)
        record['history'].append({'at': _now(), 'actor': 'Người gửi', 'action': 'SUPPLEMENTED', 'note': note})
        record.update(status='PENDING', updated_at=_now())
        _write(folder, record)
    return citizen_view(record)


def _sanitise(content):
    """Accept JPEG, PNG or PDF by content. Images are re-encoded so EXIF (including GPS) is not retained."""
    if content.startswith(b'%PDF-'):
        # compressed object streams and encryption would hide active content from this check, so they are refused too
        found = [n.decode() for n in PDF_ACTIVE if re.search(re.escape(n) + rb'(?![A-Za-z])', content)]
        if found:
            raise WorkspaceError(415, 'PDF có nội dung chủ động, nén ẩn đối tượng hoặc mã hóa; vui lòng gửi ảnh chụp trang.')
        return content, 'pdf', 'application/pdf'
    if not (content.startswith(b'\xff\xd8\xff') or content.startswith(b'\x89PNG\r\n\x1a\n')):
        raise WorkspaceError(415, 'Chỉ nhận ảnh JPEG, PNG hoặc tệp PDF.')
    from PIL import Image, ImageOps
    try:
        with Image.open(io.BytesIO(content)) as image:
            if image.width * image.height > 40_000_000:
                raise WorkspaceError(413, 'Ảnh quá lớn (trên 40 triệu điểm ảnh).')
            clean = ImageOps.exif_transpose(image).convert('RGB')
            out = io.BytesIO()
            clean.save(out, 'JPEG', quality=88)
    except WorkspaceError:
        raise
    except Exception as exc:
        raise WorkspaceError(415, 'Không đọc được ảnh.') from exc
    return out.getvalue(), 'jpg', 'image/jpeg'


def _scan(data, extension):
    """Run the scanner named in WEBGIS_SCAN_COMMAND ({file} is replaced). Non-zero exit refuses the upload."""
    template = os.getenv('WEBGIS_SCAN_COMMAND', '').strip()
    if not template:
        return 'NOT_SCANNED'
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / f'upload.{extension}'
        path.write_bytes(data)
        command = [part.strip('"').replace('{file}', str(path)) for part in shlex.split(template, posix=False)]
        try:
            done = subprocess.run(command, capture_output=True, timeout=120, check=False)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise WorkspaceError(503, 'Chưa quét được tệp; tệp không được nhận.') from exc
        if done.returncode != 0 or not path.exists():
            raise WorkspaceError(415, 'Tệp không qua được bước quét.')
    return 'CLEAN'


def add_file(tracking_code, name, content):
    if len(content) > MAX_FILE_BYTES:
        raise WorkspaceError(413, 'Mỗi tệp tối đa 4 MB.')
    data, extension, media = _sanitise(content)
    scan = _scan(data, extension)
    label = re.sub(r'[\x00-\x1f\\/:*?"<>|]+', '_', str(name))[:80] or 'tep'
    with _lock:
        folder, record = _owned(tracking_code)
        _require_open(record)
        if len(record['files']) >= MAX_FILES:
            raise WorkspaceError(409, f'Tối đa {MAX_FILES} tệp cho mỗi hồ sơ.')
        stored = f'{uuid4().hex}.{extension}'
        (folder / stored).write_bytes(data)
        record['files'].append({'stored': stored, 'name': label, 'bytes': len(data), 'media_type': media,
                                'sha256': hashlib.sha256(data).hexdigest(), 'uploaded_at': _now(), 'scan': scan})
        record['history'].append({'at': _now(), 'actor': 'Người gửi', 'action': 'FILE_ADDED', 'note': label})
        record.update(status='PENDING', updated_at=_now())
        _write(folder, record)
    return citizen_view(record)


def forget_contact(tracking_code):
    """The sender may remove their contact details at any time; the rest of the record stays for review."""
    with _lock:
        folder, record = _owned(tracking_code)
        record['fields']['contact'] = None
        record['history'].append({'at': _now(), 'actor': 'Người gửi', 'action': 'CONTACT_REMOVED', 'note': ''})
        record['updated_at'] = _now()
        _write(folder, record)
    return citizen_view(record)


def purge(now=None, apply=False):
    """Apply the retention periods to decided records. Reports only unless apply is true."""
    now = now or datetime.now(timezone.utc)
    report = {'contacts': 0, 'files': 0}
    with _lock:
        for record in _all():
            if record['status'] in OPEN:
                continue
            age = now - datetime.fromisoformat(record['updated_at'])
            folder = _directory() / record['id']
            changed = False
            if age >= timedelta(days=CONTACT_DAYS) and record['fields'].get('contact'):
                report['contacts'] += 1
                record['fields']['contact'] = None
                changed = True
            if record['status'] == 'REJECTED' and age >= timedelta(days=REJECTED_FILE_DAYS) and record['files']:
                report['files'] += len(record['files'])
                if apply:
                    for item in record['files']:
                        (folder / item['stored']).unlink(missing_ok=True)
                record['files'] = []
                changed = True
            if changed and apply:
                record['history'].append({'at': now.isoformat(timespec='seconds'), 'actor': 'Hệ thống',
                                          'action': 'RETENTION_PURGE', 'note': ''})
                _write(folder, record)
    return report


def backup(destination):
    """Copy the whole store into a new dated folder with a checksum manifest, then verify the copy."""
    source = _directory()
    target = Path(destination) / f'gate-submissions-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}'
    with _lock:
        shutil.copytree(source, target / 'data')
    manifest = {str(p.relative_to(target)).replace(os.sep, '/'): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in sorted((target / 'data').rglob('*')) if p.is_file()}
    (target / 'manifest.json').write_text(json.dumps(manifest, indent=1), encoding='utf-8')
    return target, verify_backup(target)


def verify_backup(target):
    target = Path(target)
    manifest = json.loads((target / 'manifest.json').read_text(encoding='utf-8'))
    bad = [name for name, digest in manifest.items()
           if not (target / name).is_file() or hashlib.sha256((target / name).read_bytes()).hexdigest() != digest]
    return {'files': len(manifest), 'mismatched': bad}


def queue(status=None):
    items = [r for r in _all() if status is None or r['status'] == status]
    items.sort(key=lambda r: r['created_at'])
    return {'items': [{k: v for k, v in r.items() if k != 'code_sha256'} for r in items], 'total': len(items)}


def review(submission_id, decision, note, reviewer):
    if decision != 'APPROVE' and not note.strip():
        raise WorkspaceError(422, 'Cần ghi lý do khi từ chối hoặc yêu cầu bổ sung.')
    with _lock:
        folder = _folder(submission_id)
        record = _read(folder)
        _require_open(record)
        record['history'].append({'at': _now(), 'actor': reviewer, 'action': decision, 'note': note})
        record.update(status=DECISIONS[decision], updated_at=_now())
        _write(folder, record)
    return {k: v for k, v in record.items() if k != 'code_sha256'}


def file_content(submission_id, stored):
    folder = _folder(submission_id)
    item = next((f for f in _read(folder)['files'] if f['stored'] == stored), None)
    if item is None:
        raise WorkspaceError(404, 'Không tìm thấy tệp.')
    return (folder / item['stored']).read_bytes(), item
