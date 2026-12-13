"""Einstellungen des eigenständigen Aufnahme-Clients.

Der Client läuft normalerweise **ohne** Projektordner. Seine Zugangsdaten liegen
deshalb im Benutzerprofil:

* Windows: ``%APPDATA%\\Smemo\\recorder.json``
* macOS:   ``~/Library/Application Support/Smemo/recorder.json``
* Linux:   ``$XDG_CONFIG_HOME/smemo/recorder.json`` (sonst ``~/.config/smemo``)

**Reihenfolge der Auflösung**

1. Umgebungsvariablen (so startet der Launcher das Fenster zum Debuggen:
   ``SMEMO_API``, ``SMEMO_TOKEN``, ``SMEMO_ROOT``),
2. Benutzer-Konfiguration (Datei oben),
3. sonst: Einrichtungsdialog beim ersten Start.

**Portables Paket (EXE):** Liegt neben der EXE die Datei ``portable.txt`` (oder
ist ``SMEMO_PORTABLE=1`` gesetzt), liegen Einstellungen, Aufnahmen und Protokoll
im Ordner ``data`` **neben dem Programm** – ohne Spuren im Benutzerprofil. Ist
dieser Ordner nicht beschreibbar (z. B. unter ``Program Files``), gilt wieder
das Benutzerprofil. ``SMEMO_RECORDER_CONFIG`` hat immer Vorrang.

Der Token wird nur lokal gespeichert (Dateirechte 0600, best effort).
"""

from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

from . import secretstore

APP_DIRNAME = "Smemo"
CONFIG_FILENAME = "recorder.json"
ENV_URL = "SMEMO_API"
ENV_TOKEN = "SMEMO_TOKEN"
ENV_USER = "SMEMO_USER"
ENV_CONFIG = "SMEMO_RECORDER_CONFIG"
ENV_ROOT = "SMEMO_ROOT"
#: Pfad zu einem CA-Bundle (PEM) – für Server mit eigenem Zertifikat.
ENV_CA_BUNDLE = "SMEMO_CA_BUNDLE"
#: ``1`` erzwingt den Portabel-Modus (``0`` schaltet ihn ab).
ENV_PORTABLE = "SMEMO_PORTABLE"
#: ``1`` verschlüsselt lokale Aufnahmen (``0`` schaltet es ab).
ENV_ENCRYPT_RECORDINGS = "SMEMO_ENCRYPT_RECORDINGS"
#: Markierungsdatei neben der EXE: Daten bleiben im Programmordner.
PORTABLE_MARKER = "portable.txt"
#: Unterordner des portablen Pakets für Konfiguration/Aufnahmen/Protokoll.
PORTABLE_DIRNAME = "data"
DEFAULT_TIMEOUT = 60.0

#: Werte von ``SMEMO_PORTABLE``, die den Portabel-Modus einschalten.
_PORTABLE_ON = {"1", "true", "ja", "yes", "on"}
_PORTABLE_OFF = {"0", "false", "nein", "no", "off"}


def is_frozen() -> bool:
    """Läuft das Programm als gebündelte Anwendung (PyInstaller & Co.)?"""
    return bool(getattr(sys, "frozen", False))


def application_dir() -> Path | None:
    """Ordner der laufenden Anwendung – ``None`` im Python-Betrieb.

    Bei einer gebündelten EXE ist das der Ordner, in dem die ``.exe`` liegt.
    Auch eine Einzeldatei-EXE entpackt sich zwar nach ``%TEMP%``,
    ``sys.executable`` bleibt aber der Pfad der EXE.
    """
    if not is_frozen():
        return None
    try:
        return Path(sys.executable).resolve().parent
    except OSError:  # pragma: no cover - exotische Laufzeitumgebung
        return None


def portable_enabled(app_dir: Path) -> bool:
    """Portabel-Modus aktiv? Marker neben der EXE bzw. ``SMEMO_PORTABLE``."""
    value = (os.environ.get(ENV_PORTABLE) or "").strip().lower()
    if value in _PORTABLE_ON:
        return True
    if value in _PORTABLE_OFF:
        return False
    return (app_dir / PORTABLE_MARKER).is_file()


