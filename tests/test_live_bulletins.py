"""Tests for live_bulletins service, dynamic trained_daily/station_page overlay, and staff RBAC routes."""
from __future__ import annotations

import base64
from datetime import date
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.auth.current_user import AuthenticatedUser, read_optional_user
from backend.auth.roles import Role
from backend.main import app
from backend.services import live_bulletins, station_page, trained_daily
from backend.repositories import salinity_warehouse

STAFF = AuthenticatedUser('00000000-0000-0000-0000-000000000001', 'staff_test', 'Cán bộ', Role.FIELD_STAFF)
INSPECTOR = AuthenticatedUser('00000000-0000-0000-0000-000000000003', 'inspector_test', 'Cán bộ kiểm tra', Role.INSPECTOR)
PUBLIC = AuthenticatedUser('00000000-0000-0000-0000-000000000002', 'guest', 'Khách', Role.PUBLIC)

SAMPLE_PASTE_20261213 = """Báo cáo tình hình mặn, mực nước, mưa và vận hành công trình ngày 13/12/2026
(Từ 7h00 ngày 12/12/2026 đến 7h00 ngày 13/12/2026)
II. ĐỘ MẶN TRÊN SÔNG
Điểm đo Chiều 11/12 Sáng 12/12 Chiều 12/12 Sáng 13/12 Chênh lệch Chênh lệch 7h00 13/12/2026
Trên sông Tiền
Vàm Kênh 12,90(18h30) 13,40(3h55) 12,40(19h10) 12,20(4h30) giảm 0,50 g/l giảm 1,20 g/l 10,10
Long Hải 4,50(19h10) 3,20(4h50) 3,20(19h40) 3,00(5h00) giảm 1,30 g/l giảm 0,20 g/l 2,90
Rạch Vách 1,60(19h00) 1,50(3h00) 1,00(19h00) 0,80(3h00) giảm 0,60 g/l giảm 0,70 g/l 0,40
Vàm Giồng 0,00(19h00) 0,00(5h00) 0,00(20h00) 0,00(5h20) tương đương tương đương 0,00
Trên sông cửa Trung
Rạch Mương 10,10(19h00) 8,80(4h20) 11,10(19h55) 7,80(5h00) tăng 1,00 g/l giảm 1,00 g/l 3,70
Trên sông Soài Rạp, Vàm Cỏ và kênh Chợ Gạo
Mỹ Điền 14,00(19h00) 12,80(3h00) 14,60(21h00) 13,90(5h00) tăng 0,60 g/l tăng 1,10 g/l 13,80
Rạch Băng 6,30(19h00) 6,60(5h00) 6,50(19h00) 6,80(5h00) tăng 0,20 g/l tăng 0,20 g/l 6,70
Cống Số 3 ST 0,00(19h50) 0,00(5h20) 0,00(20h30) 0,00(5h45) tương đương tương đương 0,00
III. MỰC NƯỚC ĐỒNG PHÍA TÂY (m)
"""


def _build_html_bulletin(day_str: str, vam_kenh_07h: str, peaks: tuple[str, str, str, str]) -> bytes:
    dd, mm, yyyy = day_str.split('/')[0], day_str.split('/')[1], day_str.split('/')[2]
    d = int(dd)
    d_minus_2 = f'{d - 2:02d}/{mm}'
    d_minus_1 = f'{d - 1:02d}/{mm}'
    return f"""<html><body>
    <h2>Báo cáo tình hình mặn ngày {day_str}</h2>
    <table>
      <tr><td>II. ĐỘ MẶN TRÊN SÔNG</td></tr>
      <tr><td>Điểm đo</td><td>Độ mặn cao nhất (g/l)</td><td>Chênh chiều</td><td>Chênh sáng</td><td>7h00 {day_str}</td></tr>
      <tr><td>Chiều {d_minus_2}</td><td>Sáng {d_minus_1}</td><td>Chiều {d_minus_1}</td><td>Sáng {dd}/{mm}</td></tr>
      <tr><td>Vàm Kênh</td><td>{peaks[0]}(18h30)</td><td>{peaks[1]}(3h55)</td><td>{peaks[2]}(19h10)</td><td>{peaks[3]}(4h30)</td><td>giam</td><td>giam</td><td>{vam_kenh_07h}</td></tr>
      <tr><td>Long Hải</td><td>4,50(19h10)</td><td>3,20(4h50)</td><td>3,20(19h40)</td><td>3,00(5h00)</td><td>giam</td><td>giam</td><td>2,90</td></tr>
      <tr><td>III. MỰC NƯỚC ĐỒNG PHÍA TÂY</td></tr>
    </table>
    </body></html>""".encode('utf-8')


