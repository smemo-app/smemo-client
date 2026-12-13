# Smemo Aufnahme – Installer (eigenständiges Programm)

Installiert den Aufnahme-Client **ohne Projektordner** im Benutzerprofil. Kein
Admin-Recht, kein Docker, keine `.env` – nur Python 3.10+ auf dem Rechner.

## Windows

```powershell
powershell -ExecutionPolicy Bypass -File installer\install.ps1
```

Optionen:

| Parameter | Bedeutung |
|---|---|
| `-Source <Ordner>` | Client-Quelle (Standard: `..\client`) |
| `-Python <Pfad>` | Interpreter für die Umgebung (Standard: automatische Prüfung) |
| `-Extras "mic,apps"` | Zusatzpakete (`mic` = sounddevice, `apps` = Prozess-Audio; Standard beide) |
| `-NoDesktop` | keine Desktop-Verknüpfung |
| `-EncryptRecordings` | lokale Aufnahmen verschlüsseln (ohne Angabe wird gefragt) |
| `-NoEncryptRecordings` | Aufnahmen im Klartext lassen (ohne Angabe wird gefragt) |
| `-CheckOnly` | nur prüfen, welches Python verwendet würde (keine Installation) |

Der Installer **prüft jeden Python-Kandidaten wirklich** (`-c "import sys, venv; …"`):
`py`, `python`, `python3`, die vom `py`-Launcher gemeldeten Pfade und die üblichen
Installationsorte. Ein Eintrag im PATH genügt nicht, denn `py.exe` ohne installiertes
Python meldet „No installed Python found!" und der Microsoft-Store-Alias meldet
„Python was not found" – beides sind nur Platzhalter.

```powershell
powershell -ExecutionPolicy Bypass -File installer\install.ps1 -CheckOnly
# Python:    python (Version 3.13)
```

Ergebnis:

* `%LOCALAPPDATA%\SmemoRecorder\.venv` – eigene Python-Umgebung
* `%LOCALAPPDATA%\SmemoRecorder\.venv\Scripts\smemo-recorder.exe` – das Programm
* Startmenü **Smemo Aufnahme** (+ Desktop-Verknüpfung)
* `%LOCALAPPDATA%\SmemoRecorder\uninstall.ps1`

## Linux / macOS

```bash
./installer/install.sh              # Quelle: ../client
./installer/install.sh /pfad/client # andere Quelle
```

Ergebnis: `~/.local/share/SmemoRecorder/venv`, Start-Eintrag
`~/.local/share/applications/smemo-recorder.desktop` (Linux) bzw.
`~/Applications/Smemo Aufnahme.command` (macOS), Symlink `~/.local/bin/smemo-recorder`.

## Erster Start

Der Client fragt einmalig:

1. **Server-Adresse** – z. B. `http://192.168.1.20:8080` oder `https://smemo.example.org`
2. **Zugangs-Token** – **Pflichtfeld**; steht auf dem Server in der `.env`
   (`SMEMO_API_TOKEN`, Anzeige z. B. mit `scripts/show-token.ps1`)
3. optional **Benutzername + Passwort**, wenn Aufnahmen einem Benutzerkonto
   zugeordnet werden sollen (`SMEMO_MULTI_USER=true`). Das Passwort wird **nicht**
   gespeichert, nur die Anmelde-Sitzung; läuft sie ab, meldet sich das Programm neu an.

„Verbindung testen“ prüft Erreichbarkeit und Zugang, bevor gespeichert wird.

Ablage: `%APPDATA%\Smemo\recorder.json`, Aufnahmen unter `%APPDATA%\Smemo\recordings`
(Linux/macOS: `~/.config/smemo` bzw. `~/Library/Application Support/Smemo`).

## Eigene Server-Zertifikate (HTTPS)

