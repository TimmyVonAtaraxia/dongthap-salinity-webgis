import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend.services import gate_review

GATE = {'gate_id': 'G1', 'lat': 10.3, 'lon': 106.5, 'placeholder': False, 'proposed_decision': 'APPROVE_VERIFIED'}
BAD = {'gate_id': 'G2', 'lat': 10.36, 'lon': 106.37, 'placeholder': True, 'proposed_decision': 'REJECT_LOCATION'}
ROW = {'current_status': 'A', 'current_lat': '10.3', 'current_lon': '106.5', 'proposed_lat': '10.3',
       'proposed_lon': '106.5', 'proposed_decision': 'APPROVE_VERIFIED', 'evidence_id': 'R1'}
HEADER = 'gate_id,current_status,current_lat,current_lon,proposed_lat,proposed_lon,proposed_decision,evidence_id,owner_decision,owner_note'


class GateReviewTests(unittest.TestCase):
    def package(self, decisions=None):
        folder = Path(tempfile.mkdtemp())
        body = json.dumps({'package': 'p', 'gates': [GATE, BAD]}).encode()
        (folder / 'gates.json').write_bytes(body)
        (folder / 'manifest.json').write_text(json.dumps({'sha256': hashlib.sha256(body).hexdigest()}))
        if decisions:
            (folder / 'owner_decisions.json').write_text(json.dumps({'gates': decisions}))
        return patch.dict(os.environ, {'WEBGIS_GATE_REVIEW_DIR': str(folder)})

    def test_score_proposal_does_not_turn_a_gate_green_or_red(self):
        with self.package():
            result = gate_review.catalogue()
        self.assertEqual(result['counts'], {'VERIFIED': 0, 'REVIEW': 2, 'REJECTED': 0})
        shown = {g['gate_id']: g['show_by_default'] for g in result['gates']}
        self.assertEqual(shown, {'G1': True, 'G2': False})

    def test_owner_approval_applies_the_proposal(self):
        with self.package({'G1': {'owner_decision': 'APPROVE'}, 'G2': {'owner_decision': 'APPROVE'}}):
            result = gate_review.catalogue()
        # approving a coordinate rejection does not reject the structure
        self.assertEqual(result['counts'], {'VERIFIED': 1, 'REVIEW': 1, 'REJECTED': 0})
        bad = next(g for g in result['gates'] if g['gate_id'] == 'G2')
        self.assertTrue(bad['location_rejected'])
        self.assertFalse(bad['show_by_default'])

    def test_unconfirmed_publication_hides_position_from_visitors_only(self):
        with patch.dict(GATE, {'publication': 'UNCONFIRMED'}):
            with self.package():
                public, staff = gate_review.catalogue(), gate_review.catalogue(internal=True)
        self.assertIsNone(public['gates'][0]['lat'])
        self.assertFalse(public['gates'][0]['show_by_default'])
        self.assertEqual(staff['gates'][0]['lat'], 10.3)

    def check(self, line):
        return gate_review.check_decision_file('﻿' + HEADER + '\n' + line, {'rows': {'G1': ROW}})

    def test_decision_file_accepts_excel_number_rewrite(self):
        accepted, errors = self.check('G1,A,10.300000,106.5,10.3,106.5,APPROVE_VERIFIED,R1,approve,ok')
        self.assertEqual(errors, [])
        self.assertEqual(accepted['G1']['owner_decision'], 'APPROVE')

    def test_decision_file_rejects_changed_data_unknown_code_and_unknown_value(self):
        for line in ('G1,A,10.4,106.5,10.3,106.5,APPROVE_VERIFIED,R1,APPROVE,',
                     'G9,A,10.3,106.5,10.3,106.5,APPROVE_VERIFIED,R1,APPROVE,',
                     'G1,A,10.3,106.5,10.3,106.5,APPROVE_VERIFIED,R1,YES,'):
            accepted, errors = self.check(line)
            self.assertEqual(accepted, {})
            self.assertEqual(len(errors), 1)

    def test_tampered_package_is_refused(self):
        with self.package():
            (Path(os.environ['WEBGIS_GATE_REVIEW_DIR']) / 'gates.json').write_text('{}')
            with self.assertRaises(gate_review.WorkspaceError):
                gate_review.catalogue()


if __name__ == '__main__':
    unittest.main()
