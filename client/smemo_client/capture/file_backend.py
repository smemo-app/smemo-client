"""Datei-Backend: spielt eine WAV-Datei als „Live-Quelle“ ein.

Damit lässt sich der komplette Aufnahme-/Upload-Flow ohne Audio-Hardware testen
(z. B. in CI oder in einer VM) – inklusive Chunking und Sprecherlogik im Backend.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np

from ..wavio import SAMPLE_RATE, read_wav, resample_linear
from .base import CaptureStream, DeviceInfo


class _FileStream:
    def __init__(self, samples: np.ndarray, realtime: bool = False, sample_rate: int = SAMPLE_RATE) -> None:
        self._samples = samples
        self._position = 0
        self._realtime = realtime
        self._sample_rate = sample_rate

    def read(self, frames: int) -> np.ndarray:
        end = min(self._samples.size, self._position + int(frames))
        chunk = self._samples[self._position : end]
        self._position = end
        if self._realtime and chunk.size:
            import time

            time.sleep(chunk.size / float(self._sample_rate))
        return np.ascontiguousarray(chunk, dtype=np.float32)

    def close(self) -> None:
        self._position = self._samples.size


class FileBackend:
    name = "file"

    def __init__(self, path: str | Path | None = None, realtime: bool = False) -> None:
        self.path = Path(path) if path else None
        self.realtime = realtime
        self._available = self.path is not None and self.path.is_file()

    @staticmethod
    def availability() -> tuple[bool, str]:
        return True, "Simulations-Backend (WAV-Datei als Live-Quelle)."

    def list_devices(self) -> list[DeviceInfo]:
        if not self._available or self.path is None:
            return []
        return [DeviceInfo(id=str(self.path), name=f"Datei: {self.path.name}")]

    def open(
        self,
        *,
        device_id: str | None,
        samplerate: int,
        channels: int,
        loopback: bool,
    ) -> CaptureStream:
        source = Path(device_id) if device_id else self.path
        if source is None or not source.is_file():
            raise RuntimeError("Simulationsdatei nicht gefunden (--simulate <datei.wav>).")
        samples, rate = read_wav(source)
        if int(rate) != int(samplerate):
            samples = resample_linear(samples, int(rate), int(samplerate))
        return _FileStream(samples, realtime=self.realtime, sample_rate=int(samplerate))
