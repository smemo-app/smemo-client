"""Leichtgewichtige Oberflächen-Übersetzung (Deutsch/Englisch).

Der Client ist auf **Deutsch** geschrieben. Dieses Modul ergänzt eine kleine
Übersetzungsschicht: :func:`tr` bekommt den deutschen Quelltext und liefert – je
nach eingestellter Sprache – die englische Fassung. Fehlt eine Übersetzung,
bleibt der deutsche Text stehen (die Oberfläche funktioniert also immer).

Die Sprache ist ein globaler Zustand (``set_language``), weil Tk-Widgets ihre
Texte beim Aufbau aus :func:`tr` beziehen. Ein Sprachwechsel wird deshalb durch
Neuaufbau der Oberfläche sichtbar.
"""

from __future__ import annotations

from typing import Any

#: Standard- und Ausweichsprache.
DEFAULT_LANGUAGE = "de"
#: Auswahl in den Einstellungen: (Klartext, Sprachcode).
LANGUAGES: tuple[tuple[str, str], ...] = (
    ("Deutsch", "de"),
    ("English", "en"),
)
LANGUAGE_LABELS = tuple(label for label, _code in LANGUAGES)
LANGUAGE_CODES = {label: code for label, code in LANGUAGES}
LANGUAGE_NAMES = {code: label for label, code in LANGUAGES}

_current = DEFAULT_LANGUAGE


def normalize_language(value: Any) -> str:
    """Beliebigen Wert auf einen bekannten Sprachcode abbilden."""
    code = str(value or "").strip().lower()
    return code if code in LANGUAGE_NAMES else DEFAULT_LANGUAGE


def get_language() -> str:
    return _current


def set_language(value: Any) -> str:
    """Sprache setzen (global); Rückgabe des tatsächlich gesetzten Codes."""
    global _current
    _current = normalize_language(value)
    return _current


def tr(text: str) -> str:
    """Deutschen Quelltext übersetzen (fehlende Einträge bleiben deutsch)."""
    if _current == "de":
        return text
    return _EN.get(text, text)


