# Exercise the exact NSIS artifact on a fresh Actions runner. Do not let an
# SDL2.dll from the build environment hide a missing installer resource.
$ErrorActionPreference = 'Stop'
if ($env:GITHUB_ACTIONS -ne 'true') { throw 'Use an isolated Windows runner' }
$bundle = @(Get-ChildItem apps/client/src-tauri/target/release/bundle/nsis/*.exe)
if ($bundle.Count -ne 1) { throw 'Expected one NSIS package' }
$installDir = Join-Path $env:RUNNER_TEMP 'Streamarr-Install'
$setup = Start-Process $bundle[0].FullName -ArgumentList "/S /D=$installDir" -PassThru
if (!$setup.WaitForExit(90000) -or $setup.ExitCode -ne 0) { throw 'NSIS installation failed' }
$binary = Join-Path $installDir 'Streamarr.exe'
$library = Join-Path $installDir 'SDL2.dll'
if ((Get-FileHash $library).Hash -ne (Get-FileHash apps/client/src-tauri/target/SDL2.dll).Hash) {
    throw 'SDL2 missing or different in installed package'
}
$env:PATH = ($env:PATH.Split(';') | Where-Object { $_ -notmatch 'SDL2-2\.32\.10' }) -join ';'
$app = Start-Process $binary -WorkingDirectory $installDir -PassThru
try {
    for ($i = 0; $i -lt 45; $i++) {
        Start-Sleep -Seconds 1
        $app.Refresh()
        if ($app.HasExited) { throw "Streamarr exited during startup with $($app.ExitCode)" }
        if ($app.MainWindowHandle -ne 0 -and $app.Responding) {
            Write-Host "Streamarr opened a responsive window ($($app.MainWindowTitle))"
            return
        }
    }
    throw 'No responsive Streamarr window'
} finally {
    if (!$app.HasExited) { Stop-Process -Id $app.Id }
}