class LiveBulletinsParserAndSyncTests(unittest.TestCase):
    def setUp(self):
        live_bulletins._invalidate_caches()
        self.addCleanup(live_bulletins._invalidate_caches)

    def test_extract_tiengiang_html_archived_real_sample(self):
        sample_dir = Path('data/staging/public_supplement_20261208_http/raw')
        samples = sorted(sample_dir.glob('thuyloitiengiang_id*.html'))
        if not samples:
            self.skipTest('No archived thuyloitiengiang HTML sample in workspace')
        raw = samples[-1].read_bytes()
        rows, warnings, report_iso = live_bulletins.extract_tiengiang_html(raw)
        self.assertIsNotNone(report_iso)
        self.assertEqual(warnings, [])
        stations = {r['station'] for r in rows}
        self.assertIn('VAM_KENH', stations)
        self.assertIn('LONG_HAI', stations)
        self.assertIn('CONG_SO_3_ST', stations)
        self.assertTrue(any(r['aggregation'] == 'spot_07h' for r in rows))
        self.assertTrue(any(r['aggregation'] == 'tidal_peak_am' for r in rows))
        self.assertTrue(any(r['aggregation'] == 'tidal_peak_pm' for r in rows))

    def test_extract_tiengiang_text_matches_2026_12_13_bulletin(self):
        with patch.object(trained_daily, 'today', return_value=date(2026, 12, 15)):
            preview = live_bulletins.preview_manual(pasted_text=SAMPLE_PASTE_20261213)
        self.assertEqual(preview['report_date'], '2026-12-13')
        rows = preview['rows']
        stations = {r['station'] for r in rows}
        self.assertEqual(
            stations,
            {'VAM_KENH', 'LONG_HAI', 'RACH_VACH', 'VAM_GIONG', 'RACH_MUONG', 'MY_DIEN', 'RACH_BANG', 'CONG_SO_3_ST'},
        )
        vk_07 = next(r for r in rows if r['station'] == 'VAM_KENH' and r['aggregation'] == 'spot_07h')
        self.assertEqual(vk_07['observation_date'], '2026-12-13')
        self.assertAlmostEqual(vk_07['value_g_l'], 10.10, places=2)
        vk_pm_12 = next(
            r for r in rows
            if r['station'] == 'VAM_KENH' and r['observation_date'] == '2026-12-12' and r['aggregation'] == 'tidal_peak_pm'
        )
        self.assertAlmostEqual(vk_pm_12['value_g_l'], 12.40, places=2)

    def test_extract_tabular_csv_and_validation_rejects_future_dates(self):
        csv_text = (
            'station,observation_date,aggregation,value_g_l\n'
            'Vàm Kênh,2026-12-13,spot_07h,10.1\n'
            'Long Hải,2026-12-20,spot_07h,5.0\n'
            'Mỹ Điền,2026-12-13,spot_07h,99.0\n'
        ).encode('utf-8')
        b64 = base64.b64encode(csv_text).decode('ascii')
        with patch.object(trained_daily, 'today', return_value=date(2026, 12, 15)):
            preview = live_bulletins.preview_manual(filename='manual.csv', content_base64=b64)
        self.assertEqual(preview['count'], 1)
        self.assertEqual(preview['rows'][0]['station'], 'VAM_KENH')
        self.assertGreaterEqual(len(preview['warnings']), 2)

    def test_sync_tiengiang_catches_up_multi_day_gap_and_is_idempotent(self):
        articles = [
            {'id': 3001, 'name': 'Báo cáo tình hình mặn ngày 13/12/2026'},
            {'id': 3002, 'name': 'Báo cáo tình hình mặn ngày 14/12/2026'},
            {'id': 3003, 'name': 'Báo cáo tình hình mặn ngày 15/12/2026'},
        ]
        pages = {
            live_bulletins.ARTICLE_URL.format('3001'): _build_html_bulletin('13/12/2026', '10,10', ('12,90', '13,40', '12,40', '12,20')),
            live_bulletins.ARTICLE_URL.format('3002'): _build_html_bulletin('14/12/2026', '9,50', ('12,00', '11,80', '11,50', '11,10')),
            live_bulletins.ARTICLE_URL.format('3003'): _build_html_bulletin('15/12/2026', '8,90', ('11,00', '10,50', '10,20', '9,80')),
        }

        def fake_fetch(url, *, data=None, timeout=12.0):
            del timeout
            if data is not None:
                return json.dumps({'data': articles}).encode('utf-8')
            return pages[url]

        with tempfile.TemporaryDirectory() as tmp:
            store = Path(tmp) / 'ec_live_2026_27.csv'
            with patch.dict(os.environ, {'WEBGIS_EC_LIVE_FILE': str(store)}), \
                    patch.object(trained_daily, 'today', return_value=date(2026, 12, 15)), \
                    patch.object(live_bulletins, '_http_fetch', side_effect=fake_fetch), \
                    patch.object(live_bulletins.time, 'sleep'):
                first = live_bulletins.sync_tiengiang(actor='staff_test')
                second = live_bulletins.sync_tiengiang(actor='staff_test')
                st = live_bulletins.status()

            self.assertEqual(first['fetched_articles'], 3)
            self.assertGreater(first['added_rows'], 0)
            self.assertIn('2026-12-13', first['new_dates'])
            self.assertIn('2026-12-15', first['new_dates'])
            self.assertEqual(second['added_rows'], 0)
            self.assertEqual(st['latest_observation_date'], '2026-12-15')


