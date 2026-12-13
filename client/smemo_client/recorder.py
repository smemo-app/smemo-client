"""Aufnahme-Orchestrierung: Streams öffnen -> Chunks bilden -> hochladen -> Finish."""

from __future__ import annotations

import queue
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import numpy as np

from .capture import CaptureBackend, CaptureStream, MixedStream, MixStream, create_backend
from .levels import MeteredStream, app_key, mic_key, system_key
from .recordings_crypto import RecordingCryptoError, seal_paths
from .wavio import SAMPLE_RATE, pcm16_bytes, write_wav_from_pcm

SOURCE_PLANS: dict[str, list[tuple[str, str]]] = {
    "mic": [("microphone", "mic")],
    "system": [("system", "system")],
    "mixed": [("mixed", "mixed")],
    "split": [("microphone", "mic"), ("system", "system")],
}


@dataclass(slots=True)
class RecordOptions:
    source: str = "split"
    title: str = ""
    language: str = ""
    live: bool = False
    chunk_seconds: float = 5.0
    block_seconds: float = 0.25
    sample_rate: int = SAMPLE_RATE
    channels: int = 1
    duration: float | None = None
    out_dir: Path | None = None
    mic_device: str | None = None
    system_device: str | None = None
    simulate: Path | None = None
    upload: bool = True
    backend: str = "soundcard"
    # Erwartete Sprecherzahl inklusive der aufnehmenden Person (0 = automatisch).
    speakers: int = 0
    # Mehrere Geräte je Spur (GUI): leere Tupel -> Einzelgerät/Standard benutzen.
    mic_devices: tuple[str | None, ...] = ()
    system_devices: tuple[str | None, ...] = ()
    # Prozess-Audio (Windows): PIDs von Anwendungen, deren Ton mit aufgenommen wird.
    apps: tuple[int, ...] = ()
    # Simulationsdatei in Echtzeit abspielen (GUI-Demo und Tests).
    simulate_realtime: bool = False
    # Lokale Aufnahmen (WAV/PCM) nach dem Stoppen verschlüsseln.
    encrypt_recordings: bool = False


@dataclass
class TrackState:
    role: str
    kind: str
    track_id: str = ""
    blocks: "queue.Queue[np.ndarray]" = field(default_factory=queue.Queue)
    buffer: list[np.ndarray] = field(default_factory=list)
    buffered_samples: int = 0
    seq: int = 0
    uploaded_bytes: int = 0
    total_samples: int = 0
    error: str = ""
    finished: bool = False
    pcm_path: Path | None = None


