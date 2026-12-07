"""Pegel-Helfer: RMS -> dB/Prozent, Meter-Keys und Pegel-Vorschau.

Wird von der GUI (``smemo_client.gui``) und vom ``Recorder`` genutzt, damit
Vorhör-Pegel und Aufnahme-Pegel identisch skaliert und benannt sind.
"""

from __future__ import annotations

import math
import threading
import time
from dataclasses import dataclass
from typing import Callable, Iterable, Sequence

import numpy as np

from .capture import CaptureBackend, CaptureStream, create_backend
from .wavio import SAMPLE_RATE

_METER_KINDS = ("mic", "system", "app")


def source_key(kind: str, device_id: str | None) -> str:
    """Stabiler Schlüssel einer Quelle, z. B. ``mic:default``/``system:<guid>``."""
    normalised = (kind or "").strip().lower()
    if normalised not in _METER_KINDS:
        raise ValueError(
            f"Unbekannte Quellenart '{kind}'. Erlaubt: {', '.join(_METER_KINDS)}"
        )
    return f"{normalised}:{device_id or 'default'}"


def mic_key(device_id: str | None) -> str:
    return source_key("mic", device_id)


def system_key(device_id: str | None) -> str:
    return source_key("system", device_id)


def app_key(pid: int | str | None) -> str:
    """Schlüssel einer Anwendung (Prozess-Audio)."""
    return source_key("app", str(pid) if pid is not None else None)


def rms_of(block: np.ndarray) -> float:
    """Effektivwert eines Blocks (float32, Bereich -1 .. 1)."""
    audio = np.asarray(block, dtype=np.float32)
    if audio.size == 0:
        return 0.0
    return float(np.sqrt(np.mean(np.square(audio, dtype=np.float32))))


def rms_to_db(rms: float) -> float:
    """RMS -> dBFS (auf -120 dB begrenzt)."""
    return 20.0 * math.log10(max(float(rms), 1e-6))


def rms_to_percent(rms: float) -> float:
    """RMS -> Prozent für Pegelbalken (-60 dB .. 0 dB -> 0 .. 100)."""
    decibel = rms_to_db(rms)
    return max(0.0, min(100.0, (decibel + 60.0) / 60.0 * 100.0))


class MeteredStream:
    """Reicht einen Stream durch und meldet nach jedem Block den RMS-Pegel."""

    def __init__(
        self,
        stream: CaptureStream,
        key: str,
        sink: Callable[[str, float], None],
    ) -> None:
        self._stream = stream
        self._key = key
        self._sink = sink

    def read(self, frames: int) -> np.ndarray:
        block = self._stream.read(frames)
        try:
            self._sink(self._key, rms_of(block))
        except Exception:  # noqa: BLE001 - Pegelmeldung darf Aufnahme nicht stören
            pass
        return block

    def close(self) -> None:
        self._stream.close()


@dataclass(slots=True, frozen=True)
class MeterSource:
    """Eine Quelle für die Pegel-Vorschau (ohne Aufnahme)."""

    kind: str
    device_id: str | None = None
    label: str = ""

    @property
    def key(self) -> str:
        return source_key(self.kind, self.device_id)

    @property
    def loopback(self) -> bool:
        return (self.kind or "").strip().lower() == "system"

    @property
    def is_app(self) -> bool:
        return (self.kind or "").strip().lower() == "app"


class LevelMonitor:
    """Öffnet Quellen kurzzeitig und liefert fortlaufend Pegel (Vorhören).

    Läuft in Daemon-Threads, blockiert also nie die Oberfläche. Fehler beim
    Öffnen eines Geräts werden über ``on_error`` gemeldet.
    """

    def __init__(
        self,
        sources: Iterable[MeterSource],
        *,
        backend: str = "soundcard",
        samplerate: int = SAMPLE_RATE,
        block_seconds: float = 0.1,
        publish_interval: float = 0.1,
    ) -> None:
        self._sources: tuple[MeterSource, ...] = tuple(sources)
        self._backend_name = backend
        self._samplerate = int(samplerate)
        self._frames = max(1, int(block_seconds * self._samplerate))
        self._publish_interval = max(0.0, float(publish_interval))
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self._streams: list[CaptureStream] = []
        self._lock = threading.Lock()
        self._levels: dict[str, float] = {}
        self._last_publish = 0.0
        self._on_level: Callable[[dict[str, float]], None] = lambda _levels: None
        self._on_error: Callable[[str], None] = lambda _message: None

    @property
    def keys(self) -> tuple[str, ...]:
        return tuple(source.key for source in self._sources)

    def start(
        self,
        on_level: Callable[[dict[str, float]], None],
        on_error: Callable[[str], None] | None = None,
    ) -> None:
        self._on_level = on_level
        if on_error is not None:
            self._on_error = on_error
        self._stop.clear()
        backend = create_backend(self._backend_name)
        for source in self._sources:
            thread = threading.Thread(
                target=self._run,
                args=(backend, source),
                name=f"meter-{source.key}",
                daemon=True,
            )
            thread.start()
            self._threads.append(thread)

    def stop(self) -> None:
        self._stop.set()
        for thread in list(self._threads):
            thread.join(timeout=0.4)
        self._threads.clear()
        with self._lock:
            streams = list(self._streams)
            self._streams.clear()
        for stream in streams:
            try:
                stream.close()
            except Exception:  # noqa: BLE001 - Aufräumen darf nicht werfen
                pass

    # -- intern --------------------------------------------------------------
    def _open_stream(self, backend: CaptureBackend, source: MeterSource) -> CaptureStream:
        if source.is_app:
            from .apps import open_app_stream  # lokaler Import: kein Modul-Zyklus

            return open_app_stream(int(str(source.device_id)), samplerate=self._samplerate)
        return backend.open(
            device_id=source.device_id,
            loopback=source.loopback,
            samplerate=self._samplerate,
            channels=1,
        )

    def _run(self, backend, source: MeterSource) -> None:
        stream: CaptureStream | None = None
        try:
            stream = self._open_stream(backend, source)
            with self._lock:
                self._streams.append(stream)
            while not self._stop.is_set():
                block = stream.read(self._frames)
                if self._stop.is_set():
                    break
                self._publish(source.key, rms_of(block))
        except Exception as exc:  # noqa: BLE001 - Fehler an die GUI melden
            if not self._stop.is_set():
                self._on_error(f"{source.label or source.key}: {exc}")
        finally:
            if stream is not None:
                with self._lock:
                    if stream in self._streams:
                        self._streams.remove(stream)
                try:
                    stream.close()
                except Exception:  # noqa: BLE001
                    pass

    def _publish(self, key: str, value: float) -> None:
        with self._lock:
            self._levels[key] = float(value)
            now = time.monotonic()
            if now - self._last_publish < self._publish_interval:
                return
            self._last_publish = now
            snapshot = dict(self._levels)
        self._on_level(snapshot)


def levels_for_sources(sources: Sequence[MeterSource]) -> dict[str, float]:
    """Null-Pegel für alle Quellen (z. B. nach Stopp/Pause)."""
    return {source.key: 0.0 for source in sources}


__all__ = [
    "LevelMonitor",
    "MeterSource",
    "MeteredStream",
    "app_key",
    "levels_for_sources",
    "mic_key",
    "rms_of",
    "rms_to_db",
    "rms_to_percent",
    "source_key",
    "system_key",
]
