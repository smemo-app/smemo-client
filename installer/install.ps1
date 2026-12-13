<#
.SYNOPSIS
  Installiert den eigenständigen Smemo-Aufnahme-Client (Windows).

.DESCRIPTION
  Richtet eine eigene Python-Umgebung im Benutzerprofil ein, installiert den
  Client hinein und legt Startmenü-Eintrag (optional Desktop-Verknüpfung) an.
  Beim ersten Start fragt das Programm nach Server-Adresse und Zugang.

  Keine Admin-Rechte nötig – alles bleibt unter %LOCALAPPDATA%.

.PARAMETER Source
  Ordner mit der Client-Quelle (Standard: ..\client relativ zu diesem Skript).

.PARAMETER Python
  Python-Interpreter zum Erzeugen der Umgebung (Standard: automatisch suchen).

.PARAMETER Extras
  Zusatzpakete: "mic" (sounddevice), "apps" (Prozess-Audio), beide = "mic,apps".
  Standard: "mic,apps".

.PARAMETER NoDesktop
  Keine Desktop-Verknüpfung anlegen.

.PARAMETER EncryptRecordings
  Lokale Aufnahmen verschlüsseln (ohne Angabe wird gefragt).

.PARAMETER NoEncryptRecordings
  Lokale Aufnahmen im Klartext lassen (ohne Angabe wird gefragt).

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File installer\install.ps1
#>
[CmdletBinding()]
param(
    [string]$Source = "",
    [string]$Python = "",
    [string]$Extras = "mic,apps",
    [switch]$NoDesktop,
    [switch]$EncryptRecordings,
    [switch]$NoEncryptRecordings,
    [switch]$CheckOnly
)

$ErrorActionPreference = "Stop"

function Say([string]$text) { Write-Host $text }
function Fail([string]$text) { Write-Host $text -ForegroundColor Red; exit 1 }

# --- 1) Quelle und Python bestimmen -----------------------------------------
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
if (-not $Source) { $Source = Join-Path (Split-Path -Parent $here) "client" }
if (-not (Test-Path -LiteralPath (Join-Path $Source "pyproject.toml"))) {
    Fail "Client-Quelle nicht gefunden: $Source (mit -Source angeben)"
}
$Source = (Resolve-Path -LiteralPath $Source).Path

# Prüft einen Kandidaten wirklich nach: `py`/`python` können Platzhalter sein
# (py-Launcher ohne Installation → "No installed Python found!",
#  Microsoft-Store-Alias → "Python was not found"). Ein `Get-Command` allein
#  genügt deshalb NICHT.
function Test-PythonCandidate([string]$exe, [string[]]$prefix) {
    $version = $null
    try {
        $output = & $exe @prefix -c "import sys, venv; print('%d.%d' % sys.version_info[:2])" 2>$null
    } catch {
        return $null  # Befehl existiert nicht
    }
    if ($LASTEXITCODE -ne 0 -or -not $output) { return $null }
    $version = ($output | Select-Object -Last 1).ToString().Trim()
    if ($version -notmatch '^(\d+)\.(\d+)$') { return $null }
    if ([int]$Matches[1] -ne 3 -or [int]$Matches[2] -lt 10) {
        return @{ Exe = $exe; Prefix = $prefix; Version = $version; TooOld = $true }
    }
    return @{ Exe = $exe; Prefix = $prefix; Version = $version; TooOld = $false }
}

$candidates = New-Object System.Collections.ArrayList
if ($Python) {
    [void]$candidates.Add(@{ Exe = $Python; Prefix = @() })
} else {
    [void]$candidates.Add(@{ Exe = "py"; Prefix = @("-3") })
    [void]$candidates.Add(@{ Exe = "python"; Prefix = @() })
    [void]$candidates.Add(@{ Exe = "python3"; Prefix = @() })
    # Vom py-Launcher gemeldete Interpreter (auch wenn `py -3` selbst nicht greift).
    $listed = $null
    try {
        $listed = & py -0p 2>$null
    } catch {
        $listed = $null
    }
    if ($listed) {
        foreach ($line in $listed) {
            if ($line -match '([A-Za-z]:\\[^"]*?python\.exe)') {
                [void]$candidates.Add(@{ Exe = $Matches[1]; Prefix = @() })
            }
        }
    }
    # Übliche Installationsorte (auch wenn nicht im PATH).
    $patterns = New-Object System.Collections.ArrayList
    if ($env:LOCALAPPDATA) {
        [void]$patterns.Add((Join-Path $env:LOCALAPPDATA "Programs\Python\Python3*\python.exe"))
    }
    if ($env:ProgramFiles) {
        [void]$patterns.Add((Join-Path $env:ProgramFiles "Python3*\python.exe"))
    }
    if (${env:ProgramFiles(x86)}) {
        [void]$patterns.Add((Join-Path ${env:ProgramFiles(x86)} "Python3*\python.exe"))
    }
    [void]$patterns.Add("C:\Python3*\python.exe")
    foreach ($pattern in $patterns) {
        Get-ChildItem -Path $pattern -ErrorAction SilentlyContinue |
            Sort-Object FullName -Descending |
            ForEach-Object { [void]$candidates.Add(@{ Exe = $_.FullName; Prefix = @() }) }
    }
}

