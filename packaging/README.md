# Portable Pakete (EXE / tar.gz) – ohne Python beim Anwender

Baut den Aufnahme-Client mit **PyInstaller** zu einem Programm, das auf dem
Zielrechner **kein Python** braucht: Doppelklick auf `SmemoAufnahme.exe`
(Windows) bzw. `./SmemoAufnahme` (Linux) – fertig.

| Paket | Inhalt | Für wen |
|---|---|---|
| `SmemoAufnahme-windows-x64.zip` | Ordner mit `SmemoAufnahme.exe`, `LIESMICH.txt` und `_internal\` (Bibliotheken, Tcl/Tk) | dauerhafte Nutzung, schneller Start |
| `SmemoAufnahme-windows-x64-einzeldatei.zip` | **eine einzige** `SmemoAufnahme.exe` + `LIESMICH.txt` | „einfach draufklicken", USB-Stick |
| `SmemoAufnahme-linux-x64.tar.gz` | Ordner mit `SmemoAufnahme`, `LIESMICH.txt`, Bibliotheken | Linux-Desktop |

Alle Pakete sind **portabel**: `portable.txt` neben dem Programm sorgt dafür,
dass Einstellungen, Aufnahmen und Protokoll im Ordner `data` **neben** der
Anwendung liegen (`recorder.json`, `recordings/`, `client.log`). Es wird nichts
installiert – kein Dienst, kein Registry-Eintrag, kein Admin-Recht.

## Lokal bauen

**Windows**

```powershell
powershell -ExecutionPolicy Bypass -File packaging\build-exe.ps1
# Beides (Ordner-ZIP + Einzeldatei), Ausgabe unter dist\
powershell -ExecutionPolicy Bypass -File packaging\build-exe.ps1 -Variant Einzeldatei
```

Das Skript legt bei Bedarf `.build-venv` an (eigene Python-Umgebung im
Projektordner), installiert `client[mic,apps,dev]` und `pyinstaller` und ruft
`packaging/build.py` auf. Test des Ergebnisses:

```powershell
powershell -ExecutionPolicy Bypass -File packaging\smoke-test.ps1
```

**Linux**

```bash
python3 -m venv .build-venv
. .build-venv/bin/activate
pip install "./client[mic,dev]" pyinstaller
python packaging/build.py            # dist/SmemoAufnahme + dist/*.tar.gz
./packaging/smoke-test.sh            # braucht xvfb (sudo apt install xvfb)
```

**Direkt (ohne Hülle)**

```bash
python packaging/build.py                  # Ordner-Paket + Archiv
python packaging/build.py --onefile        # Einzeldatei + ZIP
python packaging/build.py --console        # Diagnose-Variante mit Konsole
python packaging/build.py --no-archive     # nur nach dist/ bauen
```

Wichtig: Der Build muss **auf der Zielplattform** laufen – PyInstaller kann
nicht für ein anderes Betriebssystem bündeln.

## Automatisch auf GitHub (kostenlos)

`.github/workflows/client-exe.yml` baut bei jedem Push auf `main` und bei Pull
Requests beide Plattformen und legt die Pakete als Artefakt ab. Bei einem
**Tag `v*`** werden sie zusätzlich als Release-Assets angehängt:

```bash
# Version an zwei Stellen erhöhen (pyproject.toml und __init__.py), dann:
git tag v0.6.0
git push origin v0.6.0
```

### Dev-Pre-Release (nur `dev`)

Ein Vorab-Release für den Branch `dev` bekommt einen Tag mit `-dev`:

```bash
git tag v0.6.0-dev.2
git push origin v0.6.0-dev.2
```

Der Workflow hängt die Pakete an ein **Pre-Release**; es erscheint nicht als
„Latest“ und `main` bleibt unverändert. Der Tag existiert nur auf `dev`, solange
`main` nicht bis dorthin weitergeschoben wird. GitHub-Releases selbst sind
repo-weit sichtbar – gemeint ist hier die Trennung des Tags/Commits vom Branch
`main`; herunterladbar ist das Dev-Paket über die Release-Seite.

* Öffentliches Repository → GitHub Actions ist **unbegrenzt kostenlos**
  (auch Windows-Runner). Privat: 2.000 Minuten/Monat im Free-Plan, Windows
  zählt doppelt.
* Stabiler Download-Link (ohne Version im Dateinamen):
  `https://github.com/smemo-app/smemo-client/releases/latest/download/SmemoAufnahme-windows-x64.zip`
  bzw. `…-einzeldatei.zip` und `…linux-x64.tar.gz`.
