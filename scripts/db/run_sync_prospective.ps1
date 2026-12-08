param([switch]$DryRun)
# Scheduled wrapper for scripts/db/sync_prospective.py (CSV source of truth -> schema prospective).
# Exit 3 from the sync means a daily cycle held cycle.lock: logged and treated as "try next run", not a failure.
$ErrorActionPreference = 'Stop'
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$PythonExe = Join-Path $RepoRoot '.venv\Scripts\python.exe'
$LogDir = Join-Path $RepoRoot 'data\staging\prospective_sync\logs'
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
$LogFile = Join-Path $LogDir ('sync_' + (Get-Date -Format 'yyyy-MM-dd') + '.log')
$arguments = @('-I', '-X', 'utf8', (Join-Path $RepoRoot 'scripts\db\sync_prospective.py'))
if (-not $DryRun) { $arguments += '--apply' }

Push-Location $RepoRoot
try {
    # Add-Content -Encoding utf8 keeps the whole log in one encoding (Tee-Object in PowerShell 5.1 writes UTF-16).
    Add-Content -Path $LogFile -Encoding utf8 -Value ('=== ' + (Get-Date -Format o) + ' sync dry_run=' + [bool]$DryRun)
    $lines = @(& $PythonExe @arguments 2>&1 | ForEach-Object { "$_" })
    $code = $LASTEXITCODE
    Add-Content -Path $LogFile -Encoding utf8 -Value ($lines + ('exit ' + $code))
    $lines
    if ($code -eq 3) { exit 0 }
    exit $code
} finally {
    Pop-Location
}
