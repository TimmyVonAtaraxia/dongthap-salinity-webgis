"""Sông Tiền monthly chart: 'Cực đại theo bản tin' (max_to_morning) series, RF gating, notice windows, title-year rule.

Reads the real research snapshot and data/derived/tiengiang_notice_windows_20261210 (read-only).
Reference counts (owner table, 10/12/2026): 487 rows in 2024 + 8 rows in 03/2025 on six chart stations.
"""
import unittest

from fastapi.testclient import TestClient

from backend.auth.current_user import AuthenticatedUser, read_optional_user
from backend.auth.roles import Role
from backend.main import app
from backend.services import station_page

STAFF = AuthenticatedUser('00000000-0000-0000-0000-000000000001', 'synthetic', 'Synthetic', Role.FIELD_STAFF)
from backend.services import tien_river_analysis as tien
from scripts.normalize_tiengiang_dry_bulletins_20261129 import reporting_date, stated_window

EXPECTED_2024 = {'CAU_TRUONG_CHINH_TRI': 110, 'CHOLACH': 50, 'HOADINH': 74, 'LONG_HAI': 37, 'TAN_MY_CHANH': 132, 'VAM_GIONG': 84}
# 2025 now includes the operator notices fetched 10/12/2026 (Jan-Apr 2025) besides the two 29/11 notices;
# the 17 'Vàm kênh Nguyễn Tấn Thành' days once filed under VAM_KENH belong to VAM_NGUYEN_TAN_THANH
EXPECTED_2025 = {'CAU_TRUONG_CHINH_TRI': 48, 'CHOLACH': 2, 'HOADINH': 112, 'LONG_HAI': 7, 'TAN_MY_CHANH': 98,
                 'VAM_GIONG': 112}
URL = '/api/v1/workspace/station-research/tien-analysis/monthly-trends'


def _days(payload):
    out = {}
    for st in payload['stations']:
        n = sum(m['obs_days'] for m in st['months'])
        if n and st['station_id'] in tien.DEFAULT_TREND_STATIONS:
            out[st['station_id']] = n
    return out


