"""Systemaudio + Mikrofon über ``soundcard`` (WASAPI-Loopback / PulseAudio-Monitor)."""

from __future__ import annotations

import numpy as np

from .base import CaptureStream, DeviceInfo


class _SoundCardStream:
    def __init__(self, recorder, channels: int) -> None:
        self._recorder = recorder
        self._channels = channels

    def read(self, frames: int) -> np.ndarray:
        data = self._recorder.record(numframes=int(frames))
        array = np.asarray(data, dtype=np.float32)
        if array.ndim > 1:
            array = array.mean(axis=1) if array.shape[1] > 1 else array[:, 0]
        return np.ascontiguousarray(array.ravel(), dtype=np.float32)

    def close(self) -> None:
        try:
            self._recorder.__exit__(None, None, None)
        except Exception:  # noqa: BLE001 - bereits geschlossen
            pass


class SoundCardBackend:
    """Primäres Backend: kann Mikrofon **und** Systemaudio (Loopback)."""

    name = "soundcard"

    @staticmethod
    def availability() -> tuple[bool, str]:
        try:
            import soundcard  # noqa: F401
        except Exception as exc:  # noqa: BLE001
            return False, f"soundcard nicht installiert ({exc.__class__.__name__})."
        try:
            import soundcard as sc

            microphones = sc.all_microphones(include_loopback=True)
        except Exception as exc:  # noqa: BLE001
            return False, f"soundcard-Geräteabfrage fehlgeschlagen: {exc}"
        if not microphones:
            return False, "Keine Aufnahmegeräte gefunden."
        return True, f"{len(microphones)} Geräte (inkl. Loopback)."

    def list_devices(self) -> list[DeviceInfo]:
        import soundcard as sc

        devices: list[DeviceInfo] = []
        for microphone in sc.all_microphones(include_loopback=True):
            devices.append(
                DeviceInfo(
                    id=str(microphone.id),
                    name=str(microphone.name),
                    is_loopback=bool(getattr(microphone, "isloopback", False)),
                )
            )
        return devices

    def open(
        self,
        *,
        device_id: str | None,
        samplerate: int,
        channels: int,
        loopback: bool,
    ) -> CaptureStream:
        import soundcard as sc

        if device_id:
            device = sc.get_microphone(id=str(device_id), include_loopback=loopback)
        elif loopback:
            speaker = sc.default_speaker()
            # Lautsprecher-Name als Loopback-Mikrofon öffnen (soundcard-Konvention).
            device = sc.get_microphone(id=str(speaker.name), include_loopback=True)
        else:
            device = sc.default_microphone()
        if device is None:
            raise RuntimeError(
                "Kein passendes Audiogerät gefunden. Mit 'smemo_client devices' prüfen."
            )
        recorder = device.recorder(samplerate=int(samplerate), channels=int(channels))
        recorder.__enter__()
        return _SoundCardStream(recorder, int(channels))
