# Official Android command-line tools + emulator with a Google Play image, installed under D:\Android (nothing under Program Files, no admin,
# no Windows feature or BIOS change, no environment variable written permanently). Run it YOURSELF: sdkmanager asks you to accept the Android SDK
# licence terms, which is your decision. By downloading you accept the terms shown at https://developer.android.com/studio .
# Close memory-heavy programs first: this PC had only about 2 GB of free RAM; the emulator needs about 4 GB. Do not run 08:45-09:45 or 16:45-17:45.
$ErrorActionPreference = 'Stop'
$now = (Get-Date).TimeOfDay
foreach ($w in @(@('08:45', '09:45'), @('16:45', '17:45'))) {
    if ($now -ge [TimeSpan]$w[0] -and $now -le [TimeSpan]$w[1]) { throw "Dang trong khung gio cam $($w[0])-$($w[1]). Chay lai sau." }
}
$root = 'D:\Android'
$sdk = "$root\Sdk"
$env:ANDROID_SDK_ROOT = $sdk
$env:ANDROID_HOME = $sdk
$env:ANDROID_AVD_HOME = "$root\avd"
New-Item -ItemType Directory -Force "$root\download", "$sdk\cmdline-tools", $env:ANDROID_AVD_HOME | Out-Null

if (-not (Test-Path "$sdk\cmdline-tools\latest\bin\sdkmanager.bat")) {
    $zip = "$root\download\commandlinetools-win_latest.zip"
    Invoke-WebRequest 'https://dl.google.com/android/repository/commandlinetools-win_latest.zip' -OutFile $zip -UseBasicParsing
    "SHA-256: " + (Get-FileHash $zip -Algorithm SHA256).Hash
    Expand-Archive $zip -DestinationPath "$root\download\unzipped" -Force
    Move-Item "$root\download\unzipped\cmdline-tools" "$sdk\cmdline-tools\latest"
}
$bin = "$sdk\cmdline-tools\latest\bin"

& "$bin\sdkmanager.bat" --licenses                      # you answer y/n yourself
& "$bin\sdkmanager.bat" 'platform-tools' 'emulator' '"system-images;android-35;google_apis_playstore;x86_64"'
if (-not (Test-Path "$env:ANDROID_AVD_HOME\siwrr.avd")) {
    'no' | & "$bin\avdmanager.bat" create avd -n siwrr -k '"system-images;android-35;google_apis_playstore;x86_64"' -d pixel_5
}
& "$sdk\emulator\emulator.exe" -accel-check             # must report a usable accelerator (WHPX); if not, stop and tell me, do not change Windows features
Write-Host "Neu accel-check dat, khoi dong may ao:"
Write-Host "  `$env:ANDROID_AVD_HOME='$($env:ANDROID_AVD_HOME)'; `$env:ANDROID_SDK_ROOT='$sdk'; & '$sdk\emulator\emulator.exe' -avd siwrr -memory 2048 -no-snapshot-save"