class Recorder:
    def __init__(
        self,
        options: RecordOptions,
        api: Any | None = None,
        *,
        on_status: Callable[[str], None] | None = None,
        on_level: Callable[[dict[str, float]], None] | None = None,
    ) -> None:
        self.options = options
        self.api = api
        self.on_status = on_status or (lambda _message: None)
        self.on_level = on_level or (lambda _levels: None)
        self._stop = threading.Event()
        self._pause = threading.Event()
        self._session_id = ""
        self.chunk_samples = max(1, int(options.chunk_seconds * options.sample_rate))
        self.block_frames = max(1, int(options.block_seconds * options.sample_rate))
        self._levels: dict[str, float] = {}
        self._level_lock = threading.Lock()
        self._last_level_emit = 0.0
        self._level_interval = 0.1
        self._paused_seconds = 0.0

    # -- öffentliche API -----------------------------------------------------
    def request_stop(self) -> None:
        self._stop.set()

    def request_pause(self) -> None:
        """Aufnahme anhalten: es wird weiter gelesen, aber nichts gespeichert."""
        self._pause.set()
        self._emit_levels(force=True)

    def request_resume(self) -> None:
        self._pause.clear()

    @property
    def paused(self) -> bool:
        return self._pause.is_set()

    @property
    def session_id(self) -> str:
        return self._session_id

    def run(self) -> dict[str, Any]:
        backend = self._make_backend()
        plans = SOURCE_PLANS.get(self.options.source)
        if plans is None:
            raise ValueError(
                f"Unbekannte Quelle '{self.options.source}'. Erlaubt: {', '.join(SOURCE_PLANS)}"
            )

        session = self._create_session()
        self._session_id = session["session_id"]
        tracks = self._build_states(session, plans)
        out_dir = Path(self.options.out_dir or Path("recordings") / self._session_id)
        out_dir.mkdir(parents=True, exist_ok=True)
        for state in tracks:
            state.pcm_path = out_dir / f"{state.role}.pcm"

        streams: list[CaptureStream] = []
        threads: list[threading.Thread] = []
        try:
            for state in tracks:
                stream = self._open_stream(backend, state)
                streams.append(stream)
                thread = threading.Thread(
                    target=self._reader_loop,
                    args=(state, stream),
                    name=f"capture-{state.role}",
                    daemon=True,
                )
                thread.start()
                threads.append(thread)

            self.on_status(
                "Aufnahme läuft – Stoppen beendet die Aufnahme und startet die Verarbeitung."
            )
            deadline = (
                time.monotonic() + self.options.duration
                if self.options.duration and self.options.duration > 0
                else None
            )
            self._pump(tracks, deadline)
        finally:
            self._stop.set()
            for thread in threads:
                thread.join(timeout=2.0)
            for state in tracks:
                self._flush(state, force=True)
            for stream in streams:
                try:
                    stream.close()
                except Exception:  # noqa: BLE001
                    pass

        summary = self._summarize(tracks, out_dir)
        if self.options.encrypt_recordings:
            # Optional (Installer-Frage): lokale Mitschnitte at rest verschlüsseln.
            paths = [
                Path(item[key])
                for item in summary["tracks"]
                for key in ("wav", "pcm")
                if item.get(key)
            ]
            try:
                summary["encrypted"] = [str(path) for path in seal_paths(paths)]
            except (OSError, RecordingCryptoError) as exc:
                summary["encryption_error"] = str(exc)
                summary["errors"].append(f"Verschlüsselung fehlgeschlagen: {exc}")
        if self.options.upload and self.api is not None and not self._has_errors(tracks):
            try:
                self.api.finish(self._session_id)
                summary["pipeline_started"] = True
            except Exception as exc:  # noqa: BLE001
                summary["pipeline_started"] = False
                summary["pipeline_error"] = str(exc)
        return summary

    # -- intern --------------------------------------------------------------
    def _make_backend(self) -> CaptureBackend:
        if self.options.simulate is not None:
            return create_backend(
                "file", path=self.options.simulate, realtime=self.options.simulate_realtime
            )
        return create_backend(self.options.backend)

    def _create_session(self) -> dict[str, Any]:
        if self.options.upload and self.api is not None:
            return self.api.create_capture(
                title=self.options.title,
                source=self.options.source,
                live=self.options.live,
                language=self.options.language,
                speakers=self.options.speakers,
            )
        return {
            "session_id": time.strftime("local-%Y%m%d-%H%M%S"),
            "tracks": [
                {"id": role, "role": role} for role, _kind in SOURCE_PLANS[self.options.source]
            ],
        }

    def _build_states(
        self, session: dict[str, Any], plans: list[tuple[str, str]]
    ) -> list[TrackState]:
        server_tracks = list(session.get("tracks") or [])
        states: list[TrackState] = []
        used: set[int] = set()
        for role, kind in plans:
            track_id = role
            for index, track in enumerate(server_tracks):
                if index in used:
                    continue
                if str(track.get("role")) == role:
                    track_id = str(track.get("id"))
                    used.add(index)
                    break
            states.append(TrackState(role=role, kind=kind, track_id=track_id))
        return states

    def _open_stream(self, backend: CaptureBackend, state: TrackState) -> CaptureStream:
        if state.kind == "mic":
            return self._mix_kind(backend, "mic")
        if state.kind == "system":
            return self._mix_kind(backend, "system")
        return MixedStream(self._mix_kind(backend, "mic"), self._mix_kind(backend, "system"))

    def _device_ids(self, kind: str) -> tuple[str | None, ...]:
        """Geräte einer Spur: Liste aus der GUI oder Einzelgerät/Standard (None)."""
        if kind == "system":
            if self.options.system_devices:
                return tuple(self.options.system_devices)
            if self.options.apps:
                # Nur Anwendungen ausgewählt -> kein Standard-Loopback dazumischen.
                return ()
            return (self.options.system_device,)
        if self.options.mic_devices:
            return tuple(self.options.mic_devices)
        return (self.options.mic_device,)

    def _mix_kind(self, backend: CaptureBackend, kind: str) -> CaptureStream:
        """Öffnet alle Quellen einer Spur und mischt sie (Pegel je Quelle)."""
        common = {
            "samplerate": self.options.sample_rate,
            "channels": self.options.channels,
        }
        loopback = kind == "system"
        streams: list[CaptureStream] = []
        for device_id in self._device_ids(kind):
            stream = backend.open(device_id=device_id, loopback=loopback, **common)
            key = system_key(device_id) if loopback else mic_key(device_id)
            streams.append(MeteredStream(stream, key, self._record_level))
        if loopback and self.options.apps:
            from .apps import open_app_stream  # lokaler Import: kein Modul-Zyklus

            for pid in self.options.apps:
                stream = open_app_stream(int(pid), samplerate=self.options.sample_rate)
                streams.append(MeteredStream(stream, app_key(pid), self._record_level))
        if not streams:
            raise RuntimeError(f"Keine Audioquelle für '{kind}' ausgewählt.")
        return streams[0] if len(streams) == 1 else MixStream(streams)

    def _record_level(self, key: str, value: float) -> None:
        with self._level_lock:
            self._levels[key] = float(value)
            now = time.monotonic()
            if now - self._last_level_emit < self._level_interval:
                return
            self._last_level_emit = now
            snapshot = dict(self._levels)
        self.on_level(snapshot)

    def _emit_levels(self, *, force: bool = False) -> None:
        """Pegel an die Oberfläche melden (pausiert: alle auf 0)."""
        with self._level_lock:
            if not self._levels:
                return
            now = time.monotonic()
            if not force and now - self._last_level_emit < self._level_interval:
                return
            self._last_level_emit = now
            snapshot = (
                {key: 0.0 for key in self._levels}
                if self._pause.is_set()
                else dict(self._levels)
            )
        self.on_level(snapshot)

    def _reader_loop(self, state: TrackState, stream: CaptureStream) -> None:
        empty_reads = 0
        try:
            while not self._stop.is_set():
                block = stream.read(self.block_frames)
                if block is None or block.size == 0:
                    empty_reads += 1
                    if empty_reads >= 3:
                        # Quelle erschöpft (z. B. Simulationsdatei) oder Gerät liefert nichts.
                        state.finished = True
                        return
                    time.sleep(0.02)
                    continue
                empty_reads = 0
                state.blocks.put(block)
        except Exception as exc:  # noqa: BLE001 - Fehler an Hauptthread melden
            state.error = f"{state.role}: {exc}"
            self._stop.set()

    def _pump(self, tracks: list[TrackState], deadline: float | None) -> None:
        pause_started: float | None = None
        try:
            while not self._stop.is_set():
                if self._pause.is_set():
                    # Pause: weiterlesen, aber verwerfen (Gerät bleibt offen).
                    if pause_started is None:
                        pause_started = time.monotonic()
                    for state in tracks:
                        self._drain(state)
                    self._stop.wait(0.05)
                    continue
                if pause_started is not None:
                    paused = time.monotonic() - pause_started
                    self._paused_seconds += paused
                    if deadline is not None:
                        deadline += paused
                    pause_started = None
                received = False
                for state in tracks:
                    try:
                        block = state.blocks.get(timeout=0.2)
                    except queue.Empty:
                        continue
                    received = True
                    state.buffer.append(block)
                    state.buffered_samples += block.size
                    state.total_samples += block.size
                    if state.buffered_samples >= self.chunk_samples:
                        self._flush(state)
                if deadline is not None and time.monotonic() >= deadline:
                    self._stop.set()
                exhausted = all(
                    (state.finished or state.error) and state.blocks.empty() for state in tracks
                )
                if exhausted and not received:
                    self._stop.set()
                if all(state.error for state in tracks) and not received:
                    self._stop.set()
        finally:
            if pause_started is not None:
                self._paused_seconds += time.monotonic() - pause_started
            self._emit_levels(force=True)

    @staticmethod
    def _drain(state: TrackState) -> None:
        """Während der Pause eintreffende Blöcke verwerfen."""
        while True:
            try:
                state.blocks.get_nowait()
            except queue.Empty:
                return

    def _flush(self, state: TrackState, *, force: bool = False) -> None:
        if state.buffered_samples == 0:
            return
        if not force and state.buffered_samples < self.chunk_samples:
            return
        samples = (
            np.concatenate(state.buffer) if len(state.buffer) > 1 else state.buffer[0].copy()
        )
        state.buffer.clear()
        state.buffered_samples = 0
        payload = pcm16_bytes(samples)
        if state.pcm_path is not None:
            with state.pcm_path.open("ab") as handle:
                handle.write(payload)
        if self.options.upload and self.api is not None:
            try:
                self.api.upload_chunk(self._session_id, state.track_id, state.seq, payload)
            except Exception as exc:  # noqa: BLE001
                state.error = str(exc)
                self._stop.set()
                return
            state.seq += 1
            state.uploaded_bytes += len(payload)

    def _summarize(self, tracks: list[TrackState], out_dir: Path) -> dict[str, Any]:
        result: list[dict[str, Any]] = []
        for state in tracks:
            wav_path = None
            if state.pcm_path is not None:
                wav_path = write_wav_from_pcm(
                    state.pcm_path,
                    out_dir / f"{state.role}.wav",
                    self.options.sample_rate,
                )
            result.append(
                {
                    "role": state.role,
                    "track_id": state.track_id,
                    "seconds": round(state.total_samples / self.options.sample_rate, 2),
                    "uploaded_bytes": state.uploaded_bytes,
                    "chunks": state.seq,
                    "pcm": str(state.pcm_path) if state.pcm_path else None,
                    "wav": str(wav_path) if wav_path else None,
                    "error": state.error,
                }
            )
        return {
            "session_id": self._session_id,
            "out_dir": str(out_dir),
            "tracks": result,
            "paused_seconds": round(self._paused_seconds, 2),
            "errors": [item["error"] for item in result if item["error"]],
        }

    @staticmethod
    def _has_errors(tracks: list[TrackState]) -> bool:
        return any(bool(state.error) for state in tracks)


__all__ = ["Recorder", "RecordOptions", "SOURCE_PLANS"]

