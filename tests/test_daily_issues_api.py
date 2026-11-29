from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from backend.main import app
from backend.auth.current_user import AuthenticatedUser,read_optional_user
from backend.auth.roles import Role
from backend.services import daily_forecast
from scripts.prospective.run_daily_cycle import append_issue
from scripts.live.collect_live import write_rows
from scripts.prospective.score_issues import SCORE_COLUMNS


class IssueApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.client=TestClient(app);self.addCleanup(self.client.close)
        app.dependency_overrides[read_optional_user]=lambda: AuthenticatedUser('test','test','Test',Role.FIELD_STAFF)
        self.addCleanup(app.dependency_overrides.pop,read_optional_user,None)

    def test_filter_and_eligible_summary(self):
        log=self.root/'issues.csv';scores=self.root/'scores.csv'
        for i,station in enumerate(('RACH_MUONG','VAM_KENH')):
            append_issue(log,dict(issue_id=str(i),protocol_id='p',issue_date='2026-12-01',station=station,h=1,
                                 target_date='2026-12-02',issued_at_utc='2026-12-01T02:00:00Z',status='ISSUED',ec_mS_m=100))
        write_rows(scores,[dict(issue_id='0',station='RACH_MUONG',h=1,eligible=True,abs_error=10,persistence_abs_error=20,
                                observed_ec_mS_m=110),dict(issue_id='1',station='VAM_KENH',h=1,eligible=False,
                                abs_error=999,persistence_abs_error=999,observed_ec_mS_m=1099)],SCORE_COLUMNS)
        with patch.object(daily_forecast,'ISSUE_LOG',log,create=True),patch.object(daily_forecast,'ISSUE_SCORES',scores,create=True):
            rows=self.client.get('/api/v1/daily/issues',params={'station':'RACH_MUONG','from':'2026-12-01','to':'2026-12-01'})
            self.assertEqual(rows.status_code,200,rows.text)
            self.assertEqual(len(rows.json()['items']),1)
            self.assertEqual(rows.json()['items'][0]['observed_ec_mS_m'],110)
            summary=self.client.get('/api/v1/daily/prospective-summary').json()
            self.assertEqual(summary['n'],1)
            self.assertEqual(summary['mae_mS_m'],10)
            self.assertEqual(summary['persistence_mae_mS_m'],20)

    def test_issues_require_staff(self):
        app.dependency_overrides.pop(read_optional_user,None)
        self.assertEqual(self.client.get('/api/v1/daily/issues').status_code,401)

    def test_partial_label_reported_separately_from_main_summary(self):
        log=self.root/'issues.csv';scores=self.root/'scores.csv'
        append_issue(log,dict(issue_id='partial',protocol_id='PROSPECTIVE_DAILY_2026_27_V2',
                              issue_date='2026-12-01',station='RACH_MUONG',h=1,target_date='2026-12-02',
                              status='ISSUED',ec_mS_m=100))
        write_rows(scores,[dict(issue_id='partial',label_status='PARTIAL',eligible=False,
                                observed_ec_mS_m=700,abs_error=600,persistence_abs_error=600)],SCORE_COLUMNS)
        with patch.object(daily_forecast,'ISSUE_LOG',log),patch.object(daily_forecast,'ISSUE_SCORES',scores):
            summary=self.client.get('/api/v1/daily/prospective-summary').json()
            self.assertEqual(summary['n'],0)
            self.assertIsNone(summary['mae_mS_m'])
            self.assertEqual(summary['n_partial'],1)
            item=self.client.get('/api/v1/daily/issues').json()['items'][0]
            self.assertEqual(item['label_status'],'PARTIAL')
