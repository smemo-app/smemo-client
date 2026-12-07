# Smemo Aufnahme-Client (PC)

Nativer Aufnahme-Client für **Windows** und **Linux**: nimmt Mikrofon und/oder
Systemaudio (WASAPI-Loopback unter Windows, PulseAudio-/PipeWire-Monitor unter
Linux) auf und lädt PCM-Chunks bzw. Dateien an einen Smemo-Server hoch. Der
Client läuft bewusst **nativ** (nicht in Docker), weil Container keinen Zugriff
auf die Audio-Geräte des Hosts haben.

Transkription, Sprechererkennung und KI-Auswertung laufen auf dem Smemo-Server
(Repo **`smemo-server`**). Dieser Client verbindet sich per Adresse + API-Token.

## Enthalten

- `client/` – Python-Paket `smemo-client` (CLI + Tk-GUI, `smemo-recorder`)
- `installer/` – eigenständiger Installer (Windows PowerShell / Linux-macOS Shell)
- `scripts/make_icons.ps1` – erzeugt die Icon-Assets aus `logo/entwurf1.jpg`
- `logo/` – Logo-Vorlage für die Assets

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
Admin-Recht nötig. Beim ersten Start: **Server-Adresse** und **Zugangs-Token**
(optional ein Benutzerkonto).

Details: [`installer/README.md`](installer/README.md)

## Entwicklung / direkt starten

**Windows**

```powershell
python -m venv .venv-client
.\.venv-client\Scripts\python.exe -m pip install -e "client[mic,apps,dev]"
.\.venv-client\Scripts\python.exe -m smemo_client gui
```

**Linux / macOS**

```bash
python3 -m venv .venv-client
.venv-client/bin/python -m pip install -e 'client[mic,dev]'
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
- **Zugangs-Token**: Pflicht; steht auf dem Server in der `.env` (`SMEMO_API_TOKEN`)
- `SMEMO_API` / `SMEMO_TOKEN` (Umgebung) haben Vorrang vor `recorder.json`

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
python -m pip install -e "client[dev]"
python -m pytest            # testpaths = client/tests
```

## Lizenz

Proprietär – alle Rechte vorbehalten. Siehe [`LICENSE`](LICENSE).
