"""Rights, time/label isolation and real checked research artifacts. Run with unittest."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from backend.main import app
from backend.domain import publication_legacy
from backend.services import research_forecast

ROOT = Path(__file__).resolve().parents[1]
BASE = '/api/v1/workspace/station-research'


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def test_anonymous_real_quality_contains_all_stations_and_no_values(self):
        r = self.client.get(BASE + '/forecast/quality', params={'config': 'M1', 'model': 'RF', 'h': 1, 'variant': 'all'})
        self.assertEqual(r.status_code, 200, r.text[:200])
        d = r.json()
        self.assertEqual(len(d['stations']), d['counts']['catalogue'])
        self.assertTrue(d['items'])
        self.assertTrue(all('predicted_value' not in x and 'y' not in x for x in d['items']))
        self.assertTrue(all(x['feature_config'] == 'M1' and x['horizon'] == 1 for x in d['items']))
        self.assertLess(d['counts']['tested'], d['counts']['historical_coverage'])

    def test_bulletin_series_is_withheld_for_anonymous_even_when_metrics_are_public(self):
        r = self.client.get(BASE + '/forecast/series', params=dict(station_id='VAM_KENH', config='M1', model='RF', h=1, target_type='peak2'))
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()['withheld'])
        self.assertEqual(r.json()['points'], [])

    def test_catalogue_rights_metadata_agrees_with_the_public_source_policy(self):
        r = self.client.get(BASE + '/catalog')
        self.assertEqual(r.status_code, 200)
        odm = [series for s in r.json()['stations'] for series in s['series'] if series['source_dataset'] == 'odm_salinity_20261129']
        self.assertTrue(odm)
        self.assertTrue(all(series['rights_class'] == 'PUBLIC' for series in odm))

    def test_only_registered_horizons_are_accepted(self):
        r = self.client.get(BASE + '/forecast/series', params=dict(station_id='SONDOC', config='G5', model='RF', h=2))
        self.assertEqual(r.status_code, 422)

    def test_morning_splits_are_not_mixed_and_both_remain_restricted(self):
        from datetime import date
        q = research_forecast.quality(target_type='morning', config='M1', model='RF', h=1, variant='S2')
        cell = next(r for r in q['items'] if r['test_n'] > 0)
        unit = cell['station_id']
        s2 = research_forecast.series(unit, 'M1', 'RF', 1, True, 'morning', 'S2')
        self.assertEqual(len(s2['points']), cell['test_n'])
        self.assertTrue(all(date.fromisoformat(p[1]) >= date(2024, 10, 1) for p in s2['points']))
        s1 = research_forecast.series(unit, 'M1', 'RF', 1, True, 'morning', 'S1')
        self.assertTrue(all(date.fromisoformat(p[1]) <= date(2024, 5, 31) for p in s1['points']))
        public = self.client.get(BASE + '/forecast/series', params=dict(station_id=unit, config='M1', model='RF', h=1, target_type='morning', variant='S2'))
        self.assertEqual(public.status_code, 200)
        self.assertTrue(public.json()['withheld'])
        self.assertEqual(public.json()['points'], [])

    def test_restricted_future_values_and_features_are_not_returned(self):
        with tempfile.TemporaryDirectory(dir=ROOT / 'tmp') as folder:
            folder = Path(folder)
            run = folder / 'issues' / 'test123'
            run.mkdir(parents=True)
            row = dict(station_id='TEST', issue_time='2026-12-04T12:00:00+00:00', valid_date='2026-12-05', forecast_horizon=1,
                       target_type='h07', model_name='RF', feature_config='M1', forecast_status='ISSUED_RESEARCH',
                       publication_status='INTERNAL', missing_by_config={}, reasons=[], data_age=0,
                       predicted_value=1234.5, features={'y0': 999})
            content = json.dumps(dict(issue_time=row['issue_time'], counts={'issued': 1}, records=[row], segments=[])).encode()
            (run / 'issue.json').write_bytes(content)
            (folder / 'latest_issue.json').write_text(json.dumps(dict(run_id='test123', sha256=hashlib.sha256(content).hexdigest())))
            with patch.dict(os.environ, WEBGIS_FORECAST_DELIVERY_DIR=str(folder)):
                result = research_forecast.future(False)
                self.assertNotIn('predicted_value', result['records'][0])
                self.assertNotIn('features', result['records'][0])
                self.assertEqual(research_forecast.future(True)['records'][0]['predicted_value'], 1234.5)

    def test_monthly_filter_removes_nested_values_and_gate_decision(self):
        original = dict(inputs=dict(tan_chau_ec_mS_m=200), river_segments=[dict(properties=dict(ec_stops=[dict(ec_mS_m=300)]))],
                        gates=[dict(simulated_outside_ec_mS_m=100, simulated_gate_state='OPEN')], boundary_conditions=[dict(ec_mS_m=100)])
        result = publication_legacy.monthly_frame(original)
        self.assertIsNone(result['inputs']['tan_chau_ec_mS_m'])
        self.assertTrue(result['river_segments'])
        self.assertIsNone(result['river_segments'][0]['properties']['ec_mS_m'])
        self.assertEqual(result['river_segments'][0]['properties']['status'], 'WITHHELD')
        nested = publication_legacy.metadata_only(original)
        self.assertIsNone(nested['river_segments'][0]['properties']['ec_stops'][0]['ec_mS_m'])
        self.assertIsNone(result['gates'][0]['simulated_gate_state'])
        self.assertEqual(result['boundary_conditions'], [])
        self.assertEqual(original['inputs']['tan_chau_ec_mS_m'], 200)

    def test_monthly_filter_preserves_configured_thresholds(self):
        payload = {'thresholds': {'open_below_ec_ms_m': 100, 'close_at_or_above_ec_ms_m': 150}}
        self.assertEqual(publication_legacy.monthly_frame(payload)['thresholds'], payload['thresholds'])

    def test_legacy_private_paths_require_authentication(self):
        for path in ['/api/v1/workspace/experiments/anything', '/api/v1/research/monthly-estimates/export',
                     '/api/v1/workspace/artifacts/anything/predictions.csv',
                     '/api/v1/stations/MRC_VN_019805/observations?dataset_code=test']:
            self.assertIn(self.client.get(path).status_code, (401, 403), path)

    def test_serialized_inference_replays_real_saved_sample_with_scaler_and_delta(self):
        import pandas as pd
        from scripts.research.issue_research_forecast import predict_artifact
        frozen = ROOT / 'outputs/monthly_research/global_multistation_20261204'
        features = pd.read_csv(frozen / 'features_h07.csv.gz')
        sample = features[(features.station_id != 'SONDOC') & (features.issue >= '2025-10-01')].iloc[0]
        for family in ('RF', 'MLP'):
            with self.subTest(model=family):
                meta = json.loads((ROOT / f'outputs/integration_delivery_20261204/artifacts/h07__all__M4__{family}.json').read_text())
                prediction = predict_artifact(meta, sample.to_dict())
                saved = pd.read_csv(frozen / f'coverage_checkpoints/h07/all__M4__{family}.csv.gz')
                reference = saved[(saved.station_id == sample.station_id) & (saved.issue == sample.issue) & (saved.h == sample.h)]
                self.assertEqual(len(reference), 1)
                self.assertAlmostEqual(prediction, float(reference.pred.iloc[0]), places=7)
                with self.assertRaises(ValueError):
                    predict_artifact(dict(meta, replay_verified=False), sample.to_dict())


if __name__ == '__main__':
    unittest.main()
