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

Der Token wird nur lokal gespeichert (Dateirechte 0600, best effort).
"""

from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

APP_DIRNAME = "Smemo"
CONFIG_FILENAME = "recorder.json"
ENV_URL = "SMEMO_API"
ENV_TOKEN = "SMEMO_TOKEN"
ENV_USER = "SMEMO_USER"
ENV_CONFIG = "SMEMO_RECORDER_CONFIG"
ENV_ROOT = "SMEMO_ROOT"
#: Pfad zu einem CA-Bundle (PEM) – für Server mit eigenem Zertifikat.
ENV_CA_BUNDLE = "SMEMO_CA_BUNDLE"
DEFAULT_TIMEOUT = 60.0


def default_config_dir() -> Path:
    """Verzeichnis für Konfiguration/Aufnahmen im Benutzerprofil."""
    override = (os.environ.get(ENV_CONFIG) or "").strip()
    if override:
        return Path(override).expanduser().resolve().parent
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
    """Zugang des Aufnahme-Clients."""

    url: str = ""
    token: str = ""
    username: str = ""
    session_token: str = ""
    #: Optionaler PEM-Bundle mit zusätzlichen Wurzeln (eigene CA, Kombi-Bundle).
    ca_bundle: str = ""
    source: str = "default"  # env | file | default

    @property
    def configured(self) -> bool:
        return bool(self.url and (self.token or self.session_token))

    @property
    def mode(self) -> str:
        """``session`` (Benutzerkonto) oder ``token`` (nur Zugangs-Token)."""
        return "session" if self.session_token else "token"

    def as_dict(self) -> dict[str, str]:
        return {
            "url": self.url,
            "token": self.token,
            "username": self.username,
            "session_token": self.session_token,
            "ca_bundle": self.ca_bundle,
        }


def load_config(path: Path | None = None) -> RecorderConfig:
    """Konfigurationsdatei lesen; fehlende/kaputte Datei → leere Konfiguration.

    ``utf-8-sig``: Editor/Notepad schreiben die Datei gern mit BOM – ohne das
    würde die gespeicherte Adresse stillschweigend „vergessen".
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

    return RecorderConfig(
        url=text("url"),
        token=text("token"),
        username=text("username"),
        session_token=text("session_token"),
        ca_bundle=text("ca_bundle"),
        source="file",
    )


def save_config(config: RecorderConfig, path: Path | None = None) -> Path:
    """Konfiguration schreiben (nur Benutzer darf lesen)."""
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
    return target


def resolve_config(path: Path | None = None) -> RecorderConfig:
    """Konfiguration aus Umgebung (Launcher) bzw. Benutzerprofil."""
    stored = load_config(path)
    env_url = (os.environ.get(ENV_URL) or "").strip()
    env_token = (os.environ.get(ENV_TOKEN) or "").strip()
    env_ca = (os.environ.get(ENV_CA_BUNDLE) or "").strip()
    if not env_url and not env_token and not env_ca:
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
        source="env" if (env_url or env_token) else stored.source,
    )


def needs_setup(config: RecorderConfig) -> bool:
    """Erststart: ohne Server-Adresse kann der Client nichts aufnehmen.

    Der Token ist je nach Instanz optional (Gate/Benutzerkonten oder offener
    Testbetrieb) – er wird im Einrichtungsdialog trotzdem abgefragt.
    """
    return not config.url
