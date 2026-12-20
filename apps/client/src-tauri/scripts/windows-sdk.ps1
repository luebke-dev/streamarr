# x64 MSVC prerequisites for the native WebRTC receiver and mpv IPC tests.
$ErrorActionPreference = 'Stop'
$root = Join-Path $env:RUNNER_TEMP 'streamarr-sdk'
New-Item -ItemType Directory -Force -Path $root | Out-Null
function Get-VerifiedArchive([string]$Url, [string]$Digest) {
    $out = Join-Path $root ($Url.Split('/')[-1])
    if ((Test-Path $out) -and (Get-FileHash $out).Hash -eq $Digest) { return $out }
    Write-Host "Downloading $Url"
    curl.exe --connect-timeout 30 --max-time 600 --fail --location --silent --show-error --retry 3 $Url -o $out
    if ($LASTEXITCODE -ne 0 -or (Get-FileHash $out).Hash -ne $Digest) {
        throw "Failed to verify $Url"
    }
    return $out
}
$base = 'https://gstreamer.freedesktop.org/data/pkg/windows/1.26.11/msvc'
$installers = @(
    (Get-VerifiedArchive "$base/gstreamer-1.0-msvc-x86_64-1.26.11.msi" '31cbc21fa0950b5c1e79c80959b2799805cb05a7a35953a13a9f790776137605')
    (Get-VerifiedArchive "$base/gstreamer-1.0-devel-msvc-x86_64-1.26.11.msi" 'af0a0720692052aaf5fb0cf2847ef34a87016ef0f914328d516f049e6c86f587')
)
foreach ($msi in $installers) {
    Write-Host "Installing $msi"
    $installer = Start-Process msiexec.exe -ArgumentList "/i `"$msi`" /qn /norestart ADDLOCAL=ALL INSTALLDIR=C:\gstreamer" -Wait -PassThru
    if ($installer.ExitCode -notin 0,3010) { throw "GStreamer MSI failed with $($installer.ExitCode)" }
}
$gst = 'C:\gstreamer\1.0\msvc_x86_64'
if (!(Test-Path "$gst\bin\gst-inspect-1.0.exe")) {
    $gst = (Get-ChildItem C:\gstreamer -Recurse -Filter gst-inspect-1.0.exe | Select-Object -First 1).Directory.Parent.FullName
}
$env:PATH = "$gst\bin;$env:PATH"
$env:PKG_CONFIG_PATH = "$gst\lib\pkgconfig"
$pkg = (Get-Command pkg-config.exe -ErrorAction SilentlyContinue).Source
if (!$pkg) { $pkg = (Get-Command pkgconf.exe).Source }
& $pkg --modversion gstreamer-webrtc-1.0
if ($LASTEXITCODE) { throw 'No WebRTC SDK' }
foreach ($element in 'webrtcbin','nicesrc','rtph264depay','h264parse','avdec_h264','appsink','opusdec','wasapisink') {
    gst-inspect-1.0.exe $element | Out-Null
    if ($LASTEXITCODE) { throw "Missing GStreamer plugin $element" }
}
$sdl = Get-VerifiedArchive 'https://github.com/libsdl-org/SDL/releases/download/release-2.32.10/SDL2-devel-2.32.10-VC.zip' 'af347939395a58b365846aaea27391e69f9ec9d4dd650d6ac40802159b418a6e'
Expand-Archive $sdl $root -Force
$lib = "$root\SDL2-2.32.10\lib\x64"
New-Item -ItemType Directory -Force -Path apps/client/src-tauri/target | Out-Null
Copy-Item "$lib\SDL2.dll" apps/client/src-tauri/target/SDL2.dll -Force
$mpv = Get-VerifiedArchive 'https://github.com/shinchiro/mpv-winbuild-cmake/releases/download/20261210/mpv-x86_64-20261210-git-afd386480c.7z' 'f91b579ecbbf620c7dcd4de100e5a79589fb5ea224e9d2e95c78c792d5eea63a'
7z x $mpv "-o$root\mpv" -y | Out-Null
if ($LASTEXITCODE) { throw 'Unable to unpack mpv' }
$mpvDir = (Get-ChildItem "$root\mpv" -Recurse -Filter mpv.exe | Select-Object -First 1).Directory.FullName
@("$gst\bin", $lib, $mpvDir) | Add-Content $env:GITHUB_PATH
@("PKG_CONFIG=$pkg", "PKG_CONFIG_PATH=$env:PKG_CONFIG_PATH", "LIB=$lib;$gst\lib;$env:LIB") | Add-Content $env:GITHUB_ENV