$chosen = $null
$tried = New-Object System.Collections.ArrayList
foreach ($candidate in $candidates) {
    $label = if ($candidate.Prefix.Count) { "$($candidate.Exe) $($candidate.Prefix -join ' ')" } else { $candidate.Exe }
    $result = Test-PythonCandidate $candidate.Exe $candidate.Prefix
    if ($null -eq $result) {
        [void]$tried.Add("$label (nicht nutzbar)")
        continue
    }
    if ($result.TooOld) {
        [void]$tried.Add("$label (Python $($result.Version) – zu alt)")
        continue
    }
    [void]$tried.Add("$label (Python $($result.Version))")
    $chosen = $result
    break
}

if ($null -eq $chosen) {
    Write-Host "Geprüfte Python-Aufrufe:" -ForegroundColor Yellow
    foreach ($entry in $tried) { Write-Host "  - $entry" }
    Fail @"
Kein nutzbares Python 3.10+ gefunden.

Hilfe:
  * Python von https://www.python.org/downloads/windows/ installieren und dabei
    "Add python.exe to PATH" anhaken (oder danach neu installieren mit dieser Option).
  * Ist Python im Microsoft Store installiert, funktioniert der Store-Alias meist
    direkt – sonst den vollständigen Pfad angeben:
      powershell -ExecutionPolicy Bypass -File installer\install.ps1 -Python "C:\Pfad\python.exe"
  * Prüfen, was gefunden wird (ohne Installation):
      powershell -ExecutionPolicy Bypass -File installer\install.ps1 -CheckOnly
  * Den Pfad zu Python anzeigen lassen:
      py -0p        (py-Launcher)   bzw.   where python
"@
}

$PythonExe = $chosen.Exe
$PythonPrefix = $chosen.Prefix
$pythonLabel = if ($PythonPrefix.Count) { "$PythonExe $($PythonPrefix -join ' ')" } else { $PythonExe }
Say "Python:    $pythonLabel (Version $($chosen.Version))"
Say "Quelle:    $Source"

if ($CheckOnly) {
    Say "Prüfung beendet (-CheckOnly): Installation nicht ausgeführt."
    exit 0
}

# --- 2) Zielordner und Umgebung ---------------------------------------------
$installDir = Join-Path $env:LOCALAPPDATA "SmemoRecorder"
$venv = Join-Path $installDir ".venv"
$exe = Join-Path $venv "Scripts\smemo-recorder.exe"
New-Item -ItemType Directory -Force -Path $installDir | Out-Null
Say "Ziel:      $installDir"

if (-not (Test-Path -LiteralPath (Join-Path $venv "Scripts\python.exe"))) {
    Say "Erzeuge Python-Umgebung …"
    & $PythonExe @PythonPrefix -m venv $venv
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath (Join-Path $venv "Scripts\python.exe"))) {
        Fail @"
Python-Umgebung konnte nicht erzeugt werden.
  Interpreter: $pythonLabel (Version $($chosen.Version))
  Ziel:        $venv

Hilfe:
  * Python reparieren/neu installieren (das Modul "venv" muss vorhanden sein):
      $pythonLabel -m venv "$env:TEMP\smemo-venv-test"
  * Schreibrechte in $installDir prüfen (Antivirus/OneDrive-Sync können blockieren).
  * Anderen Interpreter wählen:
      powershell -ExecutionPolicy Bypass -File installer\install.ps1 -Python "C:\Pfad\python.exe"
"@
    }
}
$venvPython = Join-Path $venv "Scripts\python.exe"

Say "Installiere Client (Extras: $Extras) …"
& $venvPython -m pip install --upgrade --quiet pip
$spec = if ($Extras) { "$Source[$Extras]" } else { $Source }
& $venvPython -m pip install --upgrade $spec
if ($LASTEXITCODE -ne 0) { Fail "Installation fehlgeschlagen (siehe Ausgabe oben)." }
if (-not (Test-Path -LiteralPath $exe)) { Fail "Starten-Datei fehlt: $exe" }

Say "Prüfe Installation …"
& $venvPython -c "import smemo_client, smemo_client.gui; print('smemo_client', smemo_client.__version__ if hasattr(smemo_client, '__version__') else 'ok')"
if ($LASTEXITCODE -ne 0) { Fail "Der Client lässt sich nicht importieren." }