Ein **öffentliches** Zertifikat (Let's Encrypt, echte Domain) funktioniert ohne
Einrichtung. Nur bei einer **eigenen CA** (z. B. `https://smemo.local:8443`) muss
die `smemo-ca.crt` dem Client bekannt sein:

* im **System-Zertifikatsspeicher** installieren (wie beim Browser), oder
* im Client hinterlegen: `smemo-client trust --ca <pfad>\smemo-ca.crt`
  (Kombi-Bundle), `SMEMO_CA_BUNDLE=<pfad>`, oder das Feld **„CA-Datei"** im
  Einrichtungsdialog (leer = öffentliche Zertifikate).

Anleitung mit Prüf- und Fehlerhilfen für Windows **und** Linux:
[`client/docs/TLS.md`](../client/docs/TLS.md).

## Ändern und Entfernen

```powershell
powershell -ExecutionPolicy Bypass -File installer\uninstall.ps1          # entfernen
powershell -ExecutionPolicy Bypass -File installer\uninstall.ps1 -Purge   # + Zugangsdaten
./installer/uninstall.sh [--purge]                                        # Linux/macOS
```

Adresse/Zugang ändern: im Fenster **Einstellungen** oder `smemo-recorder --settings`.

## „Kein nutzbares Python 3.10+ gefunden"

Der Installer listet dann auf, was er geprüft hat, z. B.:

```
Geprüfte Python-Aufrufe:
  - py -3 (nicht nutzbar)
  - python (nicht nutzbar)
Kein nutzbares Python 3.10+ gefunden.
```

Typische Ursachen:

| Meldung | Ursache | Lösung |
|---|---|---|
| `No installed Python found!` | `py.exe` ist da, aber kein Python installiert | Python 3.10+ von python.org installieren (**„Add python.exe to PATH"** anhaken) |
| `Python was not found; … Microsoft Store` | `python.exe` ist nur der Store-Platzhalter | Python installieren **oder** Store-App „Python 3.x" installieren |
| `py -3` schlägt fehl, `py` geht | Launcher findet Version 3 nicht | Installer nimmt automatisch den nächsten Kandidaten |
| gar nichts | Python liegt außerhalb der geprüften Orte | Pfad direkt angeben: `-Python "C:\Program Files\Python313\python.exe"` |

Nachsehen, was vorhanden ist:

```powershell
py -0p            # alle vom Launcher gefundenen Interpreter
where python      # alle python.exe im PATH
```

Vor der Installation prüfen, ohne etwas zu ändern:

```powershell
powershell -ExecutionPolicy Bypass -File installer\install.ps1 -CheckOnly
```

## Wenn beim Start „nichts passiert"

Das Programm läuft ohne Konsole (`pythonw`). Jeder Start wird deshalb protokolliert:

```
%APPDATA%\Smemo\client.log      (Linux/macOS: ~/.config/smemo bzw. ~/Library/…/Smemo)
```

Dort steht z. B. `Start: Python …`, `Tkinter gestartet`, `Fenster aufgebaut` – oder
eben der Fehler samt Traceback. Zusätzlich legt der Installer eine zweite
Startmenü-Verknüpfung **„Smemo Aufnahme (Diagnose)"** an: sie startet das Programm
mit Konsole, Fehlermeldungen sind dann direkt sichtbar. Bei einem Startfehler
erscheint außerdem ein Hinweisfenster mit dem Pfad zum Protokoll.

| Beobachtung | Ursache / Lösung |
|---|---|
| `RuntimeError: main thread is not in main loop` | Tk-Variablen wurden in einem Hintergrund-Thread gelesen (behoben in v0.5.3: Felder werden vor dem Start des Workers gelesen). Zweiter Fall – ein zusätzlicher Tk-Interpreter in der Fehleranzeige – ebenfalls behoben |
| Fenster erscheint nicht, Protokoll endet nach `Tkinter gestartet` | Einrichtungs-Dialog wurde verdeckt – seit v0.5.1 wird er mittig und im Vordergrund geöffnet |
| Protokoll fehlt komplett | Programm wurde nie gestartet (falsche Verknüpfung) → `install.ps1` erneut ausführen |
| `Startfehler: …` im Protokoll | Zeile an die Entwicklung geben; Konsole über die Diagnose-Verknüpfung nutzen |
| Adresse „vergessen" | `recorder.json` wurde mit BOM gespeichert/editiert – wird seit v0.5.1 korrekt gelesen |

## Icon / Logo

Das Logo liegt als `logo/entwurf1.jpg` im Projekt. Daraus entstehen die Assets:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\make_icons.ps1
# client\smemo_client\assets\logo.png   (Fenster + Taskleiste)
# client\smemo_client\assets\smemo.ico  (Startmenü-/Desktop-Verknüpfung, 7 Größen)
```

Das Fenster-Symbol setzt das Programm selbst (`wm iconphoto`), die Verknüpfungen
bekommen die `.ico`-Datei aus dem Installationsordner. Nach einer Logo-Änderung:
`make_icons.ps1` ausführen und neu installieren.

## Portable Pakete (EXE/ZIP) – ohne Python

Für Anwender, die **einfach draufklicken** wollen, gibt es fertige Pakete
(Windows: Ordner-ZIP und Einzeldatei-EXE, Linux: `tar.gz`). Bau, Automatik und
Grenzen: [`packaging/README.md`](../packaging/README.md).

| Paket | Start |
|---|---|
| `SmemoAufnahme-windows-x64.zip` | entpacken, `SmemoAufnahme.exe` doppelklicken |
| `SmemoAufnahme-windows-x64-einzeldatei.zip` | entpacken, die eine `SmemoAufnahme.exe` doppelklicken |
| `SmemoAufnahme-linux-x64.tar.gz` | entpacken, `./SmemoAufnahme` starten |

Die Pakete sind portabel (keine Installation, kein Admin-Recht, keine
Registry-Einträge) und legen Einstellungen, Aufnahmen und Protokoll in `data/`
**neben dem Programm** ab. Sie entstehen automatisch auf GitHub
(`.github/workflows/client-exe.yml`) und liegen bei einem Tag `v*` als
Release-Assets bereit.

Der Python-Installer oben bleibt die flexiblere Variante: klein,
`pip install --upgrade`-fähig und ohne Neubau aktualisierbar. Die EXE ist
dagegen der bequemere Weg für Kunden-Rechner ohne Python.


## Aufnahme im Launcher (Debuggen)

Der Weg über den Projekt-Launcher bleibt unverändert: Launcher →
**„Aufnahme-Fenster“** startet denselben Client mit `SMEMO_API`/`SMEMO_TOKEN` aus
der `.env`. Diese Umgebungswerte haben Vorrang vor `recorder.json`.
