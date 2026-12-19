"""App-Sperre des Aufnahme-Clients.

Die Sperre schützt die gespeicherte Anmelde-Sitzung: Beim Start und nach einer
Zeit **ohne Aktivität** verlangt der Client das Passwort (oder – falls
eingerichtet – eine lokale PIN), bevor die Oberfläche wieder bedienbar ist. Eine
laufende Aufnahme läuft dabei im Hintergrund weiter.

Die Einstellung liegt **nicht** in ``recorder.json``, sondern in der geschützten
Ablage (:mod:`smemo_client.secretstore`, unter Windows per DPAPI). Damit lässt
sich die Sperre nicht durch Bearbeiten einer Konfigurationsdatei abschalten:
Ausschalten sowie das Setzen/Ändern der PIN verlangen das Passwort (bzw. den
Weg, mit dem man sich anmeldet) und laufen nur über die Oberfläche.

Die PIN-Eingabe ist – wie die Passworteingabe – verdeckt. Gespeichert wird nur
ein gesalzener PBKDF2-Hash, nie die PIN selbst.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
from dataclasses import dataclass, replace
from pathlib import Path

from . import secretstore
from .i18n import tr

#: Voreingestellte Zeit ohne Aktivität bis zur Sperre (4 Stunden).
DEFAULT_IDLE_SECONDS = 4 * 60 * 60
#: Kürzeste PIN (nur Ziffern).
MIN_PIN_LENGTH = 6
#: Schlüssel in der geschützten Ablage.
SECRET_KEY = "app_lock"
#: PBKDF2-Iterationen für die PIN.
PBKDF2_ITERATIONS = 200_000
_PBKDF2_PREFIX = "pbkdf2_sha256"


@dataclass(frozen=True, slots=True)
class LockSettings:
    """Einstellungen der App-Sperre.

    ``enabled`` ist standardmäßig **an** (Datenschutz auf geteilten Geräten).
    ``pin_hash`` ist leer, solange keine PIN gesetzt wurde. ``idle_seconds``
    ist die Zeit ohne Aktivität bis zur automatischen Sperre.
    """

    enabled: bool = True
    pin_hash: str = ""
    idle_seconds: int = DEFAULT_IDLE_SECONDS

    @property
    def pin_set(self) -> bool:
        return bool(self.pin_hash)

    def as_dict(self) -> dict[str, object]:
        return {
            "enabled": bool(self.enabled),
            "pin_hash": self.pin_hash,
            "idle_seconds": int(self.idle_seconds),
        }


def load_lock_settings(config_file: str | Path | None = None) -> LockSettings:
    """Sperr-Einstellungen aus der geschützten Ablage lesen.

    Fehlt der Eintrag (Erststart), gilt die Sperre als **aktiv** – so ist der
    sichere Zustand der Standard, ohne dass ``recorder.json`` ihn vorgeben kann.
    """
    values = secretstore.load(config_file)
    raw = values.get(SECRET_KEY)
    if not raw:
        return LockSettings()
    try:
        data = json.loads(raw)
    except ValueError:
        return LockSettings()
    if not isinstance(data, dict):
        return LockSettings()
    enabled = data.get("enabled")
    idle = data.get("idle_seconds")
    idle_seconds = (
        int(idle)
        if isinstance(idle, (int, float)) and not isinstance(idle, bool) and idle > 0
        else DEFAULT_IDLE_SECONDS
    )
    return LockSettings(
        enabled=enabled if isinstance(enabled, bool) else True,
        pin_hash=str(data.get("pin_hash") or ""),
        idle_seconds=idle_seconds,
    )


def save_lock_settings(
    settings: LockSettings, config_file: str | Path | None = None
) -> None:
    """Sperr-Einstellungen in der geschützten Ablage ablegen (andere Werte bleiben)."""
    values = secretstore.load(config_file)
    values[SECRET_KEY] = json.dumps(
        settings.as_dict(), ensure_ascii=False, sort_keys=True
    )
    secretstore.save(values, config_file)


def hash_pin(pin: str) -> str:
    """PIN als gesalzenen PBKDF2-Hash ablegen (Format ``prefix$iter$salt$hash``)."""
    salt = os.urandom(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", pin.encode("utf-8"), salt, PBKDF2_ITERATIONS
    )
    return f"{_PBKDF2_PREFIX}${PBKDF2_ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_pin(pin: str, stored: str) -> bool:
    """Prüfen, ob ``pin`` zum gespeicherten Hash passt (zeitkonstanter Vergleich)."""
    try:
        prefix, iterations, salt_hex, hash_hex = stored.split("$")
    except (AttributeError, ValueError):
        return False
    if prefix != _PBKDF2_PREFIX:
        return False
    try:
        rounds = int(iterations)
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(hash_hex)
    except ValueError:
        return False
    digest = hashlib.pbkdf2_hmac(
        "sha256", (pin or "").encode("utf-8"), salt, rounds
    )
    return hmac.compare_digest(digest, expected)


def validate_pin(pin: str) -> str:
    """PIN prüfen (nur Ziffern, mindestens :data:`MIN_PIN_LENGTH`)."""
    text = (pin or "").strip()
    if not text:
        raise ValueError(tr("Bitte eine PIN eingeben."))
    if not text.isdigit():
        raise ValueError(tr("Die PIN darf nur Ziffern enthalten."))
    if len(text) < MIN_PIN_LENGTH:
        raise ValueError(
            tr("Die PIN muss mindestens {length} Ziffern haben.").format(
                length=MIN_PIN_LENGTH
            )
        )
    return text


def build_lock_settings(
    *,
    enabled: bool,
    pin: str = "",
    pin_confirm: str = "",
    current: LockSettings | None = None,
    clear_pin: bool = False,
) -> LockSettings:
    """Eingaben prüfen und die neue Sperr-Einstellung bauen.

    Eine bestehende PIN bleibt erhalten, solange keine neue eingegeben und
    ``clear_pin`` nicht gesetzt ist. Wirft ``ValueError`` bei ungültiger PIN.
    """
    base = current or LockSettings()
    settings = LockSettings(
        enabled=bool(enabled),
        pin_hash=base.pin_hash,
        idle_seconds=base.idle_seconds,
    )
    if clear_pin:
        return replace(settings, pin_hash="")
    text = (pin or "").strip()
    if not text:
        return settings
    if text != (pin_confirm or "").strip():
        raise ValueError(tr("Die beiden PIN-Eingaben stimmen nicht überein."))
    return replace(settings, pin_hash=hash_pin(validate_pin(text)))


def lock_settings_changed(current: LockSettings, new: LockSettings) -> bool:
    """Meldet, ob sich die Sperr-Einstellung wirklich ändert (Passwort nötig)."""
    return (
        current.enabled != new.enabled
        or current.pin_hash != new.pin_hash
        or current.idle_seconds != new.idle_seconds
    )


__all__ = [
    "DEFAULT_IDLE_SECONDS",
    "MIN_PIN_LENGTH",
    "SECRET_KEY",
    "LockSettings",
    "build_lock_settings",
    "hash_pin",
    "load_lock_settings",
    "lock_settings_changed",
    "save_lock_settings",
    "validate_pin",
    "verify_pin",
]
