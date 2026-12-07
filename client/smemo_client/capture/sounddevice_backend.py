"""Mikrofon-Aufnahme über ``sounddevice`` (PortAudio) – Fallback ohne Loopback."""

from __future__ import annotations

import numpy as np

from .base import CaptureStream, DeviceInfo


class _SoundDeviceStream:
    def __init__(self, stream) -> None:
        self._stream = stream

    def read(self, frames: int) -> np.ndarray:
        data, _overflowed = self._stream.read(int(frames))
        array = np.asarray(data, dtype=np.float32)
        if array.ndim > 1:
            array = array.mean(axis=1)
        return np.ascontiguousarray(array.ravel(), dtype=np.float32)

    def close(self) -> None:
        try:
            self._stream.stop()
            self._stream.close()
        except Exception:  # noqa: BLE001
            pass


class SoundDeviceBackend:
    name = "sounddevice"

    @staticmethod
    def availability() -> tuple[bool, str]:
        try:
            import sounddevice  # noqa: F401
        except Exception as exc:  # noqa: BLE001
            return False, (
                f"sounddevice nicht installiert ({exc.__class__.__name__}). "
                "Optional: pip install 'smemo-client[mic]'"
            )
        return True, "PortAudio verfügbar (nur Mikrofon, kein Loopback)."

    def list_devices(self) -> list[DeviceInfo]:
        import sounddevice as sd

        devices: list[DeviceInfo] = []
        for index, device in enumerate(sd.query_devices()):
            if int(device.get("max_input_channels") or 0) < 1:
                continue
            devices.append(DeviceInfo(id=str(index), name=str(device.get("name", index))))
        return devices

    def open(
        self,
        *,
        device_id: str | None,
        samplerate: int,
        channels: int,
        loopback: bool,
    ) -> CaptureStream:
        if loopback:
            raise RuntimeError(
                "Systemaudio wird von diesem Backend nicht unterstützt – "
                "soundcard verwenden (Standard)."
            )
        import sounddevice as sd

        device = int(device_id) if device_id not in (None, "") else None
        stream = sd.InputStream(
            samplerate=int(samplerate),
            channels=int(channels),
            dtype="float32",
            device=device,
        )
        stream.start()
        return _SoundDeviceStream(stream)