#: Übersetzungskatalog: deutscher Quelltext -> englische Fassung.
#: Platzhalter in ``str.format``-Schreibweise werden 1:1 übernommen.
_EN: dict[str, str] = {
    # -- Allgemein / Marke ------------------------------------------------
    "Smemo Aufnahme": "Smemo Recording",
    "stumm": "muted",
    "an": "on",
    "aus": "off",
    "System": "System",
    "Hell": "Light",
    "Dunkel": "Dark",
    # -- Hauptfenster: Kopfzeile -----------------------------------------
    "● verbinde …": "● connecting …",
    "● verbunden – {detail}": "● connected – {detail}",
    "● nicht verbunden – {detail}": "● not connected – {detail}",
    "Ergebnisse": "Results",
    "Neu verbinden": "Reconnect",
    "Einstellungen": "Settings",
    "Sperren": "Lock",
    "Konto (online)": "Account (online)",
    # -- Quellen ----------------------------------------------------------
    "AUFNAHME-QUELLEN": "RECORDING SOURCES",
    "Einfacher Modus": "Simple mode",
    "Apps ↻": "Apps ↻",
    "Geräte ↻": "Devices ↻",
    "Mikrofon": "Microphone",
    "Ausgang": "Output",
    "Programm": "Application",
    "Hinzufügen": "Add",
    "MIKROFON": "MICROPHONE",
    "AUSGANG": "OUTPUT",
    "PROGRAMM": "APPLICATION",
    "Standard-Mikrofon (automatisch)": "Default microphone (automatic)",
    "Standard-Ausgang (Loopback, automatisch)": "Default output (loopback, automatic)",
    "Ausgang = alles, was ein Ausgabegerät abspielt (Windows-Loopback). "
    "Programm = nur der Ton einer Anwendung (z. B. Teams). "
    "Mikrofon und System/Programm bleiben getrennte Spuren.": (
        "Output = everything played by an output device (Windows loopback). "
        "Application = only one app's audio (e.g. Teams). "
        "Microphone and system/app stay separate tracks."
    ),
    "Noch keine Quelle hinzugefügt – oben auswählen und „Hinzufügen“ klicken.": (
        "No source added yet – choose one above and click “Add”."
    ),
    "nicht verfügbar – läuft die Anwendung? (Geräte ↻ / Apps ↻)": (
        "not available – is the application running? (Devices ↻ / Apps ↻)"
    ),
    "Programm-Audio ist nicht verfügbar: {detail} Ausgänge und Mikrofon funktionieren normal.": (
        "Application audio is not available: {detail} Outputs and microphone work as usual."
    ),
    "Bitte zuerst einen Eintrag auswählen (ggf. Liste aktualisieren).": (
        "Please select an entry first (refresh the list if needed)."
    ),
    "„{name}“ ist bereits hinzugefügt.": "“{name}” is already added.",
    "„{name}“ ist derzeit nicht verfügbar – läuft die Anwendung?": (
        "“{name}” is currently not available – is the application running?"
    ),
    # -- Einfach-Modus ----------------------------------------------------
    "Alles ist vorbereitet: Standard-Mikrofon und Standard-Ausgang sind "
    "automatisch gewählt. Nur Häkchen setzen, was NICHT aufgenommen werden "
    "soll – dann „Aufnahme starten“.": (
        "Everything is ready: the default microphone and output are selected "
        "automatically. Just tick what should NOT be recorded – then “Start "
        "recording”."
    ),
    "Geräte prüfen": "Check devices",
    "Systemton": "System audio",
    "wird ermittelt …": "detecting …",
    "nicht aufnehmen": "do not record",
    "   (stumm – wird nicht aufgenommen)": "   (muted – not recorded)",
    "Alles stumm": "All muted",
    "Mikrofon und Systemton stehen auf „nicht aufnehmen“. Bitte mindestens "
    "eines aktivieren.": (
        "Microphone and system audio are set to “do not record”. Please enable "
        "at least one."
    ),
    "Keine Quelle": "No source",
    "Bitte zuerst ein Mikrofon, einen Ausgang oder ein Programm hinzufügen.": (
        "Please add a microphone, an output or an application first."
    ),
    "Nicht verbunden": "Not connected",
    "Das Backend ist nicht erreichbar. Bitte „Neu verbinden“ wählen.": (
        "The backend is not reachable. Please choose “Reconnect”."
    ),
    # -- Optionen ---------------------------------------------------------
    "OPTIONEN": "OPTIONS",
    "Titel": "Title",
    "Sprache": "Language",
    "Sprecher": "Speakers",
    "(0 = automatisch)": "(0 = automatic)",
    "Live-Vorschau": "Live preview",
    "Pegel-Vorschau": "Level preview",
    "● Aufnahme starten": "● Start recording",
    "■ Stoppen": "■ Stop",
    "bereit": "ready",
    "Aufnahme läuft": "Recording in progress",
    "Aufnahme wird beendet …": "Finishing recording …",
    "Pausiert – es wird nichts aufgenommen": "Paused – nothing is being recorded",
    # -- Protokoll --------------------------------------------------------
    "PROTOKOLL": "LOG",
    "Protokoll anzeigen": "Show log",
    "Protokoll ausblenden": "Hide log",
    # -- Protokollmeldungen ----------------------------------------------
    "Ablage: {path}": "Storage: {path}",
    "Backend-Ziel: {url}": "Backend target: {url}",
    "Anmeldung: Benutzerkonto {user}": "Sign-in: user account {user}",
    "Anmeldung: keine Sitzung – bitte über „Einstellungen“ anmelden.": (
        "Sign-in: no session – please sign in via “Settings”."
    ),
    "Design: {theme} ({mode})": "Theme: {theme} ({mode})",
    "Einfach-Modus: {note}": "Simple mode: {note}",
    "Einfach-Modus aktiv: Mikrofon {mic}, Systemton {system}": (
        "Simple mode active: microphone {mic}, system audio {system}"
    ),
    "Einfach-Modus: Windows-Standard geändert – neue Geräte übernommen.": (
        "Simple mode: Windows default changed – new devices applied."
    ),
    "Einfach-Modus: Geräteprüfung fehlgeschlagen ({error})": (
        "Simple mode: device check failed ({error})"
    ),
    "Frage Audio-Geräte ab …": "Querying audio devices …",
    "Geräteabfrage fehlgeschlagen: {error}": "Device query failed: {error}",
    "Geräte: {mic} Mikrofone, {system} Ausgänge/Loopback": (
        "Devices: {mic} microphones, {system} outputs/loopback"
    ),
    "Suche Anwendungen für Prozess-Audio …": (
        "Searching applications for process audio …"
    ),
    "Anwendungen konnten nicht gelesen werden: {error}": (
        "Applications could not be read: {error}"
    ),
    "Programm-Audio nicht verfügbar: {detail}": (
        "Application audio not available: {detail}"
    ),
    "Programme: {count} Anwendungen ({detail})": (
        "Applications: {count} apps ({detail})"
    ),
    "Aufnahme-Quellen: {sources}": "Recording sources: {sources}",
    "Aufnahme startet ({source}) – Titel: {title}": (
        "Recording starts ({source}) – title: {title}"
    ),
    "Titel, Sprache und Sprecher sind während der Aufnahme nicht änderbar.": (
        "Title, language and speakers cannot be changed while recording."
    ),
    "Stopp: Chunks werden hochgeladen, danach startet die Verarbeitung.": (
        "Stop: chunks are uploaded, then processing starts."
    ),
    "Aufnahme fortgesetzt.": "Recording resumed.",
    "Aufnahme pausiert.": "Recording paused.",
    "Spur {role}: {seconds} s, {chunks} Chunks, WAV: {wav}": (
        "Track {role}: {seconds} s, {chunks} chunks, WAV: {wav}"
    ),
    "Lokale Aufnahmen verschlüsselt – Wiedergabe: "
    "smemo-client recordings open <datei>": (
        "Local recordings encrypted – playback: "
        "smemo-client recordings open <file>"
    ),
    "Pausiert: {seconds} s (nicht aufgenommen)": (
        "Paused: {seconds} s (not recorded)"
    ),
    "Ergebnisse: {url}": "Results: {url}",
    "Hinweis: Die Aufnahme enthält keinen Ton – Geräte in Windows prüfen "
    "(stumm geschaltet, falsches Gerät oder keine Wiedergabe).": (
        "Note: the recording contains no sound – check the devices in Windows "
        "(muted, wrong device or nothing playing)."
    ),
    "Fehler: {message}": "Error: {message}",
    "Verarbeitung (Transkription, Sprecher, Auswertung) gestartet.": (
        "Processing (transcription, speakers, analysis) started."
    ),
    "Verarbeitung nicht gestartet: {error}": "Processing not started: {error}",
    "FEHLER: {message}": "ERROR: {message}",
    "Einstellungen gespeichert: {path}": "Settings saved: {path}",
    "TLS: eigene CA aus {path}": "TLS: custom CA from {path}",
    "Öffne Konto-Verwaltung im Browser: {url}": (
        "Opening account management in the browser: {url}"
    ),
    "Browser konnte nicht geöffnet werden: {error}": (
        "Browser could not be opened: {error}"
    ),
    "App gesperrt – Anmeldung erforderlich.": "App locked – sign-in required.",
    "Entsperrt.": "Unlocked.",
    "Entsperrt": "Unlocked",
    "Backend nicht erreichbar ({error})": "Backend not reachable ({error})",
    "starte Backend …": "starting backend …",
    "Backend antwortet nicht": "Backend does not respond",
    "Backend verbunden: {status} ({url})": "Backend connected: {status} ({url})",
    "Backend-Start fehlgeschlagen (Code {code})": (
        "Backend start failed (code {code})"
    ),
    "Backend-Start abgeschlossen – warte auf Antwort …": (
        "Backend start finished – waiting for response …"
    ),
    "Backend nicht erreichbar und kein lokaler Projektordner – bitte auf dem "
    "Server starten ({url})": (
        "Backend not reachable and no local project folder – please start it "
        "on the server ({url})"
    ),
    "Zeitlimit von {seconds} s erreicht – breche Start ab.": (
        "Time limit of {seconds} s reached – aborting start."
    ),
    "Befehl nicht ausführbar: {command} ({error})": (
        "Command not executable: {command} ({error})"
    ),
    "Hinweis: Aufnahme läuft weiter, Uploads werden erneut versucht.": (
        "Note: recording continues, uploads are retried."
    ),
    "Interner Fehler bei '{kind}': {error}": "Internal error in “{kind}”: {error}",
    "FEHLER (intern): {error}": "ERROR (internal): {error}",
    "Pegel: {message}": "Level: {message}",
    "kein Zugriff auf den Docker-Socket – sudo ./scripts/docker-access.sh fix": (
        "no access to the Docker socket – sudo ./scripts/docker-access.sh fix"
    ),
    "Gruppe „docker“ greift nur in einer Anmeldung – "
    "sudo ./scripts/docker-access.sh fix": (
        "the “docker” group only applies after a new login – "
        "sudo ./scripts/docker-access.sh fix"
    ),
    "Docker-Daemon läuft nicht – Docker Desktop bzw. sudo systemctl start docker": (
        "Docker daemon is not running – Docker Desktop or "
        "sudo systemctl start docker"
    ),
    "kein Speicherplatz mehr auf dem Datenträger": (
        "no space left on the disk"
    ),
    # -- Dialoge: Einrichtung/Einstellungen ------------------------------
    "Smemo Aufnahme – Einrichtung": "Smemo Recording – Setup",
    "Smemo Aufnahme – Einstellungen": "Smemo Recording – Settings",
    "Willkommen bei Smemo": "Welcome to Smemo",
    "Verbindung des Aufnahme-Clients": "Recording client connection",
    "Einmalig eintragen: Adresse des Servers und Zugang. Danach startet das "
    "Programm direkt.": (
        "Enter once: server address and access. After that the program starts "
        "directly."
    ),
    "Diese Angaben gelten für dieses Benutzerkonto auf diesem Rechner.": (
        "These details apply to this user account on this computer."
    ),
    "Server-Adresse": "Server address",
    "z. B. http://192.168.1.20:8080 (oder https://… hinter Caddy)": (
        "e.g. http://192.168.1.20:8080 (or https://… behind Caddy)"
    ),
    "Benutzername": "Username",
    "Passwort": "Password",
    "2FA-Code": "2FA code",
    "Der Client meldet sich mit einem Benutzerkonto an. Optional: nur bei "
    "aktivierter 2FA nötig (6-stelliger Code aus der Authenticator-App). "
    "Passwort und Code werden nicht gespeichert – nur die Sitzung.": (
        "The client signs in with a user account. Optional: only needed with "
        "2FA enabled (6-digit code from the authenticator app). Password and "
        "code are not stored – only the session."
    ),
    "CA-Datei": "CA file",
    "Datei wählen …": "Choose file …",
    "Optional: leer = öffentliche Zertifikate (System-Speicher). Nur bei "
    "eigener CA eintragen (smemo-ca.crt oder Kombi-Bundle).": (
        "Optional: empty = public certificates (system store). Only enter for a "
        "custom CA (smemo-ca.crt or combined bundle)."
    ),
    "Darstellung": "Appearance",
    "Oberflächensprache": "Interface language",
    "Design": "Theme",
    "Lokale Aufnahmen verschlüsseln (AES-256-GCM)": (
        "Encrypt local recordings (AES-256-GCM)"
    ),
    "Empfohlen auf geteilten Geräten. Beim Aktivieren werden vorhandene "
    "Aufnahmen verschlüsselt, beim Deaktivieren entschlüsselt – jeweils nach "
    "Rückfrage. Die Wiedergabe verschlüsselter Aufnahmen ist dann nur über "
    "„smemo-client recordings open <datei>“ möglich.": (
        "Recommended on shared computers. Enabling encrypts existing "
        "recordings, disabling decrypts them – each after a prompt. Encrypted "
        "recordings can then only be played via "
        "“smemo-client recordings open <file>”."
    ),
    "App-Sperre": "App lock",
    "Beim Start und nach Inaktivität sperren (empfohlen)": (
        "Lock at start and after inactivity (recommended)"
    ),
    "Nach 4 Stunden ohne Aktivität wird gesperrt; eine laufende Aufnahme "
    "läuft im Hintergrund weiter. Entsperrt wird mit dem Passwort oder – "
    "falls gesetzt – mit der PIN. Änderungen werden mit dem Passwort oder – "
    "bei passwortlosen Konten – über die Browser-Anmeldung (Geräte-Code) "
    "bestätigt; sie lassen sich nicht über eine Datei umgehen.": (
        "After 4 hours without activity the app locks; a running recording "
        "continues in the background. Unlock with the password or – if set – "
        "the PIN. Changes are confirmed with the password or – for "
        "passwordless accounts – via browser sign-in (device code); they "
        "cannot be bypassed with a file."
    ),
    "Aktuell: PIN gesetzt.": "Current: PIN set.",
    "Aktuell: keine PIN gesetzt.": "Current: no PIN set.",
    "PIN (optional, min. 6 Ziffern)": "PIN (optional, min. 6 digits)",
    "PIN wiederholen": "Repeat PIN",
    "PIN entfernen": "Remove PIN",
    "Verbindung testen": "Test connection",
    "Speichern": "Save",
    "Mit Geräte-Code anmelden": "Sign in with device code",
    "Abbrechen": "Cancel",
    "Hinweis: Diese Instanz wurde vom Launcher gestartet – dort gesetzte "
    "Werte (SMEMO_API/SMEMO_USER) haben Vorrang.": (
        "Note: this instance was started by the launcher – values set there "
        "(SMEMO_API/SMEMO_USER) take precedence."
    ),
    "Gespeichert in {path}": "Saved in {path}",
    "prüfe …": "checking …",
    "Nicht gespeichert: {error}": "Not saved: {error}",
    "Bitte den Benutzernamen eingeben – der Client meldet sich mit einem "
    "Benutzerkonto an.": (
        "Please enter the username – the client signs in with a user account."
    ),
    "Bitte das Passwort zum Benutzernamen eingeben (wird nicht gespeichert).": (
        "Please enter the password for the username (not stored)."
    ),
    "Anmeldung fehlgeschlagen: {error}": "Sign-in failed: {error}",
    "Keine Server-Adresse angegeben.": "No server address given.",
    "CA-Datei nicht gefunden: {path}": "CA file not found: {path}",
    "Status {status}": "Status {status}",
    " – angemeldet als {user}": " – signed in as {user}",
    " – Zugang gültig": " – access valid",
    " – nicht angemeldet, bitte neu anmelden.": (
        " – not signed in, please sign in again."
    ),
    "Sperr-Einstellungen ändern: bitte das Passwort eingeben oder "
    "„Mit Geräte-Code anmelden“ verwenden (passwortlose Konten).": (
        "Change lock settings: please enter the password or use "
        "“Sign in with device code” (passwordless accounts)."
    ),
    # -- Verschlüsselung aller Aufnahmen ---------------------------------
    "Aufnahmen verschlüsseln": "Encrypt recordings",
    "Vorhandene Aufnahmen jetzt verschlüsseln?\n\n{count} Datei(en) in:\n"
    "{directory}\n\nDas kann einige Zeit dauern. Bei Abbruch wird die "
    "Einstellung nicht geändert.": (
        "Encrypt existing recordings now?\n\n{count} file(s) in:\n"
        "{directory}\n\nThis may take a while. If you cancel, the setting is "
        "not changed."
    ),
    "Vorhandene Aufnahmen jetzt entschlüsseln?\n\n{count} Datei(en) in:\n"
    "{directory}\n\nDas kann einige Zeit dauern. Bei Abbruch wird die "
    "Einstellung nicht geändert.": (
        "Decrypt existing recordings now?\n\n{count} file(s) in:\n"
        "{directory}\n\nThis may take a while. If you cancel, the setting is "
        "not changed."
    ),
    "Keine vorhandenen Aufnahmen gefunden – die Einstellung gilt ab der "
    "nächsten Aufnahme.": (
        "No existing recordings found – the setting applies from the next "
        "recording on."
    ),
    "Verschlüssele {done}/{total} …": "Encrypting {done}/{total} …",
    "Entschlüssele {done}/{total} …": "Decrypting {done}/{total} …",
    "Verschlüsselung abgebrochen – Einstellung nicht geändert.": (
        "Encryption cancelled – setting not changed."
    ),
    "Entschlüsselung abgebrochen – Einstellung nicht geändert.": (
        "Decryption cancelled – setting not changed."
    ),
    "{count} Datei(en) verschlüsselt.": "{count} file(s) encrypted.",
    "{count} Datei(en) entschlüsselt.": "{count} file(s) decrypted.",
    "Verschlüsselung fehlgeschlagen: {error}": "Encryption failed: {error}",
    "Entschlüsselung fehlgeschlagen: {error}": "Decryption failed: {error}",
    # -- Sperrbildschirm --------------------------------------------------
    "Smemo Aufnahme – gesperrt": "Smemo Recording – locked",
    "🔒 Smemo ist gesperrt": "🔒 Smemo is locked",
    "Bitte anmelden, um fortzufahren.": "Please sign in to continue.",
    "Wie möchtest du entsperren?": "How would you like to unlock?",
    "Mit PIN entsperren": "Unlock with PIN",
    "Mit Passwort anmelden": "Sign in with password",
    "Entsperren": "Unlock",
    "Zurück": "Back",
    "2FA-Code (falls aktiviert)": "2FA code (if enabled)",
    "Anmelden": "Sign in",
    "Im Browser anmelden (Geräte-Code)": "Sign in via browser (device code)",
    "Beenden": "Quit",
    "Es ist keine Sitzung gespeichert – bitte mit Passwort anmelden.": (
        "No session is stored – please sign in with the password."
    ),
    "Bitte die PIN eingeben (mindestens {length} Ziffern).": (
        "Please enter the PIN (at least {length} digits)."
    ),
    "PIN stimmt nicht.": "PIN is incorrect.",
    "Bitte den Benutzernamen eingeben.": "Please enter the username.",
    "Bitte das Passwort eingeben.": "Please enter the password.",
    "Melde an …": "Signing in …",
    "Anmeldung lieferte keine Sitzung.": "Sign-in returned no session.",
    "Angemeldet, aber die Sitzung wurde nicht gespeichert: {error}": (
        "Signed in, but the session was not saved: {error}"
    ),
    # -- Geräte-Code-Anmeldung -------------------------------------------
    "Smemo Aufnahme – mit Geräte-Code anmelden": (
        "Smemo Recording – sign in with device code"
    ),
    "Im Browser anmelden (Passkey oder Passwort) und den Code dort "
    "bestätigen. Die App erhält danach automatisch die Sitzung.": (
        "Sign in in the browser (passkey or password) and confirm the code "
        "there. The app then receives the session automatically."
    ),
    "Code wird erzeugt …": "Generating code …",
    "Browser öffnen": "Open browser",
    "Neu starten": "Restart",
    "Warte auf Bestätigung im Browser …": "Waiting for confirmation in the browser …",
    "Im Browser abgelehnt – bitte erneut versuchen.": (
        "Rejected in the browser – please try again."
    ),
    "Der Code ist abgelaufen – bitte neu starten.": (
        "The code has expired – please restart."
    ),
    "Bitte manuell öffnen: {target}": "Please open manually: {target}",
    "Angemeldet, aber nicht gespeichert: {error}": (
        "Signed in, but not saved: {error}"
    ),
    # -- Nachtrag: Zustände, Titel und Systemmeldungen -------------------
    "Aufnahme": "Recording",
    "Aufnahme fehlgeschlagen": "Recording failed",
    "Aufnahme mit Fehlern beendet": "Recording finished with errors",
    "Aufnahme beendet": "Recording finished",
    "Kein Audio aufgenommen": "No audio recorded",
    "Fertig – Verarbeitung läuft im Backend": "Done – processing runs in the backend",
    "Aufnahme beenden und Verarbeitung starten?": (
        "Finish recording and start processing?"
    ),
    "▶ Weiter": "▶ Resume",
    "nicht verfügbar": "not available",
    "Nicht verfügbare Quellen werden übersprungen: {names}": (
        "Unavailable sources are skipped: {names}"
    ),
    "Sprache/Design wird nach der Aufnahme übernommen.": (
        "Language/theme will be applied after the recording."
    ),
    "Automatisch gesperrt – bitte neu anmelden.": (
        "Automatically locked – please sign in again."
    ),
    "Bitte anmelden, um Smemo zu entsperren.": "Please sign in to unlock Smemo.",
    "Smemo Aufnahme startet nicht": "Smemo Recording does not start",
    "Tkinter nicht verfügbar: {error}": "Tkinter not available: {error}",
    "Die App-Sperre ist ausgeschaltet.\n\nEinschalten unter „Einstellungen“ → "
    "„App-Sperre“.": (
        "The app lock is switched off.\n\nTurn it on under “Settings” → “App lock”."
    ),
    "Der Browser konnte nicht geöffnet werden.\n\nBitte die Seite manuell öffnen:\n"
    "{url}": (
        "The browser could not be opened.\n\nPlease open the page manually:\n{url}"
    ),
    "Es wurde kein Ton aufgezeichnet.\n\nBitte prüfen: Ist das Mikrofon/der "
    "Ausgang in Windows stumm geschaltet, ist das richtige Gerät als Standard "
    "gesetzt – und läuft beim Systemton überhaupt eine Wiedergabe?": (
        "No sound was recorded.\n\nPlease check: is the microphone/output muted "
        "in Windows, is the right device set as default – and is anything playing "
        "for the system audio at all?"
    ),
    "Aufnahmen entschlüsseln": "Decrypt recordings",
    "CA-Datei wählen (smemo-ca.crt oder Kombi-Bundle)": (
        "Choose CA file (smemo-ca.crt or combined bundle)"
    ),
    "Zertifikat/Bundle": "Certificate/bundle",
    "Alle Dateien": "All files",
    "PIN": "PIN",
    "Browser": "Browser",
    # -- Einfach-Modus: Gerätebeschriftungen und Hinweise ----------------
    "Standard-Mikrofon": "Default microphone",
    "Systemton (Standardausgang)": "System audio (default output)",
    "Kein Standardausgang gemeldet – die Aufnahme nutzt die Systemvorgabe.": (
        "No default output reported – the recording uses the system default."
    ),
    "Kein Standard-Mikrofon gemeldet – die Systemvorgabe wird genutzt.": (
        "No default microphone reported – the system default is used."
    ),
    # -- App-Sperre: PIN-Prüfung -----------------------------------------
    "Bitte eine PIN eingeben.": "Please enter a PIN.",
    "Die PIN darf nur Ziffern enthalten.": "The PIN may only contain digits.",
    "Die PIN muss mindestens {length} Ziffern haben.": (
        "The PIN must have at least {length} digits."
    ),
    "Die beiden PIN-Eingaben stimmen nicht überein.": (
        "The two PIN entries do not match."
    ),
}


__all__ = [
    "DEFAULT_LANGUAGE",
    "LANGUAGES",
    "LANGUAGE_CODES",
    "LANGUAGE_LABELS",
    "LANGUAGE_NAMES",
    "get_language",
    "normalize_language",
    "set_language",
    "tr",
]