* Artefakte am Workflow-Lauf bleiben 90 Tage, Release-Assets dauerhaft.

## Was im Paket landet

`packaging/build.py` setzt die Stellschrauben, die für diesen Client nötig sind:

| Option | Warum |
|---|---|
| `--add-data …assets;smemo_client/assets` | Das Fenster lädt `logo.png` über `Path(__file__).parent/"assets"` |
| `--collect-data sv_ttk` | Das Sun-Valley-Theme besteht aus Tcl-/JSON-Dateien, nicht nur Python |
| `--hidden-import _cffi_backend` | `soundcard` (WASAPI/PulseAudio) ruft native Bibliotheken über cffi |
| `--hidden-import proctap` | Prozess-Audio (nur Windows), wird dynamisch importiert |
| `--exclude-module scipy`, `pytest`, … | Nicht genutzt, kostet nur Größe und Startzeit |
| `--windowed` | Sonst wäre die EXE eine Konsolenanwendung (schwarzes Fenster) |
| `--icon`, `--version-file` | Symbol + Dateiversion in den Windows-Eigenschaften |
| `portable.txt` | Aktiviert den Portabel-Modus (`smemo_client/settings.py`) |

## Grenzen und Voraussetzungen

| Thema | Details |
|---|---|
| **Linux: Audio** | `soundcard` nutzt PulseAudio (`libpulse.so.0`). Auf Desktop-Systemen mit PulseAudio oder PipeWire (pulse-Kompatibilität) vorhanden; auf Servern ohne Audiodienst gibt es keine Geräte. `libpulse0` wird nicht mitgeliefert (Systembibliothek). |
| **glibc** | Gebaut auf `ubuntu-22.04` → läuft auf Ubuntu 22.04+/24.04, Debian 12+, Fedora etc. Nicht auf älteren Distributionen (z. B. Debian 11). |
| **SmartScreen** | Die Windows-EXE ist nicht signiert → beim ersten Start ggf. „Weitere Informationen" → „Trotzdem ausführen". Ein Code-Signing-Zertifikat ist kostenpflichtig. |
| **Virenscanner** | Einzeldatei-EXEs entpacken sich beim Start und lösen häufiger Fehlalarme aus. Deshalb gibt es zusätzlich das Ordner-ZIP (robuster). |
| **CI hat keine Audio-Hardware** | Der Smoke-Test prüft Start + Protokoll (fehlende DLLs/Module), keine echte Aufnahme. Vor einem Release einmal lokal aufnehmen. |
| **Startzeit** | Einzeldatei: 2–6 s (entpackt nach `%TEMP%`), Ordner-Paket: sofort. |
| **Aktualisieren** | Neues Paket darüber entpacken, Ordner `data` behalten. Kein `pip install --upgrade` wie beim Python-Installer – dafür gibt es weiterhin `installer/`. |

## Fehlersuche

* Protokoll: `data/client.log` neben dem Programm (bei Startfehlern erscheint
  der Pfad in der Meldung).
* Konsolen-Variante bauen: `python packaging/build.py --console --suffix -Diagnose`
  – zeigt Tracebacks direkt im Fenster.
* `start.ps1`/Backend wird aus der EXE **nicht** gestartet: In einem portablen
  Paket gibt es kein Projekt (`find_project_root()` liefert `None`), außer man
  setzt `SMEMO_ROOT` explizit.
* Meldung „Backend nicht erreichbar": Server-Adresse prüfen und anmelden – der
  Client verbindet sich mit einem **entfernten** Smemo-Server.
* Portabel-Modus prüfen: `data/recorder.json` muss beim ersten Speichern
  entstehen; sonst liegt der Ordner an einem nicht beschreibbaren Ort und die
  Daten landen in `%APPDATA%\Smemo` (`~/.config/smemo`).
