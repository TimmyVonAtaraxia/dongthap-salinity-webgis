param([switch]$DryRun)
$ErrorActionPreference = 'Stop'
Set-Location 'D:\Study\TLCN'
$taskPython = Join-Path (Get-Location) '.venv\Scripts\python.exe'
$cycleScript = Join-Path (Get-Location) 'scripts\prospective\run_daily_cycle.py'
if ($DryRun) {
    Write-Output "$taskPython -I $cycleScript"
    exit 0
}
$logDirectory = Join-Path (Get-Location) 'data\prospective\runs'
New-Item -ItemType Directory -Force -Path $logDirectory | Out-Null
$logPath = Join-Path $logDirectory ((Get-Date -Format 'yyyy-MM-dd') + '.log')
. (Join-Path $PSScriptRoot 'invoke_logged_process.ps1')
Invoke-LoggedProcess -Executable $taskPython -Arguments "-I `"$cycleScript`"" -LogPath $logPath
