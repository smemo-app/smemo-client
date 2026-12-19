# Smemo Client (nativ)

Nimmt **Mikrofon** und/oder **Systemaudio** (WASAPI-Loopback unter Windows,
PulseAudio-Monitor unter Linux) auf und streamt PCM-Chunks an die Smemo-API.
Der Client läuft bewusst **nativ** (nicht in Docker), weil Container keinen Zugriff
auf die Audio-Geräte des Hosts haben.

## Zwei Betriebsarten

| Betrieb | Start | Zugang |
|---|---|---|
| **Eigenständiges Programm** (empfohlen für Anwender) | Startmenü „Smemo Aufnahme“ bzw. `smemo-recorder` | beim ersten Start eintragen, danach gespeichert |
| **Im Projekt** (Entwicklung/Debug) | `scripts/gui.cmd` / Launcher im Repo `smemo-server` | `.env` / `SMEMO_API` + `SMEMO_USER` |

### Eigenständiges Programm + Installer

```powershell
powershell -ExecutionPolicy Bypass -File installer\install.ps1    # Windows
./installer/install.sh                                            # Linux/macOS
```

Der Installer legt eine eigene Python-Umgebung im Benutzerprofil an
(`%LOCALAPPDATA%\SmemoRecorder` bzw. `~/.local/share/SmemoRecorder`), installiert
`smemo-client` hinein und erzeugt einen Start-Eintrag. Kein Admin-Recht nötig.
Details: [`installer/README.md`](../installer/README.md).

### Fertige Pakete ohne Python (portabel)

