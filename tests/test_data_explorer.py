"""Tests for the Self-Service Data Explorer endpoints (catalog, multi-station query, CSV BOM, 2-sheet XLSX)."""
import io
import unittest

from fastapi.testclient import TestClient
from openpyxl import load_workbook

from backend.auth.current_user import AuthenticatedUser, read_optional_user
from backend.auth.roles import Role
from backend.main import app

STAFF = AuthenticatedUser('00000000-0000-0000-0000-000000000001', 'synthetic', 'Synthetic', Role.FIELD_STAFF)
BASE = '/api/v1/workspace/station-research/data-explorer'


class DataExplorerApiTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.addCleanup(app.dependency_overrides.clear)

    def test_catalog_exposes_stations_presets_and_data_dictionary(self):
        res = self.client.get(f'{BASE}/catalog')
        self.assertEqual(res.status_code, 200, res.text)
        data = res.json()
        self.assertGreaterEqual(len(data['stations']), 20)
        self.assertTrue(any(p['id'] == 'song_tien_key' for p in data['presets']))
        col_keys = {c['key'] for c in data['columns']}
        self.assertTrue({'bucket_date', 'station_id', 'salinity_obs_avg_g_l', 'salinity_rf_avg_g_l', 'tide_max_peak_cm', 'precip_total_mm', 'et0_total_mm'} <= col_keys)
        self.assertNotIn('q_kratie_m3_s', col_keys)
        self.assertIn('q_kratie_m3_s', data['withheld_columns'])

    def test_query_multi_station_filters_and_rights(self):
        params = {'stations': 'VAM_KENH,VAM_GIONG', 'date_from': '2026-01-01', 'date_to': '2026-03-31', 'resolution': 'day', 'row_filter': 'all', 'limit': 200}
        res = self.client.get(f'{BASE}/query', params=params)
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()
        self.assertEqual(body['total_rows'], 180)  # 2 stations x 90 days
        self.assertIn('q_kratie_m3_s', body['withheld_columns'])
        self.assertNotIn('q_kratie_m3_s', body['rows'][0])

        # Filter observed_only and >= 4 g/L
        r_obs = self.client.get(f'{BASE}/query', params={**params, 'row_filter': 'observed_only'})
        self.assertEqual(r_obs.status_code, 200)
        self.assertTrue(all(r['salinity_obs_days'] > 0 for r in r_obs.json()['rows']))

        r_4 = self.client.get(f'{BASE}/query', params={**params, 'row_filter': 'ge_4gl'})
        self.assertEqual(r_4.status_code, 200)
        for r in r_4.json()['rows']:
            self.assertGreaterEqual(max(r['salinity_obs_max_g_l'] or -1, r['salinity_rf_max_g_l'] or -1), 4.0)

        # Staff receives restricted MRC hydro columns
        app.dependency_overrides[read_optional_user] = lambda: STAFF
        r_staff = self.client.get(f'{BASE}/query', params={**params, 'resolution': 'month'})
        self.assertEqual(r_staff.status_code, 200)
        self.assertEqual(r_staff.json()['withheld_columns'], [])
        self.assertIn('q_kratie_m3_s', r_staff.json()['rows'][0])

    def test_export_csv_utf8_bom_and_xlsx_two_sheets(self):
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
        self.assertEqual(wb.sheetnames, ['Du_lieu_sach', 'Tu_dien_va_nguon'])
        ws1 = wb['Du_lieu_sach']
        self.assertEqual(ws1.max_row, 7)
        self.assertEqual(ws1.cell(1, 1).value, 'bucket_date')
        ws2 = wb['Tu_dien_va_nguon']
        self.assertGreater(ws2.max_row, 15)


if __name__ == '__main__':
    unittest.main()
