import json
import csv
import hashlib
import math
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from backend.domain.gate_intake_rules import evaluate
from backend.main import app


CASES = json.loads((Path(__file__).parent / 'fixtures/gate_intake_cases.json').read_text('utf-8'))


class GateIntakeParityTests(unittest.TestCase):
    def test_p90_candidate_is_reproducible_and_not_active(self):
        root = Path(__file__).parents[1]
        candidate = json.loads((root / 'data/models/gate_alert_reference_candidate_20261114.json').read_text('utf-8'))
        source = root / candidate['alert_reference']['source']
        self.assertEqual(candidate['status'], 'CANDIDATE_NOT_ACTIVE')
        self.assertIsNone(candidate['effective_at'])
        self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(), candidate['alert_reference']['source_sha256'])
        with source.open(encoding='utf-8') as stream:
            rows = list(csv.DictReader(stream))
        values = sorted(float(row['conductivity_mS_per_m']) for row in rows
                        if row['station'] == 'MYTHO' and row['month_start'] <= '2023-12-01')
        self.assertEqual(len(values), candidate['alert_reference']['label_count'])
        self.assertEqual(values[math.ceil(.9 * len(values)) - 1], candidate['alert_reference']['p90_mS_m'])

    def test_fixture_cases_match_expected_status_and_checks(self):
        for case in CASES['cases']:
            with self.subTest(case=case['id']):
                measurement = CASES['base_measurement'] | case['measurement']
                result = evaluate(measurement, forecast_context=case['context'], now_iso=CASES['now_iso'])
                self.assertEqual(result['status'], case['expected'])
                self.assertTrue(result['requiresOperatorReview'])
                self.assertIsNone(result['actuatorCommand'])
                self.assertEqual(len(result['rule_profile_hash']), 64)
                self.assertEqual(len(result['input_hash']), 64)
                self.assertIn('SAMPLE_FRESHNESS', {item['id'] for item in result['checks']})

    def test_endpoint_is_stateless_and_limits_body(self):
        payload = dict(measurement=CASES['base_measurement'], forecast_context={}, now_iso=CASES['now_iso'])
        response = TestClient(app).post('/api/v1/gate-screening/evaluate', json=payload)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['status'], 'INSUFFICIENT_OR_EXPIRED_DATA')
        self.assertNotEqual(response.json()['evaluatedAtIso'], CASES['now_iso'])
        payload['unexpected'] = 'field'
        self.assertEqual(TestClient(app).post('/api/v1/gate-screening/evaluate', json=payload).status_code, 422)
        payload.pop('unexpected')
        payload['measurement']['measuredBy'] = 'x' * 66000
        self.assertEqual(TestClient(app).post('/api/v1/gate-screening/evaluate', json=payload).status_code, 413)

    def test_reference_station_ec_controls_vigilance_with_mytho_fallback(self):
        measurement = CASES['base_measurement'] | {'measuredAtIso': '2026-11-01T07:00:00Z'}
        high = evaluate(
            measurement,
            forecast_context={'contextKind': 'DAILY_7D_FORECAST', 'referenceStationEc': 75.0},
            now_iso=CASES['now_iso'],
        )
        self.assertEqual(high['effectiveMaxSampleAgeHours'], 2)
        self.assertEqual(high['status'], 'INSUFFICIENT_OR_EXPIRED_DATA')

        normal = evaluate(
            measurement,
            forecast_context={'contextKind': 'DAILY_7D_FORECAST', 'referenceStationEc': 40.0, 'mythoEc': 200.0},
            now_iso=CASES['now_iso'],
        )
        self.assertEqual(normal['effectiveMaxSampleAgeHours'], 6)
        self.assertEqual(normal['status'], 'ELIGIBLE_FOR_REVIEW')

        custom_p90 = evaluate(
            measurement,
            profile=evaluate(measurement, now_iso=CASES['now_iso'])['ruleProfile'] | {'p90ReferenceEcMsM': 100.0},
            forecast_context={'contextKind': 'DAILY_7D_FORECAST', 'referenceStationEc': 75.0},
            now_iso=CASES['now_iso'],
        )
        self.assertEqual(custom_p90['effectiveMaxSampleAgeHours'], 6)

    def test_daily_context_endpoint_and_evaluate_integration(self):
        client = TestClient(app)
        with_coords = client.get('/api/v1/gate-screening/daily-context?gate_code=GATE_TG_000')
        self.assertEqual(with_coords.status_code, 200)
        body = with_coords.json()
        self.assertTrue(body['available'])
        self.assertTrue(body['gateHasCoordinates'])
        self.assertEqual(body['selectionBasis'], 'NEAREST_FORECAST_STATION')
        self.assertFalse(body['hydraulicLinkVerified'])
        self.assertEqual(len(body['selectedStation']['days']), 7)
        self.assertEqual(body['forecastContext']['contextKind'], 'DAILY_7D_FORECAST')

        eval_resp = client.post(
            '/api/v1/gate-screening/evaluate',
            json={
                'measurement': CASES['base_measurement'],
                'forecast_context': body['forecastContext'],
            },
        )
        self.assertEqual(eval_resp.status_code, 200)

        no_coords = client.get('/api/v1/gate-screening/daily-context?gate_code=DT_PLIII_001')
        self.assertEqual(no_coords.status_code, 200)
        no_coords_body = no_coords.json()
        self.assertTrue(no_coords_body['available'])
        self.assertFalse(no_coords_body['gateHasCoordinates'])
        self.assertEqual(no_coords_body['selectionBasis'], 'REGIONAL_FALLBACK_NO_GATE_COORDS')

        manual = client.get('/api/v1/gate-screening/daily-context?gate_code=DT_PLIII_001&station_id=HOADINH')
        self.assertEqual(manual.status_code, 200)
        self.assertEqual(manual.json()['selectionBasis'], 'MANUAL_STATION')
        self.assertEqual(manual.json()['selectedStation']['stationId'], 'HOADINH')

        missing_station = client.get('/api/v1/gate-screening/daily-context?station_id=NO_SUCH_STATION')
        self.assertEqual(missing_station.status_code, 404)

        unpaired_coords = client.get('/api/v1/gate-screening/daily-context?lat=10.3')
        self.assertEqual(unpaired_coords.status_code, 422)


if __name__ == '__main__':
    unittest.main()
