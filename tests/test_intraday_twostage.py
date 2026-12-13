from datetime import timedelta
import json
import math
from pathlib import Path
import unittest

from fastapi.testclient import TestClient

from backend.main import app
from backend.services import intraday_forecast, trained_daily

ROOT = Path(__file__).resolve().parents[1]


class IntradayTwoStageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)

    def test_qa_report_flags(self):
        qa_path = ROOT / 'outputs/daily_research/intraday_twostage_20261212/qa_report.json'
        qa = json.loads(qa_path.read_text(encoding='utf-8'))
        self.assertEqual(
            qa['qa_flag_counts'],
            {'OK': 12040, 'DUPLICATE_CONFLICT': 72, 'SUSPECT_SPIKE': 4, 'COPY_PASTE_ERROR': 4},
        )
        dup_pairs = {(r['station_id'], r['day']) for r in qa['duplicate_conflict_days']}
        self.assertTrue(
            {
                ('HOA_BINH', '2020-02-28'),
                ('HOA_BINH', '2023-03-16'),
                ('VAM_KENH', '2023-03-16'),
            }.issubset(dup_pairs)
        )
        self.assertTrue(
            any('VAM_KENH 2020-03-25 01:00:00..2020-03-25 07:00:00' in evt for evt in qa['copy_paste_events'])
        )
        spikes = {(r['station_id'], r['datetime']) for r in qa['suspect_spikes']}
        self.assertTrue(
            {
                ('HOA_BINH', '2020-06-20 11:00:00'),
                ('VAM_KENH', '2021-01-06 11:00:00'),
            }.issubset(spikes)
        )

    def test_direct_and_interpolated_curves(self):
        today_iso = trained_daily.today().isoformat()
        vk = intraday_forecast.intraday_curve('VAM_KENH')
        self.assertEqual(vk['status'], 'AVAILABLE')
        self.assertEqual(vk['mode'], 'DIRECT_TRAINED')
        self.assertEqual(vk['peak_source'], 'DIRECT_DAILY_V2_PEAK2')
        self.assertEqual(vk['today'], today_iso)
        self.assertEqual(vk['target_day'], today_iso)
        self.assertEqual(vk['horizon'], 0)
        self.assertEqual(len(vk['available_days']), 8)
        self.assertEqual(vk['available_days'][-1], (trained_daily.today() + timedelta(days=7)).isoformat())
        self.assertEqual(len(vk['points']), 12)
        for p in vk['points']:
            self.assertGreaterEqual(p['salinity_g_L'], 0.0)
            self.assertLessEqual(p['salinity_g_L'], vk['stage1_peak_g_L'] + 1e-6)
        v23 = vk['validation_2023']
        for key in ('oracle_saline_mae_g_L', 'end_to_end_d1_mae_g_L', 'loso_hoabinh_mae_g_L'):
            self.assertIsInstance(v23[key], float)
            self.assertTrue(math.isfinite(v23[key]))

        for sid in ('HOA_BINH', 'AN_DINH'):
            res = intraday_forecast.intraday_curve(sid)
            self.assertEqual(res['status'], 'AVAILABLE')
            self.assertEqual(res['mode'], 'DIRECT_TRAINED')
            self.assertEqual(res['peak_source'], 'INTERPOLATED_DAILY_PEAK2')
            self.assertEqual(res['freshwater_hours'], [p['hour'] for p in res['points'] if p['salinity_g_L'] < 1.0])

        lh = intraday_forecast.intraday_curve('LONG_HAI')
        self.assertEqual(lh['status'], 'AVAILABLE')
        self.assertEqual(lh['mode'], 'CHAINAGE_INTERPOLATED')
        self.assertEqual(lh['label'], 'Dự báo sóng 2h (nội suy tuyến)')

        sd = intraday_forecast.intraday_curve('SONDOC')
        self.assertEqual(sd['status'], 'NOT_SUPPORTED')

    def test_http_endpoint(self):
        ok = self.client.get('/api/v1/workspace/station-research/stations/VAM_KENH/intraday-forecast')
        self.assertEqual(ok.status_code, 200)
        body = ok.json()
        self.assertEqual(body['status'], 'AVAILABLE')
        self.assertEqual(len(body['points']), 12)

        day7 = (trained_daily.today() + timedelta(days=7)).isoformat()
        ok7 = self.client.get(f'/api/v1/workspace/station-research/stations/VAM_KENH/intraday-forecast?day={day7}')
        self.assertEqual(ok7.status_code, 200)
        body7 = ok7.json()
        self.assertEqual(body7['horizon'], 7)
        self.assertEqual(len(body7['points']), 12)

        bad_day = self.client.get('/api/v1/workspace/station-research/stations/VAM_KENH/intraday-forecast?day=2099-01-01')
        self.assertEqual(bad_day.status_code, 422)


if __name__ == '__main__':
    unittest.main()
