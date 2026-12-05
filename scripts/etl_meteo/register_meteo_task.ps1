[CmdletBinding(SupportsShouldProcess)]
param()

$ErrorActionPreference = 'Stop'
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$TaskScript = Join-Path $RepoRoot 'scripts\etl_meteo\run_meteo_daily.ps1'
$TaskName = 'TLCN_MeteoDailyETL'

$Action = New-ScheduledTaskAction `
    -Execute 'powershell.exe' `
    -Argument "-NoProfile -WindowStyle Hidden -File `"$TaskScript`"" `
    -WorkingDirectory $RepoRoot

# Run at 06:30 VN daily (far outside main scheduler blackout 08:45-09:45 and 16:45-17:45)
$Trigger = New-ScheduledTaskTrigger -Daily -At '06:30'
$Principal = New-ScheduledTaskPrincipal `
    -UserId ([System.Security.Principal.WindowsIdentity]::GetCurrent().Name) `
    -LogonType Interactive `
    -RunLevel Limited
$Settings = New-ScheduledTaskSettingsSet `
    -MultipleInstances IgnoreNew `
    -StartWhenAvailable `
    -ExecutionTimeLimit (New-TimeSpan -Hours 1) `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -DontStopOnIdleEnd

$Existing = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
if ($Existing) {
    if ($PSCmdlet.ShouldProcess($TaskName, 'Update existing daily 06:30 meteorology ETL task')) {
        Set-ScheduledTask -TaskName $TaskName -Action $Action -Trigger $Trigger -Principal $Principal -Settings $Settings
    }
} else {
    if ($PSCmdlet.ShouldProcess($TaskName, 'Register daily 06:30 meteorology ETL task')) {
        Register-ScheduledTask -TaskName $TaskName -Action $Action -Trigger $Trigger -Principal $Principal -Settings $Settings
    }
}
