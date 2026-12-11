<#
.SYNOPSIS
  Baut die portablen Pakete des Smemo-Aufnahme-Clients (Windows).

.DESCRIPTION
  Legt bei Bedarf eine Build-Umgebung (.build-venv) an, installiert Client und
  PyInstaller und baut unter dist\:

    dist\SmemoAufnahme\SmemoAufnahme.exe            Ordner-Paket (schneller Start)
    dist\SmemoAufnahme-windows-x64.zip              Ordner + Bibliotheken
    dist\SmemoAufnahme.exe                          Einzeldatei (eine EXE)
    dist\SmemoAufnahme-windows-x64-einzeldatei.zip  eine EXE zum Draufklicken

  Kein Admin-Recht noetig, alles bleibt im Projektordner. Details und die
  Automatik auf GitHub: packaging\README.md

.PARAMETER Variant
  Beides (Standard), Ordner, Einzeldatei oder Diagnose (mit Konsole).

.PARAMETER Python
  Interpreter fuer die Build-Umgebung (Standard: automatisch suchen).

.PARAMETER NoArchive
  Keine ZIP-Archive erzeugen (nur die Ordner/Dateien unter dist\).

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File packaging\build-exe.ps1

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File packaging\build-exe.ps1 -Variant Einzeldatei
#>
[CmdletBinding()]
param(
    [ValidateSet("Beides", "Ordner", "Einzeldatei", "Diagnose")]
    [string]$Variant = "Beides",
    [string]$Python = "",
    [switch]$NoArchive
)

$ErrorActionPreference = "Stop"

function Say([string]$text) { Write-Host $text }
function Fail([string]$text) { Write-Host $text -ForegroundColor Red; exit 1 }

# `py`/`python` koennen Platzhalter sein (py-Launcher, Store-Alias) – deshalb
# wird jeder Kandidat wirklich gestartet (wie in installer\install.ps1).
function Test-PythonCandidate([string]$exe, [string[]]$prefix) {
    try {
        $output = & $exe @prefix -c "import sys, venv; print('%d.%d' % sys.version_info[:2])" 2>$null
    } catch {
        return $null
    }
    if ($LASTEXITCODE -ne 0 -or -not $output) { return $null }
    $version = ($output | Select-Object -Last 1).ToString().Trim()
    if ($version -notmatch '^(\d+)\.(\d+)$') { return $null }
    if ([int]$Matches[1] -ne 3 -or [int]$Matches[2] -lt 10) { return $null }
    return $version
}

$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$repo = Split-Path -Parent $here
$dist = Join-Path $repo "dist"
$venv = Join-Path $repo ".build-venv"
$venvPython = Join-Path $venv "Scripts\python.exe"
$clientSpec = Join-Path $repo "client[mic,apps,dev]"

$candidates = New-Object System.Collections.ArrayList
if ($Python) {
    [void]$candidates.Add(@{ Exe = $Python; Prefix = @() })
} else {
    [void]$candidates.Add(@{ Exe = "py"; Prefix = @("-3") })
    [void]$candidates.Add(@{ Exe = "python"; Prefix = @() })
    [void]$candidates.Add(@{ Exe = "python3"; Prefix = @() })
}

$chosen = $null
foreach ($candidate in $candidates) {
    $version = Test-PythonCandidate $candidate.Exe $candidate.Prefix
    if ($null -eq $version) { continue }
    $chosen = @{ Exe = $candidate.Exe; Prefix = $candidate.Prefix; Version = $version }
    break
}
if ($null -eq $chosen) {
    Fail @"
Kein nutzbares Python 3.10+ gefunden.
  * Python von https://www.python.org/downloads/windows/ installieren oder
  * den Pfad angeben: -Python "C:\Pfad\python.exe"
"@
}
Say "Python: $($chosen.Exe) (Version $($chosen.Version))"

if (-not (Test-Path -LiteralPath $venvPython)) {
    Say "Erzeuge Build-Umgebung: $venv"
    $venvArgs = @($chosen.Prefix) + @("-m", "venv", $venv)
    & $chosen.Exe @venvArgs
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $venvPython)) {
        Fail "Build-Umgebung konnte nicht erzeugt werden: $venv"
    }
}

Say "Installiere Abhaengigkeiten (Client + PyInstaller) ..."
& $venvPython -m pip install --upgrade --quiet pip
& $venvPython -m pip install --upgrade --quiet $clientSpec pyinstaller
if ($LASTEXITCODE -ne 0) { Fail "Installation fehlgeschlagen (siehe Ausgabe oben)." }

$buildScript = Join-Path $here "build.py"
function Invoke-Build([string[]]$Arguments) {
    & $venvPython $buildScript @Arguments
    if ($LASTEXITCODE -ne 0) { Fail "Build fehlgeschlagen: $($Arguments -join ' ')" }
}

$common = @()
if ($NoArchive) { $common += "--no-archive" }

switch ($Variant) {
    "Ordner" { Invoke-Build $common }
    "Einzeldatei" { Invoke-Build ($common + "--onefile") }
    "Diagnose" { Invoke-Build ($common + @("--console", "--suffix", "-Diagnose")) }
    "Beides" {
        Invoke-Build $common
        Invoke-Build ($common + "--onefile")
    }
}

Say ""
Say "Fertig. Pakete unter $dist`:"
Get-ChildItem -Path $dist -Filter "*.zip" -ErrorAction SilentlyContinue | ForEach-Object {
    Say ("  {0}  ({1:N1} MB)" -f $_.FullName, ($_.Length / 1MB))
}