Unter [Releases](https://github.com/smemo-app/smemo-client/releases/latest)
liegen fertige Pakete – ohne Python auf dem Zielrechner:

* `SmemoAufnahme-windows-x64.zip` – Ordner mit `SmemoAufnahme.exe` (schneller Start)
* `SmemoAufnahme-windows-x64-einzeldatei.zip` – **eine** EXE zum Draufklicken
* `SmemoAufnahme-linux-x64.tar.gz` – entpacken, `./SmemoAufnahme` starten

Entpacken und starten genügt: keine Installation, kein Admin-Recht. Die Pakete
sind portabel und legen Adresse/Zugang, Aufnahmen und Protokoll in `data/`
neben dem Programm ab. Bau und Automatik (GitHub Actions, Release bei Tag `v*`):
[`packaging/README.md`](../packaging/README.md).


**Erster Start:** Dialog für **Server-Adresse** und **Benutzerkonto**
(Benutzername + Passwort, optional 2FA).

* Adresse: `http://192.168.1.20:8080` (oder `https://…` hinter Caddy)
* Benutzerkonto: Anmeldung mit Benutzername und Passwort. Das Passwort wird
  **nicht** gespeichert – nur die Anmelde-Sitzung (Bearer). Läuft die Sitzung
  ab, meldet sich das Programm erneut.
* **2FA-Code** (optional): nur nötig, wenn im Web-Konto unter *Sicherheit* eine
  Zwei-Faktor-Authentifizierung aktiviert wurde. Der 6-stellige Code aus der
  Authenticator-App wird ebenfalls **nicht** gespeichert.
* **Kein gemeinsamer Zugangs-Token:** Ein solcher Token existiert serverseitig
  nicht mehr; der Zugang läuft ausschließlich über das Benutzerkonto.

Gespeichert wird in:

| System | Datei |
|---|---|
| Windows | `%APPDATA%\Smemo\recorder.json` (Aufnahmen: `…\Smemo\recordings`) |
| macOS | `~/Library/Application Support/Smemo/recorder.json` |
| Linux | `~/.config/smemo/recorder.json` (`$XDG_CONFIG_HOME`) |

Überschreiben: `SMEMO_RECORDER_CONFIG=<Pfad>`. Die Umgebungsvariablen `SMEMO_API`
und `SMEMO_USER` haben **Vorrang** – so startet der Launcher das Fenster zum
Debuggen. Änderungen im Fenster über den Knopf **Einstellungen** (oder
`smemo-recorder --settings`).

## Zugangsdaten und Aufnahmen

**Zugangsdaten getrennt:** `recorder.json` enthält nur Adresse, Benutzername,
CA-Pfad und die Aufnahme-Verschlüsselung. Das Anmelde-Token liegt in
`recorder.secrets` daneben – unter Windows per **DPAPI** geschützt (nur
das angemeldete Konto kann es lesen), unter Linux/macOS als Datei mit Rechten
`0600`. Ältere Installationen mit Token im Klartext werden beim Start automatisch
umgezogen.

**Aufnahmen verschlüsseln (optional):** Der Installer fragt einmalig
(„Lokale Aufnahmen verschlüsseln?“), unbeaufsichtigt über
`SMEMO_ENCRYPT_RECORDINGS=1|0` bzw. `-EncryptRecordings`/`-NoEncryptRecordings`.
Danach entscheidet die Einstellung im Programm (Häkchen im Einrichtungsdialog).
Wird das Häkchen umgestellt, werden **vorhandene** Aufnahmen mit umgestellt
(aktivieren = verschlüsseln, deaktivieren = entschlüsseln) – mit Rückfrage und
Fortschrittsbalken. Bricht man die Rückfrage ab, bleibt die Einstellung
unverändert.

```powershell
smemo-client recordings encryption on     # einschalten (gilt für neue Aufnahmen)
smemo-client recordings encryption off
smemo-client recordings encryption status
smemo-client recordings seal .\recordings # vorhandene Dateien nachträglich versiegeln
smemo-client recordings open .\recordings\session\mic.wav   # Klartext-Kopie erzeugen
```

Verschlüsselt wird mit AES-256-GCM (Chunks zu 1 MiB); der Schlüssel liegt in der
geschützten Ablage. Wichtig: **ohne `recorder.secrets` sind verschlüsselte
Aufnahmen nicht mehr lesbar** – die Datei wie eine Schlüsseldatei behandeln.
`smemo-client record --encrypt-recordings` / `--no-encrypt-recordings` überstimmt
die Einstellung für einen Lauf.

> **Benutzerkonten:** Der Zugriff läuft ausschließlich über ein Benutzerkonto.
> Ein gemeinsamer Zugangs-/API-Token existiert nicht mehr; ohne gültige Sitzung
> liefert der Server `401`. Der Client meldet sich deshalb mit Benutzername und
> Passwort an (die Sitzung wird gespeichert).

Der automatische Backend-Start (Projektordner/Launcher) lässt sich mit
`SMEMO_ALLOW_BACKEND_AUTOSTART=0` abschalten – sinnvoll, wenn `SMEMO_ROOT` auf
einen fremden oder unsicheren Ordner zeigen könnte.

## HTTPS & Zertifikate

* **Öffentliches Zertifikat** (Let's Encrypt, echte Domain): nichts zu tun – der
  Client prüft gegen den Zertifikatsspeicher des Systems (`truststore`), sonst
  gegen `certifi`.
* **Eigene CA** (`smemo.local`, private IP): CA einmalig im System-Speicher
  installieren (wie beim Browser) **oder** im Client hinterlegen –
  `smemo-client trust --ca <pfad>/smemo-ca.crt` (baut ein Kombi-Bundle aus
  öffentlichen Wurzeln + eigener CA), `SMEMO_CA_BUNDLE=<pfad>` oder das Feld
  „CA-Datei" im Einrichtungsdialog.
* Die Verbindung bleibt **immer** geprüft (kein unsicheres Zulassen). Zertifikats-
  fehler werden im Klartext gemeldet (CA unbekannt / Name passt nicht / abgelaufen).

Schritt für Schritt für **Windows und Linux** (installieren, prüfen, Fehler deuten):
[`docs/TLS.md`](docs/TLS.md).

## Installation im Projekt (Entwicklung)

```powershell
python -m venv .venv-client
.\.venv-client\Scripts\python.exe -m pip install -e ./client
```

## Befehle

```powershell
# Geräte auflisten (inkl. Loopback-Geräte)
python -m smemo_client devices

# Backend-Erreichbarkeit prüfen
python -m smemo_client health --api http://127.0.0.1:8080

# Aufnahme: Mikro + System getrennt (empfohlen)
python -m smemo_client record --source split --title "Weekly" --live --speakers 3

# Nur Systemaudio / nur Mikro / beides gemischt
python -m smemo_client record --source system
python -m smemo_client record --source mic
python -m smemo_client record --source mixed

# Zeitlich begrenzt (z. B. 60 s), ohne Upload (nur lokale WAV-Datei)
python -m smemo_client record --source split --duration 60 --no-upload --out-dir .\recordings

# Datei-Upload (mit Sprecher-Vorgabe, 0 = automatisch)
python -m smemo_client upload C:\pfad\meeting.m4a --title "Kunde XY" --speakers 2

# Ohne Audio-Hardware testen: WAV-Datei "live" einspielen
python -m smemo_client record --simulate C:\pfad\test.wav --source mic --duration 6

# Konto: anmelden (mit 2FA), Status, abmelden
python -m smemo_client login --username anna --password "Mindestens10Zeichen" --totp 123456
python -m smemo_client whoami
python -m smemo_client logout

# 2FA verwalten (nach dem Login)
python -m smemo_client totp status
python -m smemo_client totp setup            # Secret + otpauth://-URI ausgeben
python -m smemo_client totp enable 123456
python -m smemo_client totp disable          # fragt Passwort (+ Code) ab

# Passwort ändern (beendet die Sitzung; danach neu anmelden)
python -m smemo_client password change
python -m smemo_client logins --limit 20
```

## Aufnahme-Fenster (GUI)

```powershell
smemo-recorder                       # installiertes Programm (ohne Konsole)
python -m smemo_client gui           # Fenster mit Quellenauswahl und Pegeln
python -m smemo_client gui --no-preview   # ohne automatische Pegel-Vorschau
python -m smemo_client gui --settings     # Einrichtung/Änderung der Verbindung
```

Das Fenster (`smemo_client/gui.py`, Tkinter mit Sun-Valley-Design) verbindet sich
mit dem Backend (startet es in einem Projektordner – Repo `smemo-server` – bei Bedarf über `scripts/start.ps1`), listet Mikrofone,
Ausgänge und Anwendungen und ist **ausschließlich zum Aufnehmen** da:

* **Hinzufügen** von Mikrofonen, **Ausgängen** (Loopback) und **Programmen**
  (Prozess-Audio, nur Windows – erkennt z. B. Teams); mehrere Einträge je Gruppe
  werden gemischt, Mikrofon und System/Programm bleiben getrennte Spuren,
* **Pegelanzeige** je Quelle als runder Balken mit Spitzenhalter und dB-Wert
  (Vorhören im Leerlauf, live während der Aufnahme),
* **Start / Pause / Stopp** inklusive Titel, Sprache, Sprecherzahl und Live-Vorschau.
  Während der Aufnahme sind Titel, Sprache und Sprecher gesperrt (nicht änderbar),
* **Quellen werden gemerkt:** Mikrofon, Ausgang und Programm bleiben über den
  Neustart erhalten. Ein Programm, das gerade nicht läuft, wird als
  „nicht verfügbar“ angezeigt; „Apps ↻“/„Geräte ↻“ prüfen neu und übernehmen es,
  sobald es wieder da ist,
* **Protokoll** unten ist standardmäßig eingeklappt und per Knopf aufklappbar,
* **Konto (online)** (Knopf im Kopfbereich): öffnet die Konto-Seite `/users` im
  Browser. Konto, Passwort, 2FA und Anmeldeverlauf gibt es **nur noch online** –
  dieselben Funktionen wie in der Web-App,
* **App-Sperre** (Standard **an**): Beim Start und nach **4 Stunden ohne
  Aktivität** wird die Oberfläche gesperrt; der Fensterinhalt wird dabei
  **unscharf abgedeckt** (nicht mehr lesbar). Entsperrt wird mit dem Passwort
  (Benutzername + Passwort, optional 2FA) oder – falls gesetzt – mit einer
  **PIN** (mindestens 6 Ziffern, verdeckte Eingabe). Zuerst wird gewählt,
  womit entsperrt werden soll; erst danach erscheint das passende Eingabefeld –
  PIN- und Passwortfeld sind nie gleichzeitig sichtbar. Eine **laufende Aufnahme
  läuft dabei im Hintergrund weiter**. Der Knopf **Sperren** sperrt sofort.
  Ein-/ausschalten und PIN setzen unter **Einstellungen**; jede Änderung wird mit
  dem Passwort oder – bei passwortlosen Konten – über die Browser-Anmeldung
  (Geräte-Code) bestätigt und liegt in der geschützten Ablage – sie lässt sich
  **nicht** über `recorder.json` umgehen,
* **Darstellung** unter **Einstellungen**: Oberflächensprache (Deutsch/Englisch)
  und Design (System/Hell/Dunkel). „System“ folgt dem Betriebssystem; zusätzlich
  lässt sich das Design zum Start mit `SMEMO_GUI_THEME=dark|light` erzwingen.

> **Hinweis:** Chat und Aufnahmen-Verwaltung laufen **nur im Browser**. Für ein
> passwortloses Konto (Passkey) meldet sich die App über einen **Geräte-Code**
> an: Der Browser erledigt die Passkey-Anmeldung und gibt die Sitzung an die App
> zurück (siehe unten).

Sprache: „automatisch erkennen“ (Standard), Deutsch, **Schweizerdeutsch (Mundart)**,
Englisch, Französisch, Italienisch, … `gsw` wird serverseitig auf Deutsch mit
Mundart-Prompt abgebildet; die erkannte Sprache samt Dialekt-Einschätzung steht
danach auf der Session-Seite.

Die Projekt-Startskripte (`scripts/gui.cmd`/`scripts/gui.ps1`, `.venv-client`, Backend,
optionales `proc-tap`) liegen im Repo `smemo-server`. Im eigenständigen
Betrieb richtet der Installer bzw. der Einstellungsdialog alles ein.

### Programm-Audio (nur Windows)

```powershell
.\.venv-client\Scripts\python.exe -m pip install "./client[apps]"   # proc-tap
```

`proc-tap` nutzt WASAPI-Process-Loopback (Windows 10 2004+, 48 kHz/Stereo wird auf
16 kHz/Mono gewandelt). Fehlt das Paket, blendet die GUI nur die Programm-Auswahl aus.

## Anmeldung

Der Client meldet sich mit einem **Benutzerkonto** an (`login` mit Benutzername und
Passwort, optional 2FA-Code); gespeichert wird nur die Anmelde-Sitzung. Einen
gemeinsamen Zugangs-Token gibt es nicht mehr:

```powershell
python -m smemo_client login --username anna --password "Mindestens10Zeichen"
```

Das **installierte Programm** merkt sich Adresse und Benutzer in
`recorder.json` (siehe oben); `--config <Pfad>` bzw. `SMEMO_RECORDER_CONFIG`
wählt eine andere Datei.

## Aufnahmequellen

| `--source` | Spuren | Sprecherlogik im Backend |
|---|---|---|
| `mic` | Mikrofon | eine Spur → „Ich“ |
| `system` | Systemaudio | Diarization aller Stimmen |
| `split` | Mikro **und** System getrennt | Mikro = „Ich“, System = Diarization |
| `mix` | Mikro + System gemischt | Diarization auf dem Mix |

`split` ist der Standard, weil die Sprecherzuordnung damit am stabilsten ist
(lokale Stimme ist eindeutig, Remote-Stimmen werden getrennt).

## Sprecherzahl vorgeben

Mit `--speakers N` (bzw. `scripts/record.ps1 -Speakers N`) sagst du dem Backend vorab, wie
viele Personen sprechen – **dich eingerechnet**. Das ist der stärkste Hebel für eine
stabile Sprechertrennung. `0`/weglassen = automatische Erkennung. Bei `--source split`
wird die Zahl für die System-Spur um eins reduziert (Mikrofon gilt als „Ich“).

## Chunk-Protokoll

* Format: `int16` little-endian, mono, 16 kHz
* Chunk-Größe: 5 s (`--chunk-seconds`), Upload per `POST /api/capture/sessions/{id}/chunks?track=&seq=`
* `seq` ist monoton; bei Konflikt (409) bricht der Client mit Fehlermeldung ab
  (kein stilles Verwerfen von Audio)
* Lokales Backup: jede Spur wird zusätzlich als `.pcm` und am Ende als `.wav` unter
  `--out-dir` gespeichert (Standard: `./recordings/<session>/`)
