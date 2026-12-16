"""Tests for the Self-Service Data Explorer endpoints (catalog, multi-station query, CSV BOM, 2-sheet XLSX)."""
import io
import unittest

from fastapi.testclient import TestClient
from openpyxl import load_workbook

from backend.auth.current_user import AuthenticatedUser, read_optional_user
from backend.auth.roles import Role
from backend.main import app
from backend.services import data_explorer

STAFF = AuthenticatedUser('00000000-0000-0000-0000-000000000001', 'synthetic', 'Synthetic', Role.FIELD_STAFF)
BASE = '/api/v1/workspace/station-research/data-explorer'


class DataExplorerApiTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.addCleanup(app.dependency_overrides.clear)

    def staff(self):
        app.dependency_overrides[read_optional_user] = lambda: STAFF

    def test_guest_is_denied_data_explorer_and_exports(self):
        for ep in ('catalog', 'query', 'export.csv', 'export.xlsx'):
            self.assertEqual(self.client.get(f'{BASE}/{ep}').status_code, 401, ep)

    def test_catalog_exposes_stations_presets_and_data_dictionary(self):
        self.staff()
        res = self.client.get(f'{BASE}/catalog')
        self.assertEqual(res.status_code, 200, res.text)
        data = res.json()
        self.assertGreaterEqual(len(data['stations']), 20)
        self.assertTrue(any(p['id'] == 'song_tien_key' for p in data['presets']))
        col_keys = {c['key'] for c in data['columns']}
        self.assertTrue({'bucket_date', 'station_id', 'salinity_obs_avg_g_l', 'salinity_rf_avg_g_l', 'tide_max_peak_cm', 'precip_total_mm', 'et0_total_mm'} <= col_keys)
        self.assertIn('q_kratie_m3_s', col_keys)

    def test_station_readiness_flags_match_station_research_catalog(self):
        self.staff()
        sr_res = self.client.get('/api/v1/workspace/station-research/catalog')
        de_res = self.client.get(f'{BASE}/catalog')
        self.assertEqual(sr_res.status_code, 200)
        self.assertEqual(de_res.status_code, 200)
        sr_ready = {s['station_id'] for s in sr_res.json()['stations'] if s.get('presentation_ready')}
        de_ready = {s['station_id'] for s in de_res.json()['stations'] if s.get('presentation_ready')}
        self.assertEqual(sr_ready, de_ready)
        self.assertEqual(len(de_ready), 12)
        self.assertTrue({'VAM_KENH', 'HOA_BINH', 'AN_DINH', 'LONG_HAI', 'VAM_GIONG', 'XUAN_HOA', 'HOADINH'} <= de_ready)
        self.assertNotIn('CAU_TRUONG_CHINH_TRI', de_ready)
        self.assertNotIn('SONDOC', de_ready)
        self.assertNotIn('APP_MYTHO', de_ready)

    def test_query_multi_station_filters_and_rights(self):
        # Verify internal=False service contract keeps restricted hydro columns withheld
        non_internal = data_explorer.query_dataset(False, 'VAM_KENH,VAM_GIONG', '2026-01-01', '2026-03-31', 'day', 'at_07h', 'all', 200, 0)
        self.assertEqual(non_internal['total_rows'], 180)
        self.assertIn('q_kratie_m3_s', non_internal['withheld_columns'])
        self.assertNotIn('q_kratie_m3_s', non_internal['rows'][0])

        self.staff()
        params = {'stations': 'VAM_KENH,VAM_GIONG', 'date_from': '2026-01-01', 'date_to': '2026-03-31', 'resolution': 'day', 'row_filter': 'all', 'limit': 200}
        res = self.client.get(f'{BASE}/query', params=params)
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()
        self.assertEqual(body['total_rows'], 180)  # 2 stations x 90 days
        self.assertEqual(body['withheld_columns'], [])
        self.assertIn('q_kratie_m3_s', body['rows'][0])

        # Filter observed_only and >= 4 g/L
        r_obs = self.client.get(f'{BASE}/query', params={**params, 'row_filter': 'observed_only'})
        self.assertEqual(r_obs.status_code, 200)
        self.assertTrue(all(r['salinity_obs_days'] > 0 for r in r_obs.json()['rows']))

        r_4 = self.client.get(f'{BASE}/query', params={**params, 'row_filter': 'ge_4gl'})
        self.assertEqual(r_4.status_code, 200)
        for r in r_4.json()['rows']:
            self.assertGreaterEqual(max(r['salinity_obs_max_g_l'] or -1, r['salinity_rf_max_g_l'] or -1), 4.0)

    def test_export_csv_utf8_bom_and_xlsx_two_sheets(self):
        self.staff()
        params = {'stations': 'VAM_KENH,VAM_GIONG', 'date_from': '2026-01-01', 'date_to': '2026-03-31', 'resolution': 'month'}
        r_csv = self.client.get(f'{BASE}/export.csv', params=params)
        self.assertEqual(r_csv.status_code, 200)
        self.assertTrue(r_csv.content.startswith(b'\xef\xbb\xbf'))
        lines = r_csv.content.decode('utf-8-sig').splitlines()
        self.assertEqual(len(lines), 7)  # 1 header + 2 stations x 3 months

        r_xlsx = self.client.get(f'{BASE}/export.xlsx', params=params)
        self.assertEqual(r_xlsx.status_code, 200)
        self.assertIn('spreadsheetml.sheet', r_xlsx.headers['content-type'])
        wb = load_workbook(io.BytesIO(r_xlsx.content))
        self.assertEqual(wb.sheetnames, ['Số liệu', 'Ghi chú'])
        ws1 = wb['Số liệu']
        self.assertEqual(ws1.max_row, 7)
        self.assertEqual(ws1.cell(1, 1).value, 'Ngày')
        ws2 = wb['Ghi chú']
        self.assertEqual(ws2.max_row, ws1.max_column + 1)  # one note per column in the file

    def test_default_file_has_the_five_plain_columns(self):
        self.staff()
        params = {'stations': 'VAM_KENH', 'date_from': '2026-05-01', 'date_to': '2026-05-03',
                  'columns': 'bucket_date,station_name,salinity_obs_avg_g_l,salinity_obs_time,salinity_obs_source'}
        wb = load_workbook(io.BytesIO(self.client.get(f'{BASE}/export.xlsx', params=params).content))
        self.assertEqual([c.value for c in wb['Số liệu'][1]], ['Ngày', 'Trạm', 'Độ mặn đo (g/L)', 'Giờ đo', 'Nguồn'])
        self.assertEqual(wb['Ghi chú'].max_row, 6)

    def test_export_keeps_only_requested_columns(self):
        self.staff()
        params = {'stations': 'VAM_KENH', 'date_from': '2026-01-01', 'date_to': '2026-02-28', 'resolution': 'month',
                  'columns': 'temp_avg_c,bucket_date,not_a_column'}
        header = self.client.get(f'{BASE}/export.csv', params=params).content.decode('utf-8-sig').splitlines()[0]
        self.assertEqual(header, 'Ngày,Nhiệt độ (°C)')
        wb = load_workbook(io.BytesIO(self.client.get(f'{BASE}/export.xlsx', params=params).content))
        self.assertEqual([c.value for c in wb['Số liệu'][1]], ['Ngày', 'Nhiệt độ (°C)'])


if __name__ == '__main__':
    unittest.main()