class DynamicOverlayAndRbacTests(unittest.TestCase):
    def setUp(self):
        live_bulletins._invalidate_caches()
        self.addCleanup(live_bulletins._invalidate_caches)

    def test_trained_daily_infer_overlays_live_rows_into_latest_without_affecting_history(self):
        data = trained_daily.bundle()
        self.assertIsNotNone(data)
        with tempfile.TemporaryDirectory() as tmp:
            store = Path(tmp) / 'ec_live_2026_27.csv'
            with patch.dict(os.environ, {'WEBGIS_EC_LIVE_FILE': str(store)}), \
                    patch.object(trained_daily, 'today', return_value=date(2026, 12, 15)):
                live_bulletins.commit_manual([
                    {
                        'station': 'VAM_KENH',
                        'observation_date': '2026-12-13',
                        'aggregation': 'spot_07h',
                        'value_g_l': 10.10,
                    },
                ])
                meta = data['manifest']['settings']
                _, _, _, _, _, meteo = trained_daily._context(
                    data['run'], data['manifest']['files']['input_targets.csv.gz'], meta['meteo_sha256'],
                )
                last_ord = date.fromisoformat(meteo['__meta__']['max_date']).toordinal()
                target_ord = date(2026, 12, 15).toordinal()
                fake_meteo = {
                    code: {
                        d: dict(days[last_ord])
                        for d in range(target_ord - 7, target_ord + 1)
                    }
                    for code, days in meteo.items()
                    if code != '__meta__' and last_ord in days
                }
                with patch.object(trained_daily, '_fetch_live_meteo_window', return_value=fake_meteo):
                    inferred = trained_daily._infer(
                        data['run'], data['manifest_json'], '2026-12-15', 'h07', 'RF', 'deployment',
                    )
                    hist_inferred = trained_daily._infer(
                        data['run'], data['manifest_json'], '2026-01-23', 'h07', 'RF', 'evaluation',
                    )

            vk_h1 = next(r for r in inferred['rows'] if r['station_id'] == 'VAM_KENH' and r['h'] == 1)
            self.assertFalse(vk_h1['own_history_missing'])
            self.assertAlmostEqual(vk_h1['persistence'], 10.10, places=2)
            self.assertGreater(inferred['live_overlay_rows'], 0)
            self.assertEqual(inferred['live_latest_date'], '2026-12-13')
            self.assertEqual(hist_inferred['live_overlay_rows'], 0)

    def test_station_page_merges_live_rows_even_in_postgres_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Path(tmp) / 'ec_live_2026_27.csv'
            with patch.dict(os.environ, {'WEBGIS_EC_LIVE_FILE': str(store)}), \
                    patch.object(trained_daily, 'today', return_value=date(2026, 12, 15)):
                live_bulletins.commit_manual([
                    {
                        'station': 'VAM_KENH',
                        'observation_date': '2026-12-13',
                        'aggregation': 'spot_07h',
                        'value_g_l': 10.10,
                    },
                ])
                with patch.object(station_page, '_use_postgres_warehouse', return_value=True), \
                        patch.object(salinity_warehouse, 'salinity_days', return_value=({'2026-12-08': (8.0, 'pg_old')}, set())):
                    chosen, held, backend = station_page._salinity_days_with_backend(
                        'VAM_KENH', False, 'at_07h', 'value_native',
                    )
        self.assertEqual(backend, 'POSTGRESQL_RLS')
        self.assertIn('2026-12-13', chosen)
        self.assertAlmostEqual(chosen['2026-12-13'][0], 10.10, places=2)
        self.assertEqual(held, set())

    def test_live_bulletin_http_endpoints_enforce_inspector_only_writes(self):
        client = TestClient(app)

        app.dependency_overrides[read_optional_user] = lambda: PUBLIC
        try:
            self.assertIn(client.get('/api/v1/workspace/station-research/live-bulletins/status').status_code, (401, 403))
            self.assertIn(client.post('/api/v1/workspace/station-research/live-bulletins/sync', json={}).status_code, (401, 403))
            self.assertIn(client.post('/api/v1/workspace/station-research/live-bulletins/preview', json={'pasted_text': 'abc'}).status_code, (401, 403))
            self.assertIn(client.post('/api/v1/workspace/station-research/live-bulletins/commit', json={'rows': []}).status_code, (401, 403))
        finally:
            app.dependency_overrides.clear()

        app.dependency_overrides[read_optional_user] = lambda: STAFF
        try:
            self.assertEqual(client.get('/api/v1/workspace/station-research/live-bulletins/status').status_code, 200)
            self.assertEqual(client.post('/api/v1/workspace/station-research/live-bulletins/sync', json={}).status_code, 403)
            self.assertEqual(client.post('/api/v1/workspace/station-research/live-bulletins/preview', json={'pasted_text': 'abc'}).status_code, 403)
            self.assertEqual(client.post('/api/v1/workspace/station-research/live-bulletins/commit', json={'rows': [{'station': 'VAM_KENH', 'observation_date': '2026-12-13', 'aggregation': 'spot_07h', 'value_g_l': 5.0}]}).status_code, 403)
        finally:
            app.dependency_overrides.clear()

        app.dependency_overrides[read_optional_user] = lambda: INSPECTOR
        try:
            with tempfile.TemporaryDirectory() as tmp:
                store = Path(tmp) / 'ec_live_2026_27.csv'
                with patch.dict(os.environ, {'WEBGIS_EC_LIVE_FILE': str(store)}), \
                        patch.object(trained_daily, 'today', return_value=date(2026, 12, 15)):
                    st_resp = client.get('/api/v1/workspace/station-research/live-bulletins/status')
                    self.assertEqual(st_resp.status_code, 200)
                    prev_resp = client.post(
                        '/api/v1/workspace/station-research/live-bulletins/preview',
                        json={'pasted_text': SAMPLE_PASTE_20261213},
                    )
                    self.assertEqual(prev_resp.status_code, 200)
                    prev_data = prev_resp.json()
                    self.assertGreater(prev_data['count'], 8)
                    commit_resp = client.post(
                        '/api/v1/workspace/station-research/live-bulletins/commit',
                        json={'rows': prev_data['rows'][:4], 'source_note': 'PDF 13/12'},
                    )
                    self.assertEqual(commit_resp.status_code, 200)
                    self.assertGreater(commit_resp.json()['added_rows'], 0)
        finally:
            app.dependency_overrides.clear()


if __name__ == '__main__':
    unittest.main()
