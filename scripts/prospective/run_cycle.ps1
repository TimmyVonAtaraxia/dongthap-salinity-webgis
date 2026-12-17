param(
    [switch]$DryRun,
    [string]$Root,
    [string]$Python,
    [string]$CycleScript,
    [string]$LogDirectory,
    [string]$EventsPath
)
# Scheduled daily cycle wrapper (wrapper version RUN_EVENTS_V1, INC-20261201-SCHEDULER-01).
# START is written before anything else; the child's output goes to disk while it runs; END closes the run.
# A run with START and no END is reported as INTERRUPTED by the next run (scripts/prospective/run_events.py).
# Overrides (-Root, -Python, -CycleScript, -LogDirectory, -EventsPath) exist for tests on fixtures only.
$ErrorActionPreference = 'Stop'
if (-not $Root) { $Root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path }
Set-Location $Root
if (-not $Python) { $Python = Join-Path $Root '.venv\Scripts\python.exe' }
if (-not $CycleScript) { $CycleScript = Join-Path $Root 'scripts\prospective\run_daily_cycle.py' }
if (-not $LogDirectory) { $LogDirectory = Join-Path $Root 'data\prospective\runs' }
if (-not $EventsPath) { $EventsPath = Join-Path $LogDirectory 'events.jsonl' }
$childArguments = "-I -u -X utf8 `"$CycleScript`""
if ($DryRun) {
    Write-Output "$Python $childArguments"
    exit 0
}
New-Item -ItemType Directory -Force -Path $LogDirectory | Out-Null
. (Join-Path $PSScriptRoot 'invoke_logged_process.ps1')
$runId = (Get-Date).ToUniversalTime().ToString('yyyyMMddTHHmmssfffZ') + '-' + $PID
$commit = $null
try { $commit = (& git -C $Root rev-parse HEAD 2>$null | Select-Object -First 1) } catch { $commit = $null }
$powerOnline = $null
try {
    $battery = Get-CimInstance -Namespace 'root/wmi' -ClassName BatteryStatus -ErrorAction Stop | Select-Object -First 1
    if ($battery) { $powerOnline = [bool]$battery.PowerOnline }
} catch { $powerOnline = $null }
Write-RunEvent $EventsPath @{
    event = 'START'; run_id = $runId; wrapper_version = 'RUN_EVENTS_V1'; wrapper_pid = $PID
    at_local = (Get-Date).ToString('yyyy-MM-ddTHH:mm:ss.fffzzz'); user = $env:USERNAME; root = $Root
    git_commit = $commit; python = $Python; cycle_script = $CycleScript
    cycle_script_sha256 = (Get-FileHash -LiteralPath $CycleScript -Algorithm SHA256).Hash.ToLower()
    power_online = $powerOnline
}
try {
    & $Python -I -u -X utf8 (Join-Path $PSScriptRoot 'run_events.py') --events $EventsPath --mark-stale $runId | Out-Null
} catch { }
$logPath = Join-Path $LogDirectory ((Get-Date -Format 'yyyy-MM-dd') + '.log')
try {
    Invoke-LoggedProcess -Executable $Python -Arguments $childArguments -LogPath $logPath -EventsPath $EventsPath `
        -RunId $runId -Environment @{ TLCN_RUN_ID = $runId; TLCN_EVENTS_PATH = $EventsPath }
} finally {
    # The web reads PostgreSQL only: load what this cycle collected, even a partial one.
    # Skipped for test fixtures (-CycleScript).
    if (-not $PSBoundParameters.ContainsKey('CycleScript')) {
        $ErrorActionPreference = 'Continue'   # Python warnings on stderr must not stop the load
        $lines = @(& $Python -I -X utf8 (Join-Path $Root 'scripts\db\sync_web_data.py') --apply 2>&1 | ForEach-Object { "$_" })
        $syncExit = $LASTEXITCODE
        Add-Content -Path $logPath -Encoding utf8 -Value ($lines + "WEB_DATA_SYNC exit $syncExit")
    }
}
