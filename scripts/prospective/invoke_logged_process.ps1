function Invoke-LoggedProcess {
    param([string]$Executable, [string]$Arguments, [string]$LogPath)
    $info = New-Object System.Diagnostics.ProcessStartInfo
    $info.FileName = $Executable
    $info.Arguments = $Arguments
    $info.UseShellExecute = $false
    $info.CreateNoWindow = $true
    $info.RedirectStandardOutput = $true
    $info.RedirectStandardError = $true
    $process = New-Object System.Diagnostics.Process
    $process.StartInfo = $info
    [void]$process.Start()
    $stdout = $process.StandardOutput.ReadToEndAsync()
    $stderr = $process.StandardError.ReadToEndAsync()
    $process.WaitForExit()
    $stdout.Result | Out-File -LiteralPath $LogPath -Append -Encoding utf8
    $stderr.Result | Out-File -LiteralPath $LogPath -Append -Encoding utf8
    $code = $process.ExitCode
    $process.Dispose()
    if ($code -ne 0) { throw "Daily process exited $code. See $LogPath" }
}
