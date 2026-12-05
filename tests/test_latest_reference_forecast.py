"""Research input mapping and configuration selection; no issue ledger or database writes."""
from datetime import datetime, timezone
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts/research'))
import issue_research_forecast as pipeline


class LatestReferenceTests(unittest.TestCase):
    def test_zero_is_a_valid_current_observation_and_missing_drivers_allow_m1(self):
        missing = dict(M1=[], M2=['q1'], M3=['rain1'], M4=['onshore1'], M5=['onshore1'])
        self.assertEqual(pipeline.choose_config({'y0':0.0}, missing), 'M1')

    def test_without_current_observation_only_m5_can_be_used(self):
        missing = dict(M1=['y0'], M2=['y0'], M3=['y0'], M4=['y0'], M5=[])
        self.assertEqual(pipeline.choose_config({'y0':None}, missing), 'M5')
        missing['M5'] = ['rain1']
        self.assertIsNone(pipeline.choose_config({'y0':None}, missing))

    def test_registered_richest_eligible_rule_is_preserved(self):
        missing = dict(M1=[], M2=[], M3=[], M4=['research_route_and_chainage'], M5=[])
        self.assertEqual(pipeline.choose_config({'y0':2.0}, missing), 'M3')

    def test_real_spot_07h_readings_are_seen_without_becoming_peak2(self):
        captured = datetime(2026,12,4,12,16,42,tzinfo=timezone.utc)
        targets = pipeline.live_targets(captured)
        day = pipeline.pd.Timestamp('2026-12-04')
        morning = targets[(targets.target_type == 'h07') & (targets.date == day)]
        self.assertIn('VAM_KENH', set(morning.station_id))
        self.assertIn('LONG_HAI', set(morning.station_id))
        self.assertFalse(len(targets[(targets.target_type == 'peak2') & (targets.date == day)]))


if __name__ == '__main__':
    unittest.main()
