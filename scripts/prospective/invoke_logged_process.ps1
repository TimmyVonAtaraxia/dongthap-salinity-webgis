# Process helper of the scheduled daily cycle (INC-20261201-SCHEDULER-01, wrapper version RUN_EVENTS_V1).
#
# Before: stdout/stderr were read in memory and written to the log only after the child exited, so a wrapper
# that ended early (task code 0xC000013A on 01/12/2026, twice) left no log while the child still ran.
# Now: the child writes stdout and stderr straight to per-run files through cmd.exe redirection, so whatever
# the child printed is on disk even if this wrapper is ended; run events (CHILD_STARTED, END) are appended to
# an events file and flushed at once. The legacy daily log still receives both streams after the child exits.

function Write-RunEvent {
    param([string]$Path, [hashtable]$Fields)
    if (-not $Path) { return }
    $directory = Split-Path -Parent $Path
    if ($directory) { New-Item -ItemType Directory -Force -Path $directory | Out-Null }
    $Fields['at_utc'] = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ss.fffZ')
    $line = ($Fields | ConvertTo-Json -Compress -Depth 4) + "`n"
    $bytes = (New-Object System.Text.UTF8Encoding($false)).GetBytes($line)
    $stream = [System.IO.File]::Open($Path, [System.IO.FileMode]::Append, [System.IO.FileAccess]::Write,
                                     [System.IO.FileShare]::ReadWrite)
    try {
        $stream.Write($bytes, 0, $bytes.Length)
        $stream.Flush($true)
    } finally {
        $stream.Dispose()
    }
}

function Invoke-LoggedProcess {
    param([string]$Executable, [string]$Arguments, [string]$LogPath, [string]$EventsPath, [string]$RunId,
          [hashtable]$Environment)
    if (-not $RunId) { $RunId = [guid]::NewGuid().ToString('N') }
    $logDirectory = Split-Path -Parent $LogPath
    if ($logDirectory) { New-Item -ItemType Directory -Force -Path $logDirectory | Out-Null }
    $base = Join-Path $logDirectory ([System.IO.Path]::GetFileNameWithoutExtension($LogPath))
    $stdoutPath = "$base.$RunId.stdout.txt"
    $stderrPath = "$base.$RunId.stderr.txt"
    # cmd.exe opens the two files itself, so the child keeps writing to disk even if this wrapper ends.
    $command = '"' + $Executable + '" ' + $Arguments + ' 1>>"' + $stdoutPath + '" 2>>"' + $stderrPath + '"'
    $info = New-Object System.Diagnostics.ProcessStartInfo
    $info.FileName = $env:ComSpec
    $info.Arguments = '/d /s /c "' + $command + '"'
    $info.UseShellExecute = $false
    $info.CreateNoWindow = $true
    if ($Environment) {
        foreach ($key in $Environment.Keys) { $info.EnvironmentVariables[$key] = [string]$Environment[$key] }
    }
    $process = New-Object System.Diagnostics.Process
    $process.StartInfo = $info
    [void]$process.Start()
    $started = Get-Date
    Write-RunEvent $EventsPath @{ event = 'CHILD_STARTED'; run_id = $RunId; wrapper_pid = $PID; child_pid = $process.Id;
                                  stdout = $stdoutPath; stderr = $stderrPath }
    $process.WaitForExit()
    $code = $process.ExitCode
    $process.Dispose()
    foreach ($path in @($stdoutPath, $stderrPath)) {
        if (Test-Path -LiteralPath $path) {
            $text = [System.IO.File]::ReadAllText($path, [System.Text.Encoding]::UTF8)
            if ($text) { $text | Out-File -LiteralPath $LogPath -Append -Encoding utf8 }
        }
    }
    $status = if ($code -eq 0) { 'COMPLETED' } else { 'FAILED' }
    Write-RunEvent $EventsPath @{ event = 'END'; run_id = $RunId; wrapper_pid = $PID; exit_code = $code; status = $status;
                                  duration_seconds = [math]::Round(((Get-Date) - $started).TotalSeconds, 1) }
    if ($code -ne 0) { throw "Daily process exited $code. See $LogPath" }
}