# --- 2b) Aufnahmen verschlüsseln? (Frage des Installers) ----------------------
$encryptRecordings = $null
if ($EncryptRecordings -and $NoEncryptRecordings) {
    Fail "-EncryptRecordings und -NoEncryptRecordings schliessen sich aus."
}
if ($EncryptRecordings) {
    $encryptRecordings = $true
} elseif ($NoEncryptRecordings) {
    $encryptRecordings = $false
} elseif ($env:SMEMO_ENCRYPT_RECORDINGS -match '^(1|true|ja|yes|on)$') {
    $encryptRecordings = $true
} elseif ($env:SMEMO_ENCRYPT_RECORDINGS -match '^(0|false|nein|no|off)$') {
    $encryptRecordings = $false
} else {
    $answer = Read-Host "Lokale Aufnahmen verschlüsseln (empfohlen auf geteilten Geräten)? (j/N)"
    $encryptRecordings = $answer -match '^(j|ja|y|yes)$'
}
$mode = if ($encryptRecordings) { "on" } else { "off" }
& $venvPython -m smemo_client recordings encryption $mode
if ($LASTEXITCODE -ne 0) {
    Write-Host "[!!] Einstellung konnte nicht gespeichert werden (später im Programm änderbar)." -ForegroundColor Yellow
} elseif ($encryptRecordings) {
    Say "Aufnahmen: verschlüsselt (Wiedergabe: smemo-client recordings open <datei>)"
} else {
    Say "Aufnahmen: unverschlüsselt (im Programm unter Einstellungen änderbar)"
}

# --- 3) Verknüpfungen --------------------------------------------------------
function New-Shortcut([string]$path, [string]$target, [string]$workdir, [string]$description, [string]$icon = "", [string]$arguments = "") {
    $shell = New-Object -ComObject WScript.Shell
    $link = $shell.CreateShortcut($path)
    $link.TargetPath = $target
    if ($arguments) { $link.Arguments = $arguments }
    $link.WorkingDirectory = $workdir
    $link.Description = $description
    if ($icon -and (Test-Path -LiteralPath $icon)) {
        $link.IconLocation = "$icon,0"
    } else {
        $link.IconLocation = "$target,0"
    }
    $link.Save()
}

# Logo aus dem Client-Paket mitnehmen (Fenster-Symbol steckt im Programm,
# die Verknüpfung braucht zusätzlich eine .ico-Datei).
$icon = Join-Path $installDir "smemo.ico"
$iconSource = Join-Path $Source "smemo_client\assets\smemo.ico"
if (Test-Path -LiteralPath $iconSource) {
    Copy-Item -LiteralPath $iconSource -Destination $icon -Force
    Say "Logo:      $icon"
}

# Ziel der Verknüpfung: bevorzugt die erzeugte .exe (kein Konsolenfenster),
# sonst pythonw.exe direkt – so startet es auch, wenn der pip-Shim fehlt.
$pythonw = Join-Path $venv "Scripts\pythonw.exe"
$venvPythonExe = Join-Path $venv "Scripts\python.exe"
if (Test-Path -LiteralPath $exe) {
    $startTarget = $exe
    $startArgs = ""
} elseif (Test-Path -LiteralPath $pythonw) {
    $startTarget = $pythonw
    $startArgs = "-m smemo_client gui"
} else {
    Fail "Weder smemo-recorder.exe noch pythonw.exe gefunden – Installation unvollständig."
}

$startMenu = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs"
New-Shortcut (Join-Path $startMenu "Smemo Aufnahme.lnk") $startTarget $installDir "Smemo: Aufnahme starten" $icon $startArgs
Say "Startmenü: Smemo Aufnahme"
# Zweite Verknüpfung mit Konsole: zeigt Fehlermeldungen direkt an (Fehlersuche).
New-Shortcut (Join-Path $startMenu "Smemo Aufnahme (Diagnose).lnk") $venvPythonExe $installDir "Smemo: Aufnahme mit Konsole starten (Fehlersuche)" $icon "-m smemo_client gui"
Say "Startmenü: Smemo Aufnahme (Diagnose)"

if (-not $NoDesktop) {
    $desktop = [Environment]::GetFolderPath("Desktop")
    if ($desktop) {
        New-Shortcut (Join-Path $desktop "Smemo Aufnahme.lnk") $startTarget $installDir "Smemo: Aufnahme starten" $icon $startArgs
        Say "Desktop:   Smemo Aufnahme"
    }
}

# --- 4) Deinstallation ablegen ----------------------------------------------
$uninstall = Join-Path $here "uninstall.ps1"
if (Test-Path -LiteralPath $uninstall) {
    Copy-Item -LiteralPath $uninstall -Destination (Join-Path $installDir "uninstall.ps1") -Force
    Say "Deinstallation: $installDir\uninstall.ps1"
}

Say ""
Say "Fertig. Starte das Programm über das Startmenü („Smemo Aufnahme“)."
Say "Beim ersten Start: Server-Adresse, Zugangs-Token und – falls genutzt – Benutzerkonto eintragen."
