"""Interfaces für Audioquellen (Mikrofon, Loopback, Datei)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, Sequence, runtime_checkable

import numpy as np


@dataclass(slots=True)
class DeviceInfo:
    id: str
    name: str
    is_loopback: bool = False


@runtime_checkable
class CaptureStream(Protocol):
    def read(self, frames: int) -> np.ndarray:
        """Blockierend ``frames`` Samples als mono float32 liefern."""

    def close(self) -> None: ...


@runtime_checkable
class CaptureBackend(Protocol):
    name: str

    @staticmethod
    def availability() -> tuple[bool, str]:
        """Ist das Backend nutzbar? (Import ok, Geräte vorhanden)"""

    def list_devices(self) -> list[DeviceInfo]: ...

    def open(
        self,
        *,
        device_id: str | None,
        samplerate: int,
        channels: int,
        loopback: bool,
    ) -> CaptureStream: ...


class MixStream:
    """Mischt beliebig viele Streams blockweise zu einem Mono-Signal.

    Mehrere Mikrofone (bzw. mehrere Loopback-Geräte) landen so in einer Spur,
    ohne dass sich die Zeitachse verschiebt: pro Block wird gemittelt.
    """

    def __init__(self, streams: Sequence[CaptureStream]) -> None:
        self._streams = list(streams)
        if not self._streams:
            raise ValueError("MixStream benötigt mindestens einen Stream.")

    def read(self, frames: int) -> np.ndarray:
        blocks = [stream.read(frames) for stream in self._streams]
        length = min(block.size for block in blocks)
        if length == 0:
            return np.zeros(0, dtype=np.float32)
        mixed = np.zeros(length, dtype=np.float32)
        for block in blocks:
            mixed += block[:length]
        mixed /= float(len(blocks))
        return np.ascontiguousarray(mixed, dtype=np.float32)

    def close(self) -> None:
        for stream in self._streams:
            try:
                stream.close()
            except Exception:  # noqa: BLE001 - Aufräumen darf nicht werfen
                pass


class MixedStream(MixStream):
    """Mischt zwei Streams (Mikro + System) blockweise zu einem Mono-Signal."""

    def __init__(self, primary: CaptureStream, secondary: CaptureStream) -> None:
        super().__init__([primary, secondary])
