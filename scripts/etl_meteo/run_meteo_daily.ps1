param(
    [ValidateSet('daily', 'weekly', 'features-only')]
    [string]$Mode = 'auto'
)

$ErrorActionPreference = 'Stop'
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$PythonExe = Join-Path $RepoRoot '.venv\Scripts\python.exe'
$LogDir = Join-Path $RepoRoot 'data\staging\meteo_daily_etl\logs'
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
$LogFile = Join-Path $LogDir ("task_" + (Get-Date -Format 'yyyy-MM-dd') + ".log")

if ($Mode -eq 'auto') {
    if ((Get-Date).DayOfWeek -eq [System.DayOfWeek]::Sunday) {
        $Mode = 'weekly'
    } else {
        $Mode = 'daily'
    }
}

Push-Location $RepoRoot
try {
    $ts = (Get-Date).ToString('s')
    Add-Content -Path $LogFile -Value "[$ts] Starting meteo ETL mode=$Mode"
    & $PythonExe 'scripts\etl_meteo\run_daily.py' '--mode' $Mode 2>&1 | Tee-Object -FilePath $LogFile -Append
    if ($LASTEXITCODE -ne 0) {
        throw "meteo ETL failed with exit code $LASTEXITCODE"
    }
} finally {
    Pop-Location
}
