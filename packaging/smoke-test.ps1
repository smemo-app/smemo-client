<#
.SYNOPSIS
  Startet das gebaute Windows-Paket und prueft, ob es laeuft.

.DESCRIPTION
  Ein sofortiger Absturz deutet auf fehlende DLLs/Module im Paket hin
  (typisch: cffi fuer soundcard, proc-tap, Tcl/Tk). Wird von GitHub Actions
  genutzt, laesst sich aber auch lokal ausfuehren.

.PARAMETER App
  Pfad zur EXE (Standard: dist\SmemoAufnahme\SmemoAufnahme.exe).

.PARAMETER TimeoutSeconds
  Wartezeit, bis der Start als erfolgreich gilt (Standard 20).

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File packaging\smoke-test.ps1
#>
[CmdletBinding()]
param(
    [string]$App = "",
    [int]$TimeoutSeconds = 20
)

$ErrorActionPreference = "Stop"

$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$repo = Split-Path -Parent $here
if (-not $App) { $App = Join-Path $repo "dist\SmemoAufnahme\SmemoAufnahme.exe" }
if (-not (Test-Path -LiteralPath $App)) {
    throw "EXE fehlt: $App (zuerst packaging\build-exe.ps1 ausfuehren)"
}

$packageDir = Split-Path -Parent $App
$log = Join-Path $packageDir "data\client.log"
if (Test-Path -LiteralPath $log) { Remove-Item -LiteralPath $log -Force }

$process = Start-Process -FilePath $App -PassThru
for ($i = 0; $i -lt $TimeoutSeconds; $i++) {
    Start-Sleep -Seconds 1
    if ($process.HasExited) { break }
}

if (Test-Path -LiteralPath $log) {
    Write-Host "--- client.log ---"
    Get-Content -LiteralPath $log
}

$crashed = $process.HasExited
$exitCode = if ($crashed) { $process.ExitCode } else { 0 }
if (-not $crashed) { Stop-Process -Id $process.Id -Force }

if ($crashed) {
    throw "Programm sofort beendet (Exitcode $exitCode) – siehe Protokoll oben."
}
Write-Host "Smoke-Test ok: $App laeuft."
