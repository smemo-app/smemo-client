"""Capture-Backends: Mikrofon, Systemaudio (Loopback), Datei-Simulation.

Neues Backend ergänzen: Modul schreiben, das ``CaptureBackend`` erfüllt und hier
in ``BACKENDS`` eintragen – Recorder/CLI bleiben unverändert.
"""

from __future__ import annotations

from .base import CaptureBackend, CaptureStream, DeviceInfo, MixedStream, MixStream
from .file_backend import FileBackend
from .soundcard_backend import SoundCardBackend
from .sounddevice_backend import SoundDeviceBackend

BACKENDS: dict[str, type] = {
    "soundcard": SoundCardBackend,
    "sounddevice": SoundDeviceBackend,
    "file": FileBackend,
}


def create_backend(name: str, **kwargs: object) -> CaptureBackend:
    key = (name or "soundcard").strip().lower()
    if key not in BACKENDS:
        raise ValueError(f"Unbekanntes Backend '{name}'. Verfügbar: {', '.join(sorted(BACKENDS))}")
    return BACKENDS[key](**kwargs)  # type: ignore[call-arg]


def describe_backends() -> dict[str, dict[str, object]]:
    """Verfügbarkeit aller Backends (für CLI ``devices`` / Diagnose)."""
    result: dict[str, dict[str, object]] = {}
    for key, backend_class in BACKENDS.items():
        available, detail = backend_class.availability()
        devices: list[dict[str, object]] = []
        if available and key != "file":
            try:
                devices = [
                    {"id": device.id, "name": device.name, "loopback": device.is_loopback}
                    for device in backend_class().list_devices()
                ]
            except Exception as exc:  # noqa: BLE001 - Diagnose darf nicht scheitern
                detail = f"{detail} (Geräteabfrage fehlgeschlagen: {exc})"
        result[key] = {"available": available, "detail": detail, "devices": devices}
    return result


__all__ = [
    "BACKENDS",
    "CaptureBackend",
    "CaptureStream",
    "DeviceInfo",
    "MixedStream",
    "MixStream",
    "describe_backends",
    "create_backend",
]
