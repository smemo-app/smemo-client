# Smemo Aufnahme-Client (PC)

Nativer Aufnahme-Client für **Windows** und **Linux**: nimmt Mikrofon und/oder
Systemaudio (WASAPI-Loopback unter Windows, PulseAudio-/PipeWire-Monitor unter
Linux) auf und lädt PCM-Chunks bzw. Dateien an einen Smemo-Server hoch. Der
Client läuft bewusst **nativ** (nicht in Docker), weil Container keinen Zugriff
auf die Audio-Geräte des Hosts haben.

Transkription, Sprechererkennung und KI-Auswertung laufen auf dem Smemo-Server
(Repo **`smemo-server`**). Dieser Client verbindet sich per Adresse und
Benutzerkonto (Anmeldung mit Benutzername/Passwort, optional 2FA).

## Enthalten

- `client/` – Python-Paket `smemo-client` (CLI + Tk-GUI, `smemo-recorder`)
- `installer/` – eigenständiger Installer (Windows PowerShell / Linux-macOS Shell)
- `packaging/` – baut die portablen Pakete (Windows-EXE, Linux-`tar.gz`) samt GitHub-Actions-Workflow
- `scripts/make_icons.ps1` – erzeugt die Icon-Assets aus `logo/entwurf1.jpg`
- `logo/` – Logo-Vorlage für die Assets

## Ohne Python: portable Pakete (Windows/Linux)

Für Rechner **ohne Python** gibt es fertige Pakete – entpacken und
`SmemoAufnahme(.exe)` doppelklicken, keine Installation, kein Admin-Recht:

| Paket | Inhalt |
|---|---|
| `SmemoAufnahme-windows-x64.zip` | Ordner mit `SmemoAufnahme.exe` + Bibliotheken |
| `SmemoAufnahme-windows-x64-einzeldatei.zip` | **eine** EXE zum Draufklicken |
| `SmemoAufnahme-linux-x64.tar.gz` | Ordner mit `SmemoAufnahme` |

Die Pakete sind portabel: Adresse/Zugang, Aufnahmen und Protokoll liegen in
`data/` neben dem Programm. Sie entstehen automatisch über GitHub Actions
(Release bei Tag `v*`) – Bau und Details: [`packaging/README.md`](packaging/README.md).

## Installation (empfohlen, ohne Projektordner)

**Windows**

```powershell
powershell -ExecutionPolicy Bypass -File installer\install.ps1
```

**Linux / macOS**

```bash
./installer/install.sh
```

Der Installer legt eine eigene Python-Umgebung im Benutzerprofil an, installiert
`smemo-client` und erzeugt einen Start-Eintrag (**Smemo Aufnahme**). Kein
Admin-Recht nötig. Beim ersten Start: **Server-Adresse** und **Benutzerkonto**
(Anmeldung mit Benutzername/Passwort).

Details: [`installer/README.md`](installer/README.md)

## Entwicklung / direkt starten

**Windows**

```powershell
python -m venv .venv-client
.\.venv-client\Scripts\python.exe -m pip install -e "./client[mic,apps,dev]"
.\.venv-client\Scripts\python.exe -m smemo_client gui
```

**Linux / macOS**

```bash
python3 -m venv .venv-client
.venv-client/bin/python -m pip install -e './client[mic,dev]'
.venv-client/bin/python -m smemo_client gui
```

CLI:

```powershell
python -m smemo_client devices                              # Geräte listen
python -m smemo_client record --source split --title "Weekly" --live --speakers 3
python -m smemo_client upload C:\pfad\meeting.m4a --title "Kunde XY"
```

## Verbindung

- **Server-Adresse**: z. B. `http://192.168.1.20:8080` (oder `https://…` hinter Caddy)
- **Benutzerkonto**: Benutzername + Passwort (optional 2FA-Code). Gespeichert
  wird nur die Anmelde-Sitzung, **nie** das Passwort
- **Passwortlose Konten (Passkey)**: Anmeldung per **Geräte-Code** – die App
  zeigt einen Code, der Browser bestätigt ihn nach der Passkey-Anmeldung
- **App-Sperre** (Standard an): Beim Start und nach 4 h ohne Aktivität wird
  gesperrt; der Fensterinhalt wird unscharf abgedeckt. Entsperrt wird mit dem
  Passwort oder – optional – mit einer PIN (min. 6 Ziffern); zuerst wird der
  Entsperr-Weg gewählt, damit PIN- und Passwortfeld nie gleichzeitig sichtbar
  sind. Eine laufende Aufnahme läuft weiter. Konto, 2FA und Passwort gibt es
  **nur online** im Browser
- `SMEMO_API` / `SMEMO_USER` (Umgebung) haben Vorrang vor `recorder.json`

Gespeichert wird unter `%APPDATA%\Smemo\recorder.json` (Windows),
`~/.config/smemo/recorder.json` (Linux) bzw. `~/Library/Application Support/Smemo`.

## Aufnahmequellen

| `--source` | Spuren | Sprecherlogik im Backend |
|---|---|---|
| `mic` | Mikrofon | eine Spur → „Ich“ |
| `system` | Systemaudio | Diarization aller Stimmen |
| `split` | Mikro **und** System getrennt | Mikro = „Ich“, System = Diarization |
| `mix` | Mikro + System gemischt | Diarization auf dem Mix |

`split` ist der Standard, weil die Sprecherzuordnung damit am stabilsten ist.

## Tests

```bash
python -m pip install -e "./client[dev]"
python -m pytest            # testpaths = client/tests
```

## Lizenz

Proprietär – alle Rechte vorbehalten. Siehe [`LICENSE`](LICENSE).
