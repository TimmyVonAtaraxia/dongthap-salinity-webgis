import importlib.util
import hashlib
import json
from datetime import date
from pathlib import Path
import unittest
from unittest.mock import patch

import pandas as pd
from fastapi.testclient import TestClient
from backend.main import app
from backend.services import calendar_forecast, station_research, trained_daily

spec = importlib.util.spec_from_file_location('calendar_runner', Path(__file__).resolve().parents[1] / 'scripts/research/predict_calendar_forecast.py')
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)


class RecursiveCalendarTests(unittest.TestCase):
    def test_stale_reference_is_bridged_and_actual_seven_day_lead_is_preserved(self):
        today = pd.Timestamp('2026-12-05')
        seen = []

        def predict(history, target):
            self.assertLess(max(history), target)
            seen.append((history, target))
            return history[max(history)] + 1

        original = {today - pd.Timedelta(days=1): 0.0}
        rows = runner.roll_forward(original, today, predict)
        self.assertEqual(len(rows), 8)  # one disclosed bridge + seven future days
        self.assertEqual(rows[-1]['valid_date'], '2026-12-12')
        self.assertEqual(rows[-1]['forecast_horizon'], 7)
        self.assertEqual(rows[-1]['recursive_step'], 8)
        self.assertIn('2026-12-05', rows[1]['synthetic_input_dates'])
        self.assertEqual(len(original), 1, 'observations must never be overwritten')

    def test_future_observations_are_not_inputs_and_zero_is_valid(self):
        today = pd.Timestamp('2026-12-05')
        rows = runner.roll_forward({today: 0.0, today + pd.Timedelta(days=1): 999}, today,
                                   lambda history, target: history[max(history)])
        self.assertEqual(len(rows), 7)
        self.assertTrue(all(row['predicted_value'] == 0 for row in rows))

    def test_old_or_empty_history_does_not_produce_forecast(self):
        today = pd.Timestamp('2026-12-05')
        self.assertEqual(runner.roll_forward({}, today, lambda *_: 0), [])
        self.assertEqual(runner.roll_forward({today - pd.Timedelta(days=2): 1}, today, lambda *_: 0), [])

    def test_invalid_prediction_is_rejected(self):
        today = pd.Timestamp('2026-12-05')
        with self.assertRaises(ValueError):
            runner.roll_forward({today: 1.0}, today, lambda *_: float('nan'))


class CalendarMapTests(unittest.TestCase):
    def test_yesterdays_candidate_is_not_relabelled_as_todays_forecast(self):
        raw = json.dumps(dict(issue_date='2026-12-04', computed_at='2026-12-04T01:00:00+00:00', records=[])).encode()
        pointer = json.dumps(dict(run_id='test123', sha256=hashlib.sha256(raw).hexdigest()))
        with patch.object(calendar_forecast, 'today', return_value=date(2026, 12, 5)), \
             patch.object(Path, 'read_text', return_value=pointer), patch.object(Path, 'read_bytes', return_value=raw):
            values, metadata = calendar_forecast.values('2026-12-12', 'h07', 'RF')
            self.assertEqual(values, {})
            self.assertEqual(metadata['status'], 'NOT_ISSUED')

    def test_candidate_checksum_mismatch_is_not_served(self):
        pointer = json.dumps(dict(run_id='test123', sha256='wrong'))
        with patch.object(Path, 'read_text', return_value=pointer), patch.object(Path, 'read_bytes', return_value=b'{}'):
            with self.assertRaises(station_research.WorkspaceError):
                calendar_forecast.read()

    def test_future_map_publication_preserves_geometry_and_shows_owner_authorized_values(self):
        info = dict(status='CANDIDATE_RECURSIVE_DAILY', actual_lead_days=7,
                    nature='recursive research', reference_dates=['2026-12-04'])
        with patch.object(calendar_forecast, 'today', return_value=date(2026, 12, 5)), \
             patch.object(trained_daily, 'values', return_value=({'VAM_KENH': 100., 'LONG_HAI': 200.}, info)):
            frame = station_research.map_frame('2026-12-12', 'at_07h', basis='delivery')
            self.assertEqual(frame['delivery_kind'], 'FUTURE_FORECAST')
            self.assertEqual(frame['forecast']['actual_lead_days'], 7)
            self.assertEqual(frame['counts']['model_stations'], 2)
            self.assertTrue(frame['strict_segments'])
            self.assertTrue(all(r['ec_mS_m'] is not None for r in frame['daily_station_observations']))
            self.assertTrue(any(p['properties']['ec_mS_m'] is not None for p in frame['strict_segments']))
            internal = station_research.map_frame('2026-12-12', 'at_07h', basis='delivery', internal=True)
            self.assertTrue(all(r['ec_mS_m'] is not None for r in internal['daily_station_observations']))

    def test_more_than_seven_days_and_invalid_calendar_date_are_rejected(self):
        client = TestClient(app)
        with patch.object(calendar_forecast, 'today', return_value=date(2026, 12, 5)):
            for day in ('2026-12-13', '2026-02-30'):
                response = client.get('/api/v1/workspace/station-research/map/frame', params={'date': day, 'basis': 'delivery'})
                self.assertEqual(response.status_code, 422)


if __name__ == '__main__':
    unittest.main()
