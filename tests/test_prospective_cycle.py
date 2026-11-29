import importlib
from datetime import datetime, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts.live.collect_live import write_rows, EC_COLUMNS, read_rows

def at(day): return datetime.fromisoformat(day+'T02:00:00+00:00')


class CycleTests(unittest.TestCase):
    def setUp(self):
        self.mod=importlib.import_module('scripts.prospective.run_daily_cycle')
        self.score=importlib.import_module('scripts.prospective.score_issues')
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.log=self.root/'issues.csv'

    def issue(self, day='2026-12-01', status='ISSUED'):
        return dict(issue_id=day,protocol_id='PROSPECTIVE_DAILY_2026_27_V1',issued_at_utc=at(day).isoformat(),
                    issue_date=day,station='RACH_MUONG',h=1,target_date='2026-12-02',status=status,model='persistence',
                    ec_mS_m=100,persistence_ec_mS_m=100,ec_age_days=1)

    def test_hash_chain(self):
        self.mod.append_issue(self.log,self.issue())
        self.mod.append_issue(self.log,self.issue('2026-12-02'))
        self.mod.verify_log(self.log)
        self.log.write_text(self.log.read_text().replace(',100,',',999,',1))
        with self.assertRaisesRegex(ValueError,'hash'): self.mod.verify_log(self.log)

    def test_no_backfill(self):
        with self.assertRaises(ValueError): self.mod.validate_issue_date('2026-12-01',at('2026-12-02'))

    def test_missed_issue_logged(self):
        self.mod.append_issue(self.log,self.issue())
        self.mod.record_missed(self.log,at('2026-12-03'))
        rows=read_rows(self.log)
        self.assertTrue(any(r['issue_date']=='2026-12-02' and r['status']=='MISSED_ISSUE' for r in rows))
        self.assertFalse(any(r['issue_date']=='2026-12-02' and r['status']=='ISSUED' for r in rows))

    def test_eligibility(self):
        self.mod.append_issue(self.log,self.issue())
        live=self.root/'live.csv'
        write_rows(live,[dict(station='RACH_MUONG',observation_date='2026-12-02',aggregation='tidal_peak_am',
                             ec_mS_m=700,first_seen_utc='2026-12-01T01:00:00Z',retrieved_at_utc='2026-12-01T01:00:00Z',revised=False)],EC_COLUMNS)
        scores=self.score.score_issues(self.log,live,self.root/'scores.csv')
        self.assertFalse(scores[0]['eligible'])
        # Later revision cannot replace the first observed value.
        write_rows(live,read_rows(live)+[dict(station='RACH_MUONG',observation_date='2026-12-02',aggregation='tidal_peak_am',
                             ec_mS_m=900,first_seen_utc='2026-12-01T01:00:00Z',retrieved_at_utc='2026-12-03T01:00:00Z',revised=True)],EC_COLUMNS)
        self.assertEqual(self.score.score_issues(self.log,live,self.root/'scores.csv')[0]['observed_ec_mS_m'],700)

    def test_preseason_issue_excluded_even_for_in_season_target(self):
        self.mod.append_issue(self.log,self.issue('2026-11-29'))
        live=self.root/'live.csv'
        write_rows(live,[dict(station='RACH_MUONG',observation_date='2026-12-02',aggregation='tidal_peak_am',
                    ec_mS_m=700,first_seen_utc='2026-12-03T01:00:00Z',retrieved_at_utc='2026-12-03T01:00:00Z',revised=False)],EC_COLUMNS)
        self.assertFalse(self.score.score_issues(self.log,live,self.root/'scores.csv')[0]['eligible'])

    def test_missed_scan_reads_log_once_and_stops_at_season_end(self):
        self.mod.append_issue(self.log,self.issue())
        with patch.object(self.mod,'verify_log',wraps=self.mod.verify_log) as verify:
            self.mod.record_missed(self.log,at('2027-06-02'))
        self.assertLessEqual(verify.call_count,2)
        self.assertFalse(any(r['issue_date']>'2027-05-31' for r in read_rows(self.log)))

    def test_stale_rejected(self):
        from fastapi import HTTPException
        with patch.object(self.mod.daily_forecast,'predict',side_effect=HTTPException(422,'EC công bố gần nhất đã cũ 174 ngày')):
            row=self.mod.make_issue('RACH_MUONG',1,at('2026-12-01'))
        self.assertEqual(row['status'],'REJECTED_STALE')

    def test_idempotent_same_day(self):
        self.assertTrue(self.mod.append_issue(self.log,self.issue()))
        self.assertFalse(self.mod.append_issue(self.log,self.issue()))
        self.assertEqual(len(read_rows(self.log)),1)

    def test_issue_uses_only_seen_data(self):
        mod=importlib.import_module('scripts.live.features')
        live=self.root/'live';live.mkdir()
        write_rows(live/'ec_live_2026_27.csv',[
            dict(station='RACH_MUONG',observation_date='2026-11-30',aggregation='tidal_peak_am',ec_mS_m=100,
                 first_seen_utc='2026-12-01T01:00:00Z',retrieved_at_utc='2026-12-01T01:00:00Z'),
            dict(station='RACH_MUONG',observation_date='2026-12-01',aggregation='tidal_peak_am',ec_mS_m=900,
                 first_seen_utc='2026-12-02T01:00:00Z',retrieved_at_utc='2026-12-02T01:00:00Z')],EC_COLUMNS)
        with patch.object(mod,'LIVE',live):
            from backend.domain.daily_ec import build_features
            result=build_features('RACH_MUONG','2026-12-01',1,'v2',as_of_utc=at('2026-12-01'))
        self.assertEqual(result['ec_last_published'],100)
        self.assertEqual(result['ec_age_days'],1)

    def test_tan_chau_manual_series_selected_over_later_telemetry(self):
        mod=importlib.import_module('scripts.live.features')
        live=self.root/'live';folder=live/'mrc/run';folder.mkdir(parents=True)
        write_rows(folder/'features.csv',[
            dict(station='TAN_CHAU',variable='level_m',date_local='2026-11-30',value=1,series_label='Manual',
                 series_id='manual',source_id='mrc',source_file='raw/manual.json',retrieved_at_utc='2026-12-01T00:00:00Z'),
            dict(station='TAN_CHAU',variable='level_m',date_local='2026-11-30',value=9,series_label='Telemetry',
                 series_id='telemetry',source_id='mrc',source_file='raw/telemetry.json',retrieved_at_utc='2026-12-01T01:00:00Z')],
            ['station','variable','date_local','value','series_label','series_id','source_id','source_file','retrieved_at_utc'])
        with patch.object(mod,'LIVE',live):
            result,sources=mod.build_live_features('RACH_MUONG','2026-12-01',1,at('2026-12-01'))
        self.assertEqual(result['tanchau_wl_t1'],1)
        self.assertEqual(sources['tanchau_wl_t1']['series_id'],'manual')
