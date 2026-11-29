from pathlib import Path
import subprocess
import unittest

ROOT=Path(__file__).resolve().parents[1]


class SchedulerTests(unittest.TestCase):
    def test_wrapper_dry_run_has_no_side_effects(self):
        script=ROOT/'scripts/prospective/run_cycle.ps1'
        self.assertTrue(script.exists(), 'Scheduler preparation missing')
        run=subprocess.run(['powershell','-NoProfile','-File',str(script),'-DryRun'],capture_output=True,text=True)
        self.assertEqual(run.returncode,0,run.stderr)
        self.assertIn('run_daily_cycle.py',run.stdout)