class BulletinMaxSeries(unittest.TestCase):
    def test_reconciles_with_reference_table(self):
        self.assertEqual(_days(tien.monthly_trends(True, '2024', 'bulletin_max')), EXPECTED_2024)
        self.assertEqual(sum(EXPECTED_2024.values()), 487)
        self.assertEqual(_days(tien.monthly_trends(True, '2025', 'bulletin_max')), EXPECTED_2025)

    def test_hoadinh_and_cholach_after_alias_mapping(self):
        data = tien.monthly_trends(True, '2024', 'bulletin_max')
        ids = {s['station_id'] for s in data['stations'] if s['has_observed']}
        self.assertTrue({'HOADINH', 'CHOLACH'} <= ids)

    def test_series_stay_separate(self):
        # max_to_morning never leaks into the 07h or tidal-peak series
        for stat in ('at_07h', 'daily_max'):
            days, _ = station_page._salinity_days('HOADINH', True, stat, 'value_native')
            self.assertFalse(any(ds in tien.NOTICE_DATASETS for _, ds in days.values()))
        days, _ = station_page._salinity_days('HOADINH', True, 'bulletin_max', 'value_native')
        self.assertTrue(days)
        self.assertLessEqual({ds for _, ds in days.values()}, set(tien.NOTICE_DATASETS))

    def test_no_rf_for_bulletin_max(self):
        data = tien.monthly_trends(True, '2024', 'bulletin_max')
        self.assertEqual(data['rf_status']['status'], 'NOT_TRAINED')
        self.assertFalse(any(m['rf_days'] for s in data['stations'] for m in s['months']))
        self.assertEqual(tien.monthly_trends(True, '2025', 'at_07h')['rf_status']['target'], 'h07')
        self.assertEqual(tien.monthly_trends(True, '2025', 'daily_max')['rf_status']['target'], 'peak2')

    def test_month_label_and_provenance(self):
        data = tien.monthly_trends(True, '2024', 'bulletin_max')
        self.assertEqual(data['month_aggregate_label'], 'Cực đại lớn nhất ghi nhận trong tháng')
        hoadinh = next(s for s in data['stations'] if s['station_id'] == 'HOADINH')
        jan = hoadinh['months'][0]
        self.assertEqual(jan['obs_max_window_status'], 'VERIFIED')
        self.assertIn('12:00', jan['obs_max_window'])
        mar = hoadinh['months'][2]
        self.assertEqual(mar['obs_max_window_status'], 'UNVERIFIED')
        self.assertIn('Khoảng đo chưa xác minh', mar['obs_max_window'])
        self.assertIn('Thông báo mặn', mar['obs_max_source'])

    def test_two_peak_max_includes_notice_max(self):
        # owner decision 11/12/2026: the menu has 07h and two-peak max; the notices' max sits inside the two-peak max
        self.assertEqual([s['id'] for s in tien.monthly_trends(True, '2024', 'daily_max')['available_statistics']], ['at_07h', 'daily_max'])
        notices, _ = station_page._salinity_days('HOADINH', True, 'bulletin_max', 'value_native')
        peaks, _ = station_page._salinity_days('HOADINH', True, 'daily_max', 'value_native')
        merged, _ = tien._trend_days('HOADINH', True, 'daily_max')
        self.assertEqual(set(merged), set(notices) | set(peaks))
        for day, (value, _) in merged.items():
            self.assertEqual(value, max(v[0] for v in (notices.get(day), peaks.get(day)) if v))
        hoadinh_2024 = next(s for s in tien.monthly_trends(True, '2024', 'daily_max')['stations'] if s['station_id'] == 'HOADINH')
        self.assertEqual(sum(m['obs_days'] for m in hoadinh_2024['months']), EXPECTED_2024['HOADINH'])

    def test_api_accepts_bulletin_max(self):
        client = TestClient(app)
        self.addCleanup(client.close)
        self.addCleanup(app.dependency_overrides.clear)
        self.assertEqual(client.get(URL, params={'year': '2024', 'statistic': 'bulletin_max'}).status_code, 401)
        app.dependency_overrides[read_optional_user] = lambda: STAFF
        self.assertEqual(client.get(URL, params={'year': '2024', 'statistic': 'bulletin_max'}).status_code, 200)
        self.assertEqual(client.get(URL, params={'statistic': 'nope'}).status_code, 422)


class TitleYearRule(unittest.TestCase):
    def test_body_window_overrides_title_year(self):
        text = 'THÔNG BÁO Tình hình mặn khu vực tỉnh Tiền Giang (Từ 12 giờ ngày 04/03/2025 đến 12 giờ ngày 05/03/2025)'
        win = stated_window(text)
        self.assertEqual(win['kind'], 'WINDOW_STATED')
        self.assertEqual((win['start_date'], win['end_date']), ('2025-03-04', '2025-03-05'))
        self.assertEqual(reporting_date('2024-03-05', win), ('2025-03-05', 'DATE_FROM_BODY_NOT_TITLE'))

    def test_end_only_and_not_stated(self):
        win = stated_window('THÔNG BÁO SỐ 71 Tình hình mặn khu vực tỉnh Tiền Giang đến sáng ngày 01/3/2024 Stt')
        self.assertEqual((win['kind'], win['end_date']), ('END_ONLY', '2024-03-01'))
        self.assertEqual(reporting_date('2024-03-01', win), ('2024-03-01', ''))
        none = stated_window('Bài viết không tồn tại')
        self.assertEqual(none['kind'], 'NOT_STATED')
        self.assertEqual(reporting_date('2020-02-27', none), ('2020-02-27', ''))


if __name__ == '__main__':
    unittest.main()
