<#
.SYNOPSIS
  Entfernt den eigenständigen Smemo-Aufnahme-Client (Windows).

.DESCRIPTION
  Löscht Programmordner, Startmenü- und Desktop-Verknüpfung. Die gespeicherten
  Zugangsdaten (%APPDATA%\Smemo) bleiben – mit -Purge werden sie mitgelöscht.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File installer\uninstall.ps1
#>
[CmdletBinding()]
param([switch]$Purge)

$ErrorActionPreference = "Stop"
$installDir = Join-Path $env:LOCALAPPDATA "SmemoRecorder"
$configDir = Join-Path $env:APPDATA "Smemo"

foreach ($target in @(
    (Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\Smemo Aufnahme.lnk"),
    (Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\Smemo Aufnahme (Diagnose).lnk"),
    (Join-Path ([Environment]::GetFolderPath("Desktop")) "Smemo Aufnahme.lnk")
)) {
    if (Test-Path -LiteralPath $target) {
        Remove-Item -LiteralPath $target -Force
        Write-Host "Entfernt: $target"
    }
}

if (Test-Path -LiteralPath $installDir) {
    Write-Host "Lösche $installDir …"
    Remove-Item -LiteralPath $installDir -Recurse -Force
}

if ($Purge) {
    if (Test-Path -LiteralPath $configDir) {
        Write-Host "Lösche Zugangsdaten/Aufnahmen: $configDir"
        Remove-Item -LiteralPath $configDir -Recurse -Force
    }
} elseif (Test-Path -LiteralPath $configDir) {
    Write-Host "Zugangsdaten bleiben erhalten: $configDir (-Purge löscht sie auch)"
}

Write-Host "Deinstallation abgeschlossen."
