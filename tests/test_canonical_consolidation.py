"""Tests for canonical snapshot consolidation, daily gate P90 reference, and residual DIRECT_DAILY_V2 bundle."""
import hashlib
import json
import os
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from backend.main import app
from backend.services import station_research, trained_daily

ROOT = Path(__file__).resolve().parents[1]


def setUpModule():
    # data/derived/station_research_canonical is derived and git-ignored; build it from committed inputs
    from scripts.processing import build_canonical_snapshot
    build_canonical_snapshot.ensure()


class CanonicalConsolidationTests(unittest.TestCase):
    def test_canonical_registry_assets_exist_and_api_returns_metadata(self):
        reg_path = ROOT / 'config/canonical_data_registry.json'
        self.assertTrue(reg_path.is_file())
        reg = json.loads(reg_path.read_text(encoding='utf-8'))
        active = reg['active_canonical']
        self.assertEqual(active['warehouse']['version'], 'ec_unified_20261210')
        self.assertEqual(active['station_snapshot']['version'], 'STATION_RESEARCH_CANONICAL_20261210')
        for key in ('warehouse', 'station_snapshot', 'daily_model_pointer', 'openmeteo_historical_forecast_20261211', 'station_streaks', 'gate_daily_p90_reference'):
            rel = active[key]['path']
            self.assertTrue((ROOT / rel).exists(), f'Missing canonical asset {key}: {rel}')

        with TestClient(app) as client:
            resp = client.get('/api/v1/workspace/canonical-registry')
            self.assertEqual(resp.status_code, 200)
            body = resp.json()
            self.assertEqual(body['active_canonical']['warehouse']['version'], 'ec_unified_20261210')
            self.assertTrue(body['active_canonical']['daily_model_pointer'].get('active_run_id'))

    def test_canonical_snapshot_loads_unified_catalogue_while_base_snapshot_stays_locked(self):
        os.environ.pop('WEBGIS_STATION_RESEARCH_DIR', None)
        os.environ.pop('WEBGIS_STAGING_SUPPLEMENT_DIR', None)
        os.environ.pop('WEBGIS_COORDINATE_OVERLAY', None)
        snap = station_research.snapshot()
        base = station_research.base_snapshot()
        self.assertEqual(snap['manifest']['version'], 'STATION_RESEARCH_CANONICAL_20261210')
        self.assertEqual(len(snap['stations']), 143)
        self.assertEqual(len(base['stations']), 74)
        self.assertFalse(any(r.get('supplement') for rows in base['by_unit'].values() for r in rows))
        self.assertTrue(any(r.get('supplement') for r in snap['by_unit'].get('VAM_KENH', [])))
        self.assertIsNone(base['stations']['XUAN_HOA']['location'])
        self.assertEqual(snap['stations']['XUAN_HOA']['location']['coordinate_quality'], 'APPROXIMATE')

    def test_daily_gate_p90_reference_matches_warehouse_and_serves_api(self):
        ref_path = ROOT / 'data/models/gate_alert_reference_daily_20261210.json'
        self.assertTrue(ref_path.is_file())
        ref = json.loads(ref_path.read_text(encoding='utf-8'))
        csv_sha = hashlib.sha256((ROOT / 'data/derived/ec_unified_20261210/ec_unified.csv').read_bytes()).hexdigest()
        self.assertEqual(ref['source_sha256'], csv_sha)
        self.assertEqual(ref['active_default_rule_profile_p90_mS_m'], 60.42)
        self.assertEqual(ref['safety_cap_mS_m'], 125.0)
        self.assertTrue(ref['stations'])
        for st in ref['stations']:
            self.assertLessEqual(st['conservative_capped_p90_mS_m'], 125.0)
            self.assertGreater(st['n'], 0)

        with TestClient(app) as client:
            resp = client.get('/api/v1/gate-screening/reference-p90')
            self.assertEqual(resp.status_code, 200)
            data = resp.json()
            self.assertEqual(data['source_sha256'], csv_sha)
            self.assertEqual(len(data['stations']), len(ref['stations']))

    def test_served_trained_daily_bundle_is_residual_on_canonical_warehouse(self):
        bundle = trained_daily.bundle()
        self.assertIsNotNone(bundle)
        settings = bundle['manifest']['settings']
        self.assertEqual(settings.get('warehouse_version'), 'STATION_RESEARCH_CANONICAL_20261210')
        self.assertTrue(str(settings.get('target_form', '')).startswith('residual'))
        self.assertEqual(settings.get('meteo_source'), 'openmeteo_historical_forecast_20261211')
        self.assertTrue(settings.get('meteo_features'))
        for kind in ('h07', 'peak2', 'morning'):
            for family in ('RF', 'MLP'):
                vals, meta = trained_daily.reference_values('2026-01-30', '2026-01-23', kind, family)
                self.assertTrue(vals, f'Empty predictions for {kind}/{family}')
                self.assertEqual(meta['artifact_phase'], 'evaluation')
                self.assertNotIn('APP_MYTHO', vals)

    def test_monthly_forest_fast_path_matches_sklearn_within_1e6(self):
        import numpy as np
        import pandas as pd
        from backend.domain import multivariate_ec as models

        for sid in ('MYTHO', 'TANCHAU', 'MYTHUAN'):
            model, manifest = models.load_model(sid)
            cols = manifest['feature_order']
            values = {c: 0.5 for c in cols}
            df = pd.DataFrame([values], columns=cols)
            fast_preds, is_real = models._forest_tree_predictions(model, df)
            self.assertTrue(is_real)
            raw_pred = float(model.predict(df)[0])
            self.assertAlmostEqual(float(fast_preds.mean()), raw_pred, delta=1e-6)
            forest = model.steps[-1][1] if hasattr(model, 'steps') else model
            transformed = model[:-1].transform(df) if hasattr(model, 'steps') and len(model.steps) > 1 else df
            slow_preds = np.asarray([t.predict(transformed)[0] for t in forest.estimators_], dtype=float)
            self.assertLess(float(np.max(np.abs(fast_preds - slow_preds))), 1e-6)
            dist = models.ensemble_distribution(model, df, _predictions=fast_preds)
            self.assertAlmostEqual(dist['p50'], float(np.quantile(slow_preds, 0.5)), delta=1e-6)

    def test_trained_daily_future_fast_path_and_lazy_summary_match_exact(self):
        from datetime import date, timedelta
        from unittest.mock import patch

        data = trained_daily.bundle()
        issue_iso = data['future']['issue_date']
        issue_d = date.fromisoformat(issue_iso)
        target_iso = (issue_d + timedelta(days=1)).isoformat()
        with patch.object(trained_daily, 'today', return_value=issue_d):
            fast_vals, fast_meta = trained_daily.reference_values(target_iso, issue_iso, 'h07', 'RF')
        inferred = trained_daily._infer(data['run'], data['manifest_json'], issue_iso, 'h07', 'RF', 'deployment')
        gate = trained_daily._gate_table(data['run'], data['manifest_json'], 'h07', 'RF')
        slow_vals, _ = trained_daily._apply_gate([r for r in inferred['rows'] if r['h'] == 1], 1, gate)
        self.assertIn('gate', fast_meta)
        self.assertEqual(set(fast_vals), set(slow_vals))
        for sid, val in slow_vals.items():
            self.assertAlmostEqual(fast_vals[sid], val, delta=1e-6)
        self.assertEqual(fast_meta['artifact_phase'], 'deployment')

        summ = trained_daily.summary('h07', 'RF', 7)
        paired = summ['paired_test']
        self.assertIsNotNone(paired)
        comp = json.loads((ROOT / 'outputs/daily_research/canonical_20261210_evaluation/comparison_summary.json').read_text(encoding='utf-8'))
        expected = comp['canonical_residual']['kinds']['h07']['RF']['NATURAL']['D+7']['paired']
        self.assertEqual(paired['n'], expected['n'])
        self.assertEqual(paired['stations'], expected['stations'])
        self.assertAlmostEqual(paired['model_macro_MAE'], expected['model_macro_MAE'], places=4)
        self.assertAlmostEqual(paired['persistence_macro_MAE'], expected['persistence_macro_MAE'], places=4)


if __name__ == '__main__':
    unittest.main()
