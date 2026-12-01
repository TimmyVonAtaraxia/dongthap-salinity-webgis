from pathlib import Path
import subprocess
import unittest

ROOT=Path(__file__).resolve().parents[1]


class SchedulerTests(unittest.TestCase):
    def test_native_info_stderr_does_not_abort_success(self):
        import sys,tempfile
        helper=ROOT/'scripts/prospective/invoke_logged_process.ps1'
        self.assertTrue(helper.exists(), 'Native stderr-safe process helper missing')
        with tempfile.TemporaryDirectory() as tmp:
            log=Path(tmp)/'run.log'
            fixture=Path(tmp)/'child.py'
            fixture.write_text('import sys\nprint("INFO",file=sys.stderr)\nprint("SUCCESS")\n')
            command=f"$ErrorActionPreference='Stop'; . '{helper}'; Invoke-LoggedProcess -Executable '{sys.executable}' -Arguments '\"{fixture}\"' -LogPath '{log}'"
            run=subprocess.run(['powershell','-NoProfile','-Command',command],capture_output=True,text=True)
            self.assertEqual(run.returncode,0,run.stderr)
            self.assertIn('SUCCESS',log.read_text(encoding='utf-8-sig'))
            self.assertIn('INFO',log.read_text(encoding='utf-8-sig'))
    def test_wrapper_dry_run_has_no_side_effects(self):
        script=ROOT/'scripts/prospective/run_cycle.ps1'
        self.assertTrue(script.exists(), 'Scheduler preparation missing')
        run=subprocess.run(['powershell','-NoProfile','-File',str(script),'-DryRun'],capture_output=True,text=True)
        self.assertEqual(run.returncode,0,run.stderr)
        self.assertIn('run_daily_cycle.py',run.stdout)
    def test_register_script_declares_catch_up(self):
        text=(ROOT/'scripts/prospective/register_task.ps1').read_text(encoding='utf-8')
        self.assertIn('-StartWhenAvailable',text)
        self.assertRegex(text,r'-ExecutionTimeLimit\s*\(New-TimeSpan\s+-Hours\s+1\)')
        self.assertIn('Set-ScheduledTask',text)
        self.assertIn('Get-ScheduledTask',text)
        self.assertNotIn('Unregister-ScheduledTask',text)
        self.assertIn('SupportsShouldProcess',text)
        self.assertIn('-LogonType Interactive',text)
    def test_register_script_keeps_running_on_battery_and_idle_changes(self):
        text=(ROOT/'scripts/prospective/register_task.ps1').read_text(encoding='utf-8')
        for switch in ('-AllowStartIfOnBatteries','-DontStopIfGoingOnBatteries','-DontStopOnIdleEnd','-MultipleInstances IgnoreNew'):
            self.assertIn(switch,text)
    def test_wrapper_logs_events_and_streams_child_output(self):
        wrapper=(ROOT/'scripts/prospective/run_cycle.ps1').read_text(encoding='utf-8')
        helper=(ROOT/'scripts/prospective/invoke_logged_process.ps1').read_text(encoding='utf-8')
        self.assertIn("event = 'START'",wrapper)
        self.assertIn('--mark-stale',wrapper)
        self.assertIn('-I -u -X utf8',wrapper)
        self.assertIn("event = 'END'",helper)
        self.assertIn('1>>',helper)
        self.assertIn('Flush($true)',helper)
