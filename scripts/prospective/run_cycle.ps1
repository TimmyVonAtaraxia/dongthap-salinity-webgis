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
& $taskPython -I $cycleScript 2>&1 | Out-File -LiteralPath $logPath -Append -Encoding utf8
if ($LASTEXITCODE -ne 0) { throw "Daily cycle failed. See $logPath" }
