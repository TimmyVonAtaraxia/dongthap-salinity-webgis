import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from PIL import Image

from backend import security
from backend.auth.current_user import AuthenticatedUser, read_optional_user
from backend.auth.roles import Role
from backend.main import app

BASE = '/api/v1/gate-submissions'
PAYLOAD = {'kind': 'NEW', 'gate_name': 'Cống thử', 'locality': 'Xã thử', 'latitude': 10.3, 'longitude': 106.5,
           'description': 'Mô tả hiện trạng công trình thử nghiệm.', 'contact': 'riêng tư'}


def jpeg_with_gps():
    image = Image.new('RGB', (8, 8), 'blue')
    exif = Image.Exif()
    exif[0x010F] = 'CameraMaker'
    out = io.BytesIO()
    image.save(out, 'JPEG', exif=exif)
    return out.getvalue()


class GateSubmissionTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.env = patch.dict(os.environ, {'WEBGIS_SUBMISSIONS_DIR': self.folder, 'WEBGIS_SUBMISSIONS_ALLOW_REMOTE': 'true',
                                           'WEBGIS_SCAN_COMMAND': ''})
        self.env.start()
        security.reset_rate_limits()
        self.client = TestClient(app)

    def tearDown(self):
        app.dependency_overrides.clear()
        self.env.stop()
        security.reset_rate_limits()

    def sign_in(self, role):
        app.dependency_overrides[read_optional_user] = lambda: AuthenticatedUser('u', 'reviewer1', 'R', role)

    def create(self):
        response = self.client.post(BASE, json=PAYLOAD)
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def test_full_workflow_submit_request_info_supplement_approve(self):
        made = self.create()
        code = {'tracking_code': made['tracking_code']}
        self.assertNotIn(made['tracking_code'].split('.')[1], (Path(self.folder) / made['id'] / 'record.json').read_text('utf-8'))
        self.sign_in(Role.INSPECTOR)
        url = f'{BASE}/{made["id"]}/review'
        self.assertEqual(self.client.post(url, json={'decision': 'REQUEST_INFO'}).status_code, 422)
        self.assertEqual(self.client.post(url, json={'decision': 'REQUEST_INFO', 'note': 'Thêm ảnh'}).status_code, 200)
        app.dependency_overrides.clear()
        tracked = self.client.post(f'{BASE}/track', json=code).json()
        self.assertEqual(tracked['status'], 'NEEDS_INFO')
        self.assertNotIn('reviewer1', json.dumps(tracked))
        again = self.client.post(f'{BASE}/supplement', json=code | {'note': 'Đã bổ sung thông tin.'}).json()
        self.assertEqual(again['status'], 'PENDING')
        self.sign_in(Role.INSPECTOR)
        approved = self.client.post(url, json={'decision': 'APPROVE'}).json()
        self.assertEqual(approved['status'], 'APPROVED')
        self.assertEqual(approved['history'][-1]['actor'], 'reviewer1')
        self.assertEqual(self.client.post(url, json={'decision': 'APPROVE'}).status_code, 409)

    def test_public_and_field_staff_cannot_read_or_review(self):
        made = self.create()
        self.assertEqual(self.client.get(BASE).status_code, 401)
        self.sign_in(Role.FIELD_STAFF)
        self.assertEqual(self.client.get(BASE).status_code, 403)
        self.assertEqual(self.client.post(f'{BASE}/{made["id"]}/review', json={'decision': 'APPROVE'}).status_code, 403)

    def test_wrong_code_and_cross_origin_are_refused(self):
        made = self.create()
        wrong = made['id'] + '.' + 'x' * 24
        self.assertEqual(self.client.post(f'{BASE}/track', json={'tracking_code': wrong}).status_code, 404)
        response = self.client.post(BASE, json=PAYLOAD, headers={'Origin': 'https://elsewhere.example'})
        self.assertEqual(response.status_code, 403)

    def test_upload_strips_exif_and_refuses_other_content(self):
        made = self.create()
        headers = {'X-Tracking-Code': made['tracking_code'], 'Content-Type': 'application/octet-stream'}
        ok = self.client.post(f'{BASE}/files?name=anh.jpg', content=jpeg_with_gps(), headers=headers)
        self.assertEqual(ok.status_code, 200, ok.text)
        stored = next((Path(self.folder) / made['id']).glob('*.jpg'))
        self.assertNotIn(b'CameraMaker', stored.read_bytes())
        bad = self.client.post(f'{BASE}/files?name=x.html', content=b'<script>1</script>', headers=headers)
        self.assertEqual(bad.status_code, 415)
        self.assertEqual(self.client.get(f'{BASE}/{made["id"]}/files/{stored.name}').status_code, 401)

    def test_create_is_rate_limited_and_requires_coordinate_pair(self):
        self.assertEqual(self.client.post(BASE, json=PAYLOAD | {'longitude': None}).status_code, 422)
        codes = [self.client.post(BASE, json=PAYLOAD).status_code for _ in range(6)]
        self.assertEqual(codes[-1], 429)

    def upload(self, code, content):
        headers = {'X-Tracking-Code': code, 'Content-Type': 'application/octet-stream'}
        return self.client.post(f'{BASE}/files?name=a', content=content, headers=headers)

    def test_remote_callers_and_proxied_callers_are_refused_by_default(self):
        with patch.dict(os.environ, {'WEBGIS_SUBMISSIONS_ALLOW_REMOTE': 'false'}):
            self.assertEqual(self.client.post(BASE, json=PAYLOAD).status_code, 403)
            local = TestClient(app, client=('127.0.0.1', 5000))
            self.assertEqual(local.post(BASE, json=PAYLOAD).status_code, 201)
            proxied = local.post(BASE, json=PAYLOAD, headers={'X-Forwarded-For': '203.0.113.9'})
            self.assertEqual(proxied.status_code, 403)

    def test_active_pdf_and_failed_scan_are_refused(self):
        code = self.create()['tracking_code']
        self.assertEqual(self.upload(code, b'%PDF-1.4 1 0 obj <</Type/Catalog/OpenAction 2 0 R>>').status_code, 415)
        self.assertEqual(self.upload(code, b'%PDF-1.4 1 0 obj <</Type/Catalog>>').status_code, 200)
        with patch.dict(os.environ, {'WEBGIS_SCAN_COMMAND': 'cmd /c exit 2'}):
            self.assertEqual(self.upload(code, b'%PDF-1.4 1 0 obj <</Type/Catalog>>').status_code, 415)

    def test_honeypot_and_contact_removal(self):
        self.assertEqual(self.client.post(BASE, json=PAYLOAD | {'website': 'http://spam'}).status_code, 422)
        made = self.create()
        gone = self.client.post(f'{BASE}/forget-contact', json={'tracking_code': made['tracking_code']}).json()
        self.assertIsNone(gone['fields']['contact'])
        self.assertEqual(gone['history'][-1]['action'], 'CONTACT_REMOVED')

    def test_one_code_cannot_read_another_record(self):
        first, second = self.create(), self.create()
        mixed = second['id'] + '.' + first['tracking_code'].split('.', 1)[1]
        self.assertEqual(self.client.post(f'{BASE}/track', json={'tracking_code': mixed}).status_code, 404)

    def test_retention_purge_is_a_dry_run_unless_applied_and_backup_verifies(self):
        from datetime import datetime, timedelta, timezone
        from backend.services import gate_submissions as service
        made = self.create()
        self.upload(made['tracking_code'], jpeg_with_gps())
        self.sign_in(Role.INSPECTOR)
        self.client.post(f'{BASE}/{made["id"]}/review', json={'decision': 'REJECT', 'note': 'thử'})
        later = datetime.now(timezone.utc) + timedelta(days=200)
        self.assertEqual(service.purge(later), {'contacts': 1, 'files': 1})
        self.assertEqual(len(list((Path(self.folder) / made['id']).glob('*.jpg'))), 1)
        target, check = service.backup(tempfile.mkdtemp())
        self.assertEqual(check['mismatched'], [])
        self.assertEqual(service.purge(later, apply=True), {'contacts': 1, 'files': 1})
        self.assertEqual(list((Path(self.folder) / made['id']).glob('*.jpg')), [])
        self.assertEqual(service.purge(later, apply=True), {'contacts': 0, 'files': 0})


if __name__ == '__main__':
    unittest.main()
