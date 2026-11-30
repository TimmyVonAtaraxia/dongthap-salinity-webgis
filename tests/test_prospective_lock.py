import importlib
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

NOW = datetime(2026, 12, 1, 2, 0, tzinfo=timezone.utc)


def events(runs):
    path = Path(runs) / 'lock_events.jsonl'
    return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()] if path.exists() else []


class LockTests(unittest.TestCase):
    def setUp(self):
        self.mod = importlib.import_module('scripts.prospective.run_daily_cycle')
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.lock = self.root / 'cycle.lock'
        self.runs = self.root / 'runs'

    def write_lock(self, acquired):
        self.lock.write_text(json.dumps({'acquired_at_utc': acquired.isoformat().replace('+00:00', 'Z'), 'pid': 1}),
                             encoding='utf-8')

    def test_stale_lock_recovered_and_logged(self):
        self.write_lock(NOW - timedelta(hours=3))
        old = self.lock.read_text(encoding='utf-8')
        self.mod.acquire_lock(self.lock, NOW, self.runs)
        self.assertTrue(self.lock.exists())
        self.assertEqual(json.loads(self.lock.read_text(encoding='utf-8'))['pid'], os.getpid())
        moved = list((self.runs / 'stale_locks').glob('cycle.lock.*'))
        self.assertEqual(len(moved), 1)
        self.assertEqual(moved[0].read_text(encoding='utf-8'), old)
        self.assertEqual([e['event'] for e in events(self.runs)], ['STALE_LOCK_RECOVERED'])

    def test_fresh_lock_held(self):
        self.write_lock(NOW - timedelta(minutes=10))
        before = self.lock.read_bytes()
        with self.assertRaises(self.mod.CycleLocked):
            self.mod.acquire_lock(self.lock, NOW, self.runs)
        self.assertEqual(self.lock.read_bytes(), before)
        self.assertFalse((self.runs / 'stale_locks').exists())
        self.assertEqual([e['event'] for e in events(self.runs)], ['LOCK_HELD'])

    def test_corrupt_lock_uses_mtime(self):
        self.lock.write_text('', encoding='utf-8')
        old = (NOW - timedelta(hours=3)).timestamp()
        os.utime(self.lock, (old, old))
        self.mod.acquire_lock(self.lock, NOW, self.runs)
        self.assertEqual(len(list((self.runs / 'stale_locks').glob('cycle.lock.*'))), 1)
        self.assertEqual(events(self.runs)[0]['event'], 'STALE_LOCK_RECOVERED')

    def test_lock_released_after_cycle(self):
        def body(now):
            self.assertTrue(self.lock.exists())
            raise RuntimeError('body failed')
        with patch.object(self.mod, 'LOCK', self.lock), patch.object(self.mod, 'RUNS_DIR', self.runs), \
                patch.object(self.mod, 'protocol', lambda *a: {}), \
                patch.object(self.mod, 'validate_issue_date', lambda *a: None), \
                patch.object(self.mod, 'cycle_body', body):
            with self.assertRaises(RuntimeError):
                self.mod.run_daily_cycle(NOW)
            self.assertFalse(self.lock.exists())
            with patch.object(self.mod, 'cycle_body', lambda now: {'ok': True}):
                self.assertEqual(self.mod.run_daily_cycle(NOW), {'ok': True})
            self.assertFalse(self.lock.exists())


if __name__ == '__main__':
    unittest.main()
