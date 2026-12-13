"""Geschützte Ablage der Zugangsdaten des Aufnahme-Clients.

Der Zugangs-Token und das Anmelde-Sitzungstoken gehören **nicht** im Klartext in
``recorder.json``. Sie liegen deshalb in einer separaten Datei
``recorder.secrets`` neben der Konfiguration:

* **Windows:** DPAPI (``CryptProtectData``) – nur das angemeldete Benutzerkonto
  kann die Datei entschlüsseln; kein Zusatzpaket nötig.
* **Linux/macOS:** separate Datei mit Rechten 0600 (kein Schlüsselbund-Zwang,
  das Programm läuft ohne Systemdienst).
* **Migration:** ältere Konfigurationen mit ``token``/``session_token`` in
  ``recorder.json`` werden beim Laden automatisch in die geschützte Ablage
  verschoben.

Schlägt DPAPI fehl, wird die Datei als 0600-Datei abgelegt – nie stillschweigend
im Klartext in ``recorder.json``.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

SECRETS_FILENAME = "recorder.secrets"
DPAPI_MARKER = b"SMD1"


class SecretStoreError(RuntimeError):
    """Die geschützte Ablage konnte nicht gelesen/geschrieben werden."""


def _default_config_path() -> Path:
    from .settings import config_path  # lokaler Import: kein Modul-Zyklus

    return config_path()


def secrets_path(config_file: str | Path | None = None) -> Path:
    """Pfad der geschützten Ablage (Standard: neben ``recorder.json``)."""
    target = Path(config_file) if config_file else _default_config_path()
    return target.with_name(SECRETS_FILENAME)


def _dpapi(payload: bytes, *, protect: bool) -> bytes:
    """DPAPI aufrufen (nur Windows)."""
    if sys.platform != "win32":
        raise SecretStoreError("DPAPI ist nur unter Windows verfügbar.")
    import ctypes
    from ctypes import wintypes

    class DATA_BLOB(ctypes.Structure):
        _fields_ = [
            ("cbData", wintypes.DWORD),
            ("pbData", ctypes.POINTER(ctypes.c_byte)),
        ]

    def make_blob(data: bytes) -> tuple[DATA_BLOB, Any]:
        buffer = ctypes.create_string_buffer(data, len(data))
        blob = DATA_BLOB(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_byte)))
        return blob, buffer

    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    in_blob, _keep = make_blob(payload)
    out_blob = DATA_BLOB()
    if protect:
        ok = crypt32.CryptProtectData(
            ctypes.byref(in_blob), "Smemo", None, None, None, 0, ctypes.byref(out_blob)
        )
    else:
        ok = crypt32.CryptUnprotectData(
            ctypes.byref(in_blob), None, None, None, None, 0, ctypes.byref(out_blob)
        )
    if not ok:
        raise SecretStoreError(
            f"DPAPI-Fehler (Code {ctypes.get_last_error()})."
        )
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(out_blob.pbData)


def load(config_file: str | Path | None = None) -> dict[str, str]:
    """Geheimnisse lesen (leer, wenn die Datei fehlt oder unlesbar ist)."""
    path = secrets_path(config_file)
    try:
        payload = path.read_bytes()
    except OSError:
        return {}
    if not payload:
        return {}
    if payload.startswith(DPAPI_MARKER):
        if sys.platform != "win32":
            return {}
        try:
            payload = _dpapi(payload[len(DPAPI_MARKER) :], protect=False)
        except SecretStoreError:
            return {}
    try:
        data = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(key): str(value) for key, value in data.items() if isinstance(value, str)}


def save(values: Mapping[str, str], config_file: str | Path | None = None) -> Path | None:
    """Geheimnisse schreiben (DPAPI unter Windows, sonst 0600-Datei)."""
    cleaned = {key: str(value) for key, value in values.items() if value}
    if not cleaned:
        delete(config_file)
        return None
    payload = json.dumps(cleaned, ensure_ascii=False, sort_keys=True).encode("utf-8")
    if sys.platform == "win32":
        try:
            payload = DPAPI_MARKER + _dpapi(payload, protect=True)
        except SecretStoreError:
            pass  # Fallback: 0600-Datei
    path = secrets_path(config_file)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(payload)
    try:  # 0600 – unter Windows nur eingeschränkt wirksam
        tmp.chmod(0o600)
    except OSError:
        pass
    tmp.replace(path)
    return path


def delete(config_file: str | Path | None = None) -> None:
    """Geheimnisse löschen (z. B. bei „Verbindung trennen“)."""
    try:
        secrets_path(config_file).unlink(missing_ok=True)
    except OSError:
        pass


__all__ = [
    "DPAPI_MARKER",
    "SECRETS_FILENAME",
    "SecretStoreError",
    "delete",
    "load",
    "save",
    "secrets_path",
]
