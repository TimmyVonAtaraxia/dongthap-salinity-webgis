"""Tests for built-in FastAPI Tiền Giang bulletin scheduler & JSONL run log."""
from __future__ import annotations

from datetime import datetime, timezone
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from backend.services import live_bulletins, scrape_scheduler


class ScrapeSchedulerTests(unittest.TestCase):
    def test_next_and_recent_vn_slots_match_09h_and_17h(self):
        # 08:30 VN = 01:30 UTC -> next is 09:00 VN (02:00 UTC), recent is yesterday 17:00 VN
        morning = datetime(2026, 12, 17, 1, 30, tzinfo=timezone.utc)
        self.assertEqual(scrape_scheduler.next_run_vn(morning).hour, 9)
        self.assertEqual(scrape_scheduler.most_recent_slot_vn(morning).day, 16)
        self.assertEqual(scrape_scheduler.most_recent_slot_vn(morning).hour, 17)

        # 12:00 VN = 05:00 UTC -> next is 17:00 VN, recent is today 09:00 VN
        noon = datetime(2026, 12, 17, 5, 0, tzinfo=timezone.utc)
        self.assertEqual(scrape_scheduler.next_run_vn(noon).hour, 17)
        self.assertEqual(scrape_scheduler.most_recent_slot_vn(noon).day, 17)
        self.assertEqual(scrape_scheduler.most_recent_slot_vn(noon).hour, 9)

        # 18:00 VN = 11:00 UTC -> next is tomorrow 09:00 VN, recent is today 17:00 VN
        evening = datetime(2026, 12, 17, 11, 0, tzinfo=timezone.utc)
        nxt = scrape_scheduler.next_run_vn(evening)
        self.assertEqual((nxt.day, nxt.hour), (18, 9))
        self.assertEqual(scrape_scheduler.most_recent_slot_vn(evening).hour, 17)

    def test_run_once_logs_success_and_error_and_catchup_logic(self):
        with tempfile.TemporaryDirectory() as tmp:
            log_file = Path(tmp) / 'scrape_runs.jsonl'
            with patch.dict(os.environ, {'WEBGIS_SCRAPE_LOG_PATH': str(log_file)}), \
                 patch.object(live_bulletins, 'status', return_value={'latest_retrieved_at_utc': None}):
                now = datetime(2026, 12, 17, 5, 0, tzinfo=timezone.utc)  # 12:00 VN
                self.assertTrue(scrape_scheduler.should_catch_up(now))

                with patch.object(live_bulletins, 'sync_tiengiang', side_effect=RuntimeError('network down')):
                    failed = scrape_scheduler.run_once('STARTUP_CATCHUP', 'scheduler')
                self.assertEqual(failed['status'], 'FAILED')
                self.assertIn('network down', failed['error'])
                self.assertTrue(scrape_scheduler.should_catch_up(now))

                with patch.object(
                    live_bulletins,
                    'sync_tiengiang',
                    return_value={'fetched_articles': 1, 'added_rows': 8, 'new_dates': ['2026-12-17'], 'errors': []},
                ):
                    ok = scrape_scheduler.run_once('SCHEDULED', 'scheduler')
                self.assertEqual(ok['status'], 'SUCCESS')
                self.assertEqual(ok['added_rows'], 8)
                runs = scrape_scheduler.read_recent_runs(limit=5)
                self.assertEqual([r['status'] for r in runs], ['SUCCESS', 'FAILED'])
                self.assertFalse(scrape_scheduler.should_catch_up(datetime.now(timezone.utc)))


if __name__ == '__main__':
    unittest.main()