def _writable(path: Path) -> bool:
    """Ordner anlegen (falls nötig) und Schreibrechte prüfen."""
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError:
        return False
    return os.access(path, os.W_OK)


def portable_data_dir() -> Path | None:
    """Datenordner neben der EXE, wenn der Portabel-Modus aktiv ist.

    ``None`` = nicht portabel (Python-Betrieb, Marker fehlt oder der Ordner ist
    nicht beschreibbar) – dann gilt das Benutzerprofil.
    """
    app_dir = application_dir()
    if app_dir is None or not portable_enabled(app_dir):
        return None
    target = app_dir / PORTABLE_DIRNAME
    return target if _writable(target) else None


def default_config_dir() -> Path:
    """Verzeichnis für Konfiguration/Aufnahmen (Portabel-Ordner oder Profil)."""
    override = (os.environ.get(ENV_CONFIG) or "").strip()
    if override:
        return Path(override).expanduser().resolve().parent
    portable = portable_data_dir()
    if portable is not None:
        return portable
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
        return Path(base) / APP_DIRNAME
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / APP_DIRNAME
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "smemo"


def config_path() -> Path:
    override = (os.environ.get(ENV_CONFIG) or "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return default_config_dir() / CONFIG_FILENAME


def recordings_dir() -> Path:
    """Ablage der lokalen Aufnahmen (WAV/PCM) dieses Clients."""
    return default_config_dir() / "recordings"


def normalize_server_url(value: str) -> str:
    """Server-Adresse prüfen und vereinheitlichen (ohne Pfad/Parameter)."""
    text = (value or "").strip().rstrip("/")
    if not text:
        raise ValueError(
            "Bitte die Server-Adresse eingeben, z. B. http://192.168.1.20:8080"
        )
    if "://" not in text:
        text = "http://" + text
    parsed = urlparse(text)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("Die Adresse muss mit http:// oder https:// beginnen.")
    if (
        parsed.username
        or parsed.password
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError(
            "Die Adresse darf keinen Pfad, keine Zugangsdaten und keine Parameter enthalten."
        )
    host = parsed.hostname
    if ":" in host:  # IPv6
        host = f"[{host}]"
    port = f":{parsed.port}" if parsed.port else ""
    return f"{parsed.scheme}://{host}{port}"


@dataclass(frozen=True, slots=True)
class RecorderConfig:
    """Zugang des Aufnahme-Clients.

    ``token``/``session_token`` landen **nicht** in ``recorder.json``, sondern in
    der geschützten Ablage (:mod:`smemo_client.secretstore`).
    """

    url: str = ""
    token: str = ""
    username: str = ""
    session_token: str = ""
    #: Optionaler PEM-Bundle mit zusätzlichen Wurzeln (eigene CA, Kombi-Bundle).
    ca_bundle: str = ""
    #: Lokale Aufnahmen nach dem Stoppen verschlüsseln (AES-256-GCM).
    encrypt_recordings: bool = False
    source: str = "default"  # env | file | default

    @property
    def configured(self) -> bool:
        return bool(self.url and (self.token or self.session_token))

    @property
    def mode(self) -> str:
        """``session`` (Benutzerkonto) oder ``token`` (nur Zugangs-Token)."""
        return "session" if self.session_token else "token"

    def as_dict(self) -> dict[str, str | bool]:
        """Nicht-geheime Werte für ``recorder.json``."""
        return {
            "url": self.url,
            "username": self.username,
            "ca_bundle": self.ca_bundle,
            "encrypt_recordings": self.encrypt_recordings,
        }

    def as_secrets(self) -> dict[str, str]:
        """Geheime Werte für die geschützte Ablage."""
        return {
            "token": self.token,
            "session_token": self.session_token,
        }


def load_config(path: Path | None = None) -> RecorderConfig:
    """Konfiguration lesen; fehlende/kaputte Datei → leere Konfiguration.

    Token und Anmelde-Sitzung werden aus der geschützten Ablage gelesen; ältere
    Dateien mit ``token``/``session_token`` im Klartext werden automatisch
    migriert (die Klartextwerte verschwinden dabei aus ``recorder.json``).
    """
    target = path or config_path()
    try:
        raw = json.loads(target.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return RecorderConfig()
    if not isinstance(raw, dict):
        return RecorderConfig()

    def text(key: str) -> str:
        value = raw.get(key)
        return value.strip() if isinstance(value, str) else ""

    stored = secretstore.load(target)
    legacy_token = text("token")
    legacy_session = text("session_token")
    flag = raw.get("encrypt_recordings")
    config = RecorderConfig(
        url=text("url"),
        token=str(stored.get("token") or legacy_token or ""),
        username=text("username"),
        session_token=str(stored.get("session_token") or legacy_session or ""),
        ca_bundle=text("ca_bundle"),
        encrypt_recordings=flag if isinstance(flag, bool) else False,
        source="file",
    )
    if legacy_token or legacy_session:
        # Migration: Geheimnisse gehören nicht in die Klartextdatei.
        try:
            save_config(config, target)
        except OSError:
            pass
    return config


def save_config(config: RecorderConfig, path: Path | None = None) -> Path:
    """Konfiguration schreiben: Einstellungen in ``recorder.json``, Secrets separat."""
    target = path or config_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(config.as_dict(), indent=2, ensure_ascii=False) + "\n"
    created = not target.exists()
    target.write_text(payload, encoding="utf-8")
    if created or os.name != "nt":
        try:  # 0600 – unter Windows nur eingeschränkt wirksam
            target.chmod(0o600)
        except OSError:
            pass
    # Token/Sitzung in die geschützte Ablage (DPAPI unter Windows, sonst 0600).
    values = secretstore.load(target)
    values.update(dict(config.as_secrets()))
    secretstore.save(values, target)
    return target


def _env_flag(name: str) -> bool | None:
    """``1/0``-Umgebungsvariable lesen (``None`` = nicht gesetzt)."""
    value = (os.environ.get(name) or "").strip().lower()
    if value in {"1", "true", "ja", "yes", "on"}:
        return True
    if value in {"0", "false", "nein", "no", "off"}:
        return False
    return None


def resolve_config(path: Path | None = None) -> RecorderConfig:
    """Konfiguration aus Umgebung (Launcher) bzw. Benutzerprofil."""
    stored = load_config(path)
    env_url = (os.environ.get(ENV_URL) or "").strip()
    env_token = (os.environ.get(ENV_TOKEN) or "").strip()
    env_ca = (os.environ.get(ENV_CA_BUNDLE) or "").strip()
    env_encrypt = _env_flag(ENV_ENCRYPT_RECORDINGS)
    if not env_url and not env_token and not env_ca and env_encrypt is None:
        return stored
    url = stored.url
    if env_url:
        try:
            url = normalize_server_url(env_url)
        except ValueError:
            url = env_url.rstrip("/")
    return RecorderConfig(
        url=url,
        token=env_token or stored.token,
        username=(os.environ.get(ENV_USER) or "").strip() or stored.username,
        session_token="" if env_token else stored.session_token,
        # Nur die CA aus der Umgebung: Datei-Eintrag (Benutzerprofil) bleibt sonst.
        ca_bundle=env_ca or stored.ca_bundle,
        encrypt_recordings=(
            stored.encrypt_recordings if env_encrypt is None else env_encrypt
        ),
        source="env" if (env_url or env_token) else stored.source,
    )


def needs_setup(config: RecorderConfig) -> bool:
    """Erststart: ohne Server-Adresse kann der Client nichts aufnehmen.

    Der Token ist je nach Instanz optional (Gate/Benutzerkonten oder offener
    Testbetrieb) – er wird im Einrichtungsdialog trotzdem abgefragt.
    """
    return not config.url
