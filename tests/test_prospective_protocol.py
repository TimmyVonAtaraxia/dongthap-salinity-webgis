import hashlib
import json
from pathlib import Path
import unittest

ROOT=Path(__file__).resolve().parents[1]


class ProtocolTests(unittest.TestCase):
    def test_protocol_complete_and_artifacts_match(self):
        path=ROOT/'data/holdout/prospective_2026_27_protocol.json'
        self.assertTrue(path.exists(), 'Protocol has not been frozen')
        p=json.loads(path.read_text(encoding='utf-8'))
        required={'protocol_id','frozen_at_utc','season','stations','horizons','registry_path','registry_sha256',
                  'model_sha256','serving_rule','label','eligible_if','metrics','baseline','interim_reports',
                  'final_report','no_mid_season_change'}
        self.assertTrue(required <= p.keys())
        registry=ROOT/p['registry_path']
        self.assertEqual(hashlib.sha256(registry.read_bytes()).hexdigest(),p['registry_sha256'])
        for station,e in json.loads(registry.read_text())['models'].items():
            self.assertEqual(hashlib.sha256((ROOT/e['model_path']).read_bytes()).hexdigest(),p['model_sha256'][station])
