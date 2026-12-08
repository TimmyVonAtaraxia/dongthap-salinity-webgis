[CmdletBinding(SupportsShouldProcess)]
param()
# Registers TLCN_DbSync: copies the prospective CSV logs into schema prospective at 10:00 and 18:00 (Asia/Ho_Chi_Minh),
# after the 09:00-09:40 and 17:00 cycles and outside the 08:45-09:45 / 16:45-17:45 windows.
# Owner decision (Level 3): run only after migration 53 and the prospective_loader role exist. Use -WhatIf to preview.
$ErrorActionPreference = 'Stop'
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$TaskScript = Join-Path $RepoRoot 'scripts\db\run_sync_prospective.ps1'
$TaskName = 'TLCN_DbSync'

$Action = New-ScheduledTaskAction `
    -Execute 'powershell.exe' `
    -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$TaskScript`"" `
    -WorkingDirectory $RepoRoot
$Triggers = @((New-ScheduledTaskTrigger -Daily -At '10:00'), (New-ScheduledTaskTrigger -Daily -At '18:00'))
$Principal = New-ScheduledTaskPrincipal `
    -UserId ([System.Security.Principal.WindowsIdentity]::GetCurrent().Name) `
    -LogonType Interactive `
    -RunLevel Limited
$Settings = New-ScheduledTaskSettingsSet `
    -MultipleInstances IgnoreNew `
    -StartWhenAvailable `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 20) `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries

$Existing = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
if ($Existing) {
    if ($PSCmdlet.ShouldProcess($TaskName, 'Update prospective DB sync task (10:00, 18:00)')) {
        Set-ScheduledTask -TaskName $TaskName -Action $Action -Trigger $Triggers -Principal $Principal -Settings $Settings
    }
} else {
    if ($PSCmdlet.ShouldProcess($TaskName, 'Register prospective DB sync task (10:00, 18:00)')) {
        Register-ScheduledTask -TaskName $TaskName -Action $Action -Trigger $Triggers -Principal $Principal -Settings $Settings
    }
}
