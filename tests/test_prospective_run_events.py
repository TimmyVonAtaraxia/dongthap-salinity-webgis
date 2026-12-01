"""Wrapper RUN_EVENTS_V1 of the scheduled cycle (INC-20261201-SCHEDULER-01), on fixtures in a temp folder.

No test runs the real cycle, touches data/prospective or the scheduled task. Each test runs
scripts/prospective/run_cycle.ps1 with -Root/-Python/-CycleScript/-LogDirectory pointing at a temp folder.
"""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WRAPPER = ROOT / 'scripts/prospective/run_cycle.ps1'
sys.path.insert(0, str(ROOT))
from scripts.prospective import run_events  # noqa: E402

CHILD = r'''
import json, os, sys, time
from pathlib import Path
out = Path(sys.argv[0]).parent
mode = (out / "mode.txt").read_text().strip()
(out / "child.pid").write_text(str(os.getpid()))
def stage(name):
    path = os.environ.get("TLCN_EVENTS_PATH")
    if path:
        with open(path, "a", encoding="utf-8", newline="\n") as s:
            s.write(json.dumps({"event": "STAGE", "stage": name, "run_id": os.environ.get("TLCN_RUN_ID")}) + "\n")
            s.flush(); os.fsync(s.fileno())
stage("PY_START")
print("INFO before work", file=sys.stderr)
print("step1 Mỹ Tho")
if mode == "fail":
    sys.exit(3)
if mode == "slow":
    time.sleep(12)
print("step2")
stage("PY_END")
(out / "child.done").write_text("done")
print("SUCCESS")
'''


class WrapperFixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.child = self.dir / 'child.py'
        self.child.write_text(CHILD, encoding='utf-8')
        self.runs = self.dir / 'runs'
        self.events = self.runs / 'events.jsonl'

    def tearDown(self):
        for _ in range(20):
            try:
                self.tmp.cleanup()
                return
            except PermissionError:
                time.sleep(0.5)

    def command(self):
        return ['powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', str(WRAPPER), '-Root', str(self.dir),
                '-Python', sys.executable, '-CycleScript', str(self.child), '-LogDirectory', str(self.runs)]

    def run_wrapper(self, mode):
        (self.dir / 'mode.txt').write_text(mode)
        return subprocess.run(self.command(), capture_output=True, text=True, timeout=120)

    def start_wrapper(self, mode):
        (self.dir / 'mode.txt').write_text(mode)
        process = subprocess.Popen(self.command(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(100):
            if (self.dir / 'child.pid').exists():
                return process
            time.sleep(0.2)
        process.kill()
        self.fail('child did not start')

    def events_of(self, kind=None):
        rows = run_events.read_events(self.events)
        return [r for r in rows if kind is None or r.get('event') == kind]

    def stdout_text(self):
        return ''.join(p.read_text(encoding='utf-8') for p in self.runs.glob('*.stdout.txt'))


class WrapperTests(WrapperFixture):
    def test_success_writes_start_child_end_and_continuous_output(self):
        done = self.run_wrapper('ok')
        self.assertEqual(done.returncode, 0, done.stderr)
        start, end = self.events_of('START'), self.events_of('END')
        self.assertEqual(len(start), 1)
        self.assertEqual(start[0]['wrapper_version'], 'RUN_EVENTS_V1')
        self.assertTrue(start[0]['cycle_script_sha256'])
        self.assertEqual(len(self.events_of('CHILD_STARTED')), 1)
        self.assertEqual((end[0]['exit_code'], end[0]['status']), (0, 'COMPLETED'))
        self.assertIn('step1 Mỹ Tho', self.stdout_text())
        stages = [e['stage'] for e in self.events_of('STAGE')]
        self.assertEqual(stages, ['PY_START', 'PY_END'])
        daily = next(self.runs.glob('*.log')).read_text(encoding='utf-8-sig')
        self.assertIn('SUCCESS', daily)
        self.assertIn('INFO before work', daily)
        self.assertEqual(run_events.classify(self.events_of())[start[0]['run_id']]['status'], 'COMPLETED')

    def test_child_exit_code_is_failed_and_output_before_failure_is_kept(self):
        done = self.run_wrapper('fail')
        self.assertNotEqual(done.returncode, 0)
        end = self.events_of('END')[0]
        self.assertEqual((end['exit_code'], end['status']), (3, 'FAILED'))
        self.assertIn('step1', self.stdout_text())
        self.assertEqual(run_events.classify(self.events_of())[end['run_id']]['status'], 'FAILED')

    def test_killed_child_is_failed_with_output_kept(self):
        process = self.start_wrapper('slow')
        time.sleep(1.5)
        subprocess.run(['taskkill', '/F', '/PID', (self.dir / 'child.pid').read_text()], capture_output=True)
        process.wait(timeout=60)
        self.assertNotEqual(process.returncode, 0)
        end = self.events_of('END')[0]
        self.assertEqual(end['status'], 'FAILED')
        self.assertNotEqual(end['exit_code'], 0)
        self.assertIn('step1', self.stdout_text())
        self.assertNotIn('step2', self.stdout_text())

    def test_killed_wrapper_leaves_start_without_end_and_child_output_on_disk(self):
        process = self.start_wrapper('slow')
        time.sleep(1.5)
        subprocess.run(['taskkill', '/F', '/PID', str(process.pid)], capture_output=True)
        process.wait(timeout=30)
        for _ in range(100):  # the orphaned child finishes on its own
            if (self.dir / 'child.done').exists():
                break
            time.sleep(0.25)
        self.assertTrue((self.dir / 'child.done').exists())
        self.assertIn('step2', self.stdout_text())  # written after the wrapper died
        run_id = self.events_of('START')[0]['run_id']
        self.assertEqual(self.events_of('END'), [])
        later = datetime.now(timezone.utc) + timedelta(hours=2)
        self.assertEqual(run_events.classify(self.events_of(), later)[run_id]['status'], 'INTERRUPTED')
        self.assertEqual(run_events.classify(self.events_of())[run_id]['status'], 'RUNNING')
        # The next run reports the interrupted one.
        for name in ('child.pid', 'child.done'):
            (self.dir / name).unlink(missing_ok=True)
        self.assertEqual(self.run_wrapper('ok').returncode, 0)
        stale = self.events_of('STALE_RUN')
        self.assertEqual([s['run_id'] for s in stale], [run_id])
        self.assertEqual(stale[0]['last_stage'], 'PY_END')
        self.assertEqual(self.run_wrapper('ok').returncode, 0)
        self.assertEqual(len(self.events_of('STALE_RUN')), 1)  # reported once

    def test_dry_run_has_no_side_effects(self):
        done = subprocess.run(self.command() + ['-DryRun'], capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn('-I -u -X utf8', done.stdout)
        self.assertFalse(self.runs.exists())


class RunEventsUnitTests(unittest.TestCase):
    def test_classify_statuses(self):
        t0 = datetime(2026, 12, 2, 2, 0, tzinfo=timezone.utc)
        iso = lambda t: t.isoformat()  # noqa: E731
        events = [dict(event='START', run_id='a', at_utc=iso(t0)), dict(event='END', run_id='a', exit_code=0),
                  dict(event='START', run_id='b', at_utc=iso(t0 + timedelta(hours=8))),
                  dict(event='END', run_id='b', exit_code=1),
                  dict(event='START', run_id='c', at_utc=iso(t0 + timedelta(hours=9))),
                  dict(event='START', run_id='d', at_utc=iso(t0 + timedelta(hours=10))),
                  dict(event='STAGE', run_id='e', stage='PY_START')]
        status = {k: v['status'] for k, v in run_events.classify(events, t0 + timedelta(hours=10, minutes=5)).items()}
        self.assertEqual(status, dict(a='COMPLETED', b='FAILED', c='INTERRUPTED', d='RUNNING', e='UNKNOWN'))

    def test_cycle_stage_event_only_inside_the_wrapper(self):
        from scripts.prospective import run_daily_cycle as cycle
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'events.jsonl'
            old = {k: os.environ.pop(k, None) for k in ('TLCN_EVENTS_PATH', 'TLCN_RUN_ID')}
            try:
                cycle.run_event('LOG_VERIFIED')
                self.assertFalse(path.exists())
                os.environ.update(TLCN_EVENTS_PATH=str(path), TLCN_RUN_ID='r1')
                cycle.run_event('SCORED', scores=4)
                row = json.loads(path.read_text(encoding='utf-8'))
                self.assertEqual((row['event'], row['stage'], row['run_id'], row['scores']), ('STAGE', 'SCORED', 'r1', 4))
            finally:
                for k, v in old.items():
                    os.environ.pop(k, None)
                    if v is not None:
                        os.environ[k] = v


if __name__ == '__main__':
    unittest.main()
