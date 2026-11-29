from datetime import datetime
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from scripts.live.collect_live import read_rows, write_rows, EC_COLUMNS
from scripts.prospective import run_daily_cycle as cycle, score_issues as scoring

ROOT = Path(__file__).resolve().parents[1]


class ProspectiveV2Tests(unittest.TestCase):
    def test_v2_protocol_frozen_without_changing_v1(self):
        path = ROOT/'data/holdout/prospective_2026_27_protocol_v2.json'
        self.assertTrue(path.exists(), 'V2 protocol not frozen')
        p = json.loads(path.read_text(encoding='utf-8'))
        self.assertEqual(p['protocol_id'], 'PROSPECTIVE_DAILY_2026_27_V2')
        self.assertEqual(p['effective_from'], '2026-12-01')
        self.assertEqual(hashlib.sha256((ROOT/'data/holdout/prospective_2026_27_protocol.json').read_bytes()).hexdigest(), p['supersedes_sha256'])
        self.assertTrue(p['change_reason'])

    def test_real_rach_muong_label_joins_first_am_and_pm(self):
        labels = scoring.v2_labels(read_rows(ROOT/'data/live/ec_live_2026_27.csv'),
                                   datetime.fromisoformat('2026-11-30T12:00:00+00:00'))
        label = labels[('RACH_MUONG', '2026-11-26')]
        self.assertEqual(label['am_ec_mS_m'], 1015.625)
        self.assertEqual(label['pm_ec_mS_m'], 1125.0)
        self.assertEqual(label['observed_ec_mS_m'], 1125.0)
        self.assertEqual(label['label_status'], 'COMPLETE')

    def test_partial_after_day_plus_three_and_late_pm_stays_partial(self):
        rows = [dict(station='RACH_MUONG',observation_date='2026-12-02',aggregation='tidal_peak_am',
                     ec_mS_m=100, retrieved_at_utc='2026-12-02T02:00:00Z',first_seen_utc='2026-12-02T02:00:00Z')]
        key = ('RACH_MUONG','2026-12-02')
        pending = scoring.v2_labels(rows,datetime.fromisoformat('2026-12-05T16:59:59+00:00'))[key]
        self.assertEqual(pending['label_status'],'PENDING')
        partial = scoring.v2_labels(rows,datetime.fromisoformat('2026-12-05T17:00:00+00:00'))[key]
        self.assertEqual(partial['label_status'],'PARTIAL')
        rows.append(dict(rows[0],aggregation='tidal_peak_pm',ec_mS_m=700,
                         retrieved_at_utc='2026-12-06T02:00:00Z',first_seen_utc='2026-12-06T02:00:00Z'))
        self.assertEqual(scoring.v2_labels(rows,datetime.fromisoformat('2026-12-07T02:00:00+00:00'))[key]['label_status'],'PARTIAL')

    def test_eligibility_uses_earlier_peak_and_excludes_partial(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);log=root/'issues.csv';live=root/'live.csv';output=root/'scores.csv'
            issue=dict(issue_id='test',protocol_id='PROSPECTIVE_DAILY_2026_27_V2',issue_date='2026-12-01',
                       issued_at_utc='2026-12-01T02:00:00Z',station='RACH_MUONG',h=1,target_date='2026-12-02',
                       status='ISSUED',ec_mS_m=100,persistence_ec_mS_m=100)
            cycle.append_issue(log,issue)
            am=dict(station='RACH_MUONG',observation_date='2026-12-02',aggregation='tidal_peak_am',ec_mS_m=100,
                    retrieved_at_utc='2026-12-01T01:00:00Z',first_seen_utc='2026-12-01T01:00:00Z')
            pm=dict(am,aggregation='tidal_peak_pm',ec_mS_m=700,
                    retrieved_at_utc='2026-12-03T02:00:00Z',first_seen_utc='2026-12-03T02:00:00Z')
            write_rows(live,[am,pm],EC_COLUMNS)
            result=scoring.score_issues(log,live,output,now_utc=datetime.fromisoformat('2026-12-06T02:00:00+00:00'))[0]
            self.assertFalse(result['eligible'])
            self.assertEqual(result['observed_ec_mS_m'],700)
            self.assertEqual(result['observed_first_seen_utc'],am['retrieved_at_utc'])
            am.update(retrieved_at_utc='2026-12-01T02:00:00Z',first_seen_utc='2026-12-01T02:00:00Z')
            write_rows(live,[am,pm],EC_COLUMNS)
            self.assertFalse(scoring.score_issues(log,live,output,now_utc=datetime.fromisoformat('2026-12-06T02:00:00+00:00'))[0]['eligible'])
            am.update(retrieved_at_utc='2026-12-02T02:00:00Z',first_seen_utc='2026-12-02T02:00:00Z')
            write_rows(live,[am,pm],EC_COLUMNS)
            self.assertTrue(scoring.score_issues(log,live,output,now_utc=datetime.fromisoformat('2026-12-06T02:00:00+00:00'))[0]['eligible'])
            write_rows(live,[am],EC_COLUMNS)
            partial=scoring.score_issues(log,live,output,now_utc=datetime.fromisoformat('2026-12-06T02:00:00+00:00'))[0]
            self.assertEqual(partial['label_status'],'PARTIAL')
            self.assertFalse(partial['eligible'])
            self.assertEqual(len(read_rows(root/'partial_scores.csv')),1)

    def test_december_issues_select_v2(self):
        self.assertEqual(cycle.protocol_path('2026-11-30').name,'prospective_2026_27_protocol.json')
        self.assertEqual(cycle.protocol_path('2026-12-01').name,'prospective_2026_27_protocol_v2.json')
        row=cycle.make_issue('RACH_MUONG',1,datetime.fromisoformat('2026-12-01T02:00:00+00:00'))
        self.assertEqual(row['protocol_id'],'PROSPECTIVE_DAILY_2026_27_V2')
        with tempfile.TemporaryDirectory() as tmp:
            log=Path(tmp)/'missed.csv'
            cycle.record_missed(log,datetime.fromisoformat('2026-12-02T02:00:00+00:00'))
            self.assertTrue(all(r['protocol_id']=='PROSPECTIVE_DAILY_2026_27_V2' for r in read_rows(log)))

    def test_verify_log_accepts_str_and_path(self):
        path=ROOT/'data/prospective/daily_issue_log.csv'
        self.assertEqual(cycle.verify_log(str(path)),cycle.verify_log(path))

    def test_missing_both_peaks_is_pending_then_partial_not_scored(self):
        key=('RACH_MUONG','2026-12-02')
        before=scoring.v2_labels([],datetime.fromisoformat('2026-12-03T02:00:00+00:00'),[key])[key]
        after=scoring.v2_labels([],datetime.fromisoformat('2026-12-06T02:00:00+00:00'),[key])[key]
        self.assertEqual(before['label_status'],'PENDING')
        self.assertEqual(after['label_status'],'PARTIAL')
        self.assertIsNone(after['observed_ec_mS_m'])

    def test_independent_peak_revisions_do_not_change_first_label(self):
        am=dict(station='RACH_MUONG',observation_date='2026-12-02',aggregation='tidal_peak_am',ec_mS_m=100,
                retrieved_at_utc='2026-12-02T01:00:00Z',first_seen_utc='2026-12-02T01:00:00Z')
        pm=dict(am,aggregation='tidal_peak_pm',ec_mS_m=200,retrieved_at_utc='2026-12-03T01:00:00Z',first_seen_utc='2026-12-03T01:00:00Z')
        revision=dict(am,ec_mS_m=999,retrieved_at_utc='2026-12-04T01:00:00Z',revised=True)
        label=scoring.v2_labels([revision,pm,am],datetime.fromisoformat('2026-12-04T02:00:00+00:00'))[('RACH_MUONG','2026-12-02')]
        self.assertEqual(label['observed_ec_mS_m'],200)
