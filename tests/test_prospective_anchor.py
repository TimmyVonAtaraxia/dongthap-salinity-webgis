import csv
import importlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

NOW = datetime(2026, 12, 1, 2, 0, tzinfo=timezone.utc)


class AnchorTests(unittest.TestCase):
    def setUp(self):
        self.cycle = importlib.import_module('scripts.prospective.run_daily_cycle')
        self.anchor = importlib.import_module('scripts.prospective.anchor_log')
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.log = self.root / 'issues.csv'
        self.live = self.root / 'live.csv'
        self.anchors = self.root / 'log_anchors.csv'
        self.live.write_text('station,observation_date,ec_mS_m\nA,2026-12-01,100\n', encoding='utf-8')
        rows = []
        for i in range(9):
            day = (datetime(2026, 12, 1) + timedelta(days=i)).date().isoformat()
            self.cycle.append_verified(self.log, dict(
                issue_id=f'P:{day}:A:1', protocol_id='P', issued_at_utc=f'{day}T02:00:00.000000Z', issue_date=day,
                station='A', h=1, target_date=day, status='ISSUED', model='persistence', ec_mS_m=100 + i,
                persistence_ec_mS_m=100 + i, ec_age_days=1), rows)

    def rows(self):
        with self.log.open(encoding='utf-8', newline='') as stream:
            return list(csv.DictReader(stream))

    def rewrite(self, rows, rehash=True):
        previous = ''
        with self.log.open('w', encoding='utf-8', newline='') as stream:
            writer = csv.DictWriter(stream, fieldnames=self.cycle.COLUMNS, lineterminator='\n')
            writer.writeheader()
            for row in rows:
                if rehash:
                    row['prev_row_sha256'] = previous
                    row['row_sha256'] = self.cycle.row_hash(row)
                    previous = row['row_sha256']
                writer.writerow(row)

    def write(self, when=NOW):
        return self.anchor.write_anchor(self.log, self.live, self.anchors, when)

    def test_truncate_tail_detected(self):
        self.write()
        self.rewrite(self.rows()[:6], rehash=False)
        self.cycle.verify_log(self.log)  # chain still valid
        with self.assertRaises(self.anchor.AnchorMismatch):
            self.anchor.verify_anchors(self.log, self.anchors)

    def test_rewrite_all_rehash_detected(self):
        self.write()
        rows = self.rows(); rows[1]['ec_mS_m'] = '999.0'
        self.rewrite(rows)
        self.cycle.verify_log(self.log)
        with self.assertRaises(self.anchor.AnchorMismatch):
            self.anchor.verify_anchors(self.log, self.anchors)

    def test_append_after_anchor_ok(self):
        self.write()
        self.cycle.append_issue(self.log, dict(issue_id='P:2026-12-20:A:1', protocol_id='P', issue_date='2026-12-20',
                                               station='A', h=1, status='ISSUED', ec_mS_m=1))
        self.assertEqual(self.anchor.verify_anchors(self.log, self.anchors), [])

    def test_anchor_chain_tamper_detected(self):
        self.write()
        self.cycle.append_issue(self.log, dict(issue_id='P:2026-12-20:A:1', protocol_id='P', issue_date='2026-12-20',
                                               station='A', h=1, status='ISSUED', ec_mS_m=1))
        self.write(NOW + timedelta(hours=1))
        text = self.anchors.read_text(encoding='utf-8').splitlines()
        parts = text[1].split(',')
        parts[2] = '8'  # log_rows of first anchor
        text[1] = ','.join(parts)
        self.anchors.write_text('\n'.join(text) + '\n', encoding='utf-8')
        with self.assertRaises(self.anchor.AnchorMismatch):
            self.anchor.verify_anchors(self.log, self.anchors)

    def test_no_duplicate_anchor(self):
        self.assertTrue(self.write())
        self.assertFalse(self.write(NOW + timedelta(hours=1)))
        self.assertEqual(len(self.anchor.read_anchors(self.anchors)), 1)

    def test_cycle_stops_on_anchor_mismatch(self):
        self.write()
        self.rewrite(self.rows()[:6], rehash=False)
        before = self.log.read_bytes()
        runs = self.root / 'runs'

        def forbidden(*args, **kwargs):
            raise AssertionError('collection or issuing must not run after anchor mismatch')

        with patch.object(self.cycle, 'LOG', self.log), patch.object(self.cycle, 'ANCHORS', self.anchors), \
                patch.object(self.cycle, 'LOCK', self.root / 'cycle.lock'), patch.object(self.cycle, 'RUNS_DIR', runs), \
                patch.object(self.cycle, 'protocol', lambda *a: {}), \
                patch.object(self.cycle, 'validate_issue_date', lambda *a: None), \
                patch.object(self.cycle, 'replay_runs', forbidden), patch.object(self.cycle, 'collect', forbidden), \
                patch.object(self.cycle, 'make_issue', forbidden):
            with self.assertRaises(self.anchor.AnchorMismatch):
                self.cycle.run_daily_cycle(NOW)
        self.assertEqual(self.log.read_bytes(), before)
        self.assertFalse((self.root / 'cycle.lock').exists())
        events = [json.loads(x)['event'] for x in (runs / 'lock_events.jsonl').read_text(encoding='utf-8').splitlines()]
        self.assertEqual(events, ['ANCHOR_MISMATCH'])


if __name__ == '__main__':
    unittest.main()


class SnapshotScriptTests(unittest.TestCase):
    def test_snapshot_script_stages_three_files_and_never_pushes(self):
        root = Path(__file__).resolve().parents[1]
        text = (root / 'scripts/prospective/commit_snapshot.ps1').read_text(encoding='utf-8')
        for name in ('data/prospective/daily_issue_log.csv', 'data/prospective/log_anchors.csv',
                     'data/live/ec_live_2026_27.csv'):
            self.assertIn(name, text)
        self.assertIn('[switch]$DryRun', text)
        self.assertIn('cycle.lock', text)
        self.assertIn('verify_anchors', text)
        self.assertNotRegex(text, r'&\s*git[^\n]*\bpush\b')
        self.assertIn("-ne 'collectData'", text)
