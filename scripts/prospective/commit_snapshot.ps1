[CmdletBinding()]
param([switch]$DryRun, [string]$RepoRoot)
# Weekly snapshot: commits the issue log, its hash anchors and the live EC store so the anchors live in Git history.
# Never pushes. Run outside 08:45-09:45 and 16:45-17:45 (Asia/Ho_Chi_Minh) and only when no cycle.lock exists.
$ErrorActionPreference = 'Stop'
if (-not $RepoRoot) { $RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path }
$files = @('data/prospective/daily_issue_log.csv', 'data/prospective/log_anchors.csv', 'data/live/ec_live_2026_27.csv')
$python = Join-Path $RepoRoot '.venv\Scripts\python.exe'

$local = [System.TimeZoneInfo]::ConvertTimeBySystemTimeZoneId([DateTime]::UtcNow, 'SE Asia Standard Time')
$minutes = $local.Hour * 60 + $local.Minute
foreach ($window in @(@(525, 585), @(1005, 1065))) {
    if ($minutes -ge $window[0] -and $minutes -lt $window[1]) {
        throw "Forbidden window ($($local.ToString('HH:mm')) Asia/Ho_Chi_Minh): wait until 09:45 or 17:45."
    }
}
if (Test-Path -LiteralPath (Join-Path $RepoRoot 'data\prospective\cycle.lock')) {
    throw 'data\prospective\cycle.lock exists: a cycle is running. Try again later.'
}
# The weekly scheduled task runs unattended: commit only on the season branch, never on whatever is checked out.
$branch = (& git -C $RepoRoot branch --show-current).Trim()
if ($branch -ne 'collectData') {
    throw "Checkout is on '$branch', not 'collectData': snapshot skipped. Switch back, then rerun."
}

$check = "import sys,json;sys.path.insert(0,r'$RepoRoot');" +
         "from scripts.prospective.run_daily_cycle import LOG,ANCHORS,verify_log;" +
         "from scripts.prospective.anchor_log import verify_anchors;" +
         "rows=verify_log(LOG);verify_anchors(LOG,ANCHORS);print(json.dumps({'log_rows':len(rows)}))"
& $python -I -c $check
if ($LASTEXITCODE -ne 0) { throw 'verify_log or verify_anchors failed: do not commit; investigate first.' }

$day = $local.ToString('yyyy-MM-dd')
$message = "data(prospective): weekly snapshot $day"
if ($DryRun) {
    Write-Output "DRY RUN: would stage $($files -join ', ')"
    Write-Output "DRY RUN: would commit with message: $message"
    Write-Output "Push (owner decides): git -C $RepoRoot push origin collectData"
    exit 0
}
foreach ($file in $files) {
    if (-not (Test-Path -LiteralPath (Join-Path $RepoRoot $file))) { throw "Missing $file" }
}
$preStaged = @(& git -C $RepoRoot diff --cached --name-only)
if ($preStaged.Count -gt 0) { throw "Index already contains: $($preStaged -join ', '). Unstage them first." }
& git -C $RepoRoot add -- $files
if ($LASTEXITCODE -ne 0) { throw 'git add failed' }
$staged = & git -C $RepoRoot diff --cached --name-only
if (-not $staged) { Write-Output 'Nothing changed since the last snapshot.'; exit 0 }
& git -C $RepoRoot commit -m $message
if ($LASTEXITCODE -ne 0) { throw 'git commit failed' }
Write-Output "Committed. Not pushed. To publish the anchor: git -C $RepoRoot push origin collectData"
