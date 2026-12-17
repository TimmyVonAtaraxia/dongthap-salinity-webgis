[CmdletBinding(SupportsShouldProcess)]
param()
$ErrorActionPreference = 'Stop'
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$taskScript = Join-Path $RepoRoot 'scripts\prospective\run_cycle.ps1'
$taskName = 'TLCN_DailyEC'
$action = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument "-NoProfile -WindowStyle Hidden -File `"$taskScript`"" -WorkingDirectory $RepoRoot
$triggers = @((New-ScheduledTaskTrigger -Daily -At '09:00'), (New-ScheduledTaskTrigger -Daily -At '17:00'))
# Interactive logon: the user must be signed in. Running while signed out would need a stored password.
$principal = New-ScheduledTaskPrincipal -UserId ([System.Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType Interactive -RunLevel Limited
# StartWhenAvailable: a run missed while the machine was off or asleep starts when it is available again.
# ExecutionTimeLimit 1 hour: a cycle lock older than 2 hours is therefore orphaned (run_daily_cycle.STALE_LOCK_HOURS).
# Laptop (INC-20261201-SCHEDULER-01): run on battery and keep running when the power source or idle state
# changes, so a scheduled cycle is not refused or stopped for those reasons. IgnoreNew and the cycle lock still
# prevent concurrent cycles.
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Hours 1) `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -DontStopOnIdleEnd
$existing = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
if ($existing) {
    # Update in place; never unregister, so the task run history is kept.
    if ($PSCmdlet.ShouldProcess($taskName, 'Update existing task: triggers 09:00 and 17:00, StartWhenAvailable, ExecutionTimeLimit 1h')) {
        Set-ScheduledTask -TaskName $taskName -Action $action -Trigger $triggers -Principal $principal -Settings $settings
    }
} else {
    if ($PSCmdlet.ShouldProcess($taskName, 'Register daily cycle at 09:00 and 17:00 with StartWhenAvailable and ExecutionTimeLimit 1h')) {
        Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $triggers -Principal $principal -Settings $settings
    }
}
