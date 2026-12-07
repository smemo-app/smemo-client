"""Prozess-Audio unter Windows: nur die Tonspur einer Anwendung aufnehmen.

Basiert auf WASAPI-Process-Loopback (``proc-tap``). Fällt das Paket oder die
Windows-Version aus, bleibt alles andere nutzbar – die GUI blendet die
App-Auswahl dann aus (`app_capture_available`).
"""

from __future__ import annotations

import ctypes
import os
import queue
import sys
import threading
import time
from ctypes import wintypes
from dataclasses import dataclass
from math import gcd
from typing import Any, Callable

import numpy as np

from .levels import app_key
from .wavio import SAMPLE_RATE, resample_linear

PROCESS_SAMPLE_RATE = 48_000
PROCESS_CHANNELS = 2
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


def app_capture_available() -> tuple[bool, str]:
    """Ist Prozess-Audio auf diesem Rechner nutzbar?"""
    if sys.platform != "win32":
        return False, "Prozess-Audio gibt es nur unter Windows."
    try:
        import proctap  # noqa: F401
    except Exception as exc:  # noqa: BLE001 - Import kann an der Native-Extension scheitern
        return False, (
            f"proc-tap fehlt ({exc.__class__.__name__}). "
            "Installieren mit: pip install proc-tap"
        )
    return True, "Windows-Audio pro Anwendung (WASAPI Process Loopback)."


@dataclass(slots=True, frozen=True)
class AppProcess:
    """Eine Anwendung mit sichtbarem Fenster (= aufnehmbarer Prozess)."""

    pid: int
    name: str
    title: str = ""

    @property
    def key(self) -> str:
        return app_key(self.pid)

    @property
    def label(self) -> str:
        if self.title and self.title.lower() != self.name.lower():
            return f"{self.title} ({self.name})"
        return self.name


if sys.platform == "win32":
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
else:  # pragma: no cover - nur Windows
    _user32 = None
    _kernel32 = None
    _WNDENUMPROC = None


def _exe_name(pid: int) -> str:
    if _kernel32 is None:
        return ""
    handle = _kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not handle:
        return ""
    try:
        size = wintypes.DWORD(1024)
        buffer = ctypes.create_unicode_buffer(size.value)
        if _kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
            return str(buffer.value).rsplit("\\", 1)[-1]
        return ""
    finally:
        _kernel32.CloseHandle(handle)


def list_apps(limit: int = 80) -> list[AppProcess]:
    """Anwendungen mit sichtbarem Fenster (Grundlage für die App-Auswahl)."""
    if _user32 is None or _WNDENUMPROC is None:
        return []
    own_pid = os.getpid()
    found: dict[int, AppProcess] = {}

    def _callback(hwnd: int, _lparam: int) -> bool:
        if not _user32.IsWindowVisible(hwnd):
            return True
        length = _user32.GetWindowTextLengthW(hwnd)
        title = ""
        if length > 0:
            text = ctypes.create_unicode_buffer(length + 1)
            _user32.GetWindowTextW(hwnd, text, length + 1)
            title = text.value.strip()
        pid = wintypes.DWORD()
        _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if not pid.value or pid.value == own_pid or pid.value in found:
            return True
        name = _exe_name(pid.value)
        if name:
            found[pid.value] = AppProcess(pid=int(pid.value), name=name, title=title)
        return True

    _user32.EnumWindows(_WNDENUMPROC(_callback), 0)
    apps = sorted(
        found.values(),
        key=lambda item: (item.title.lower() or item.name.lower(), item.pid),
    )
    return apps[: max(1, int(limit))]


def open_app_stream(pid: int, *, samplerate: int = SAMPLE_RATE) -> "AppAudioStream":
    """Aufnahmestream für eine Anwendung (48 kHz stereo -> 16 kHz mono)."""
    return AppAudioStream(int(pid), samplerate=samplerate)


def _default_capture_factory() -> Callable[[int], Any]:
    def factory(pid: int) -> Any:
        from proctap import ProcessAudioCapture

        return ProcessAudioCapture(int(pid))

    return factory


class AppAudioStream:
    """CaptureStream: liefert 16-kHz-Mono-Blöcke aus dem Ton einer Anwendung.

    ``proc-tap`` liefert 48 kHz/Stereo/float32. Öffnen, Lesen und Schließen laufen
    bewusst im **selben** Hintergrund-Thread: die native WASAPI-Schnittstelle ist
    thread-gebunden, und das Öffnen kann bei Anwendungen ohne aktive Audio-Session
    blockieren. Der Aufrufer bekommt die Blöcke über eine Queue.
    """

    def __init__(
        self,
        pid: int,
        *,
        samplerate: int = SAMPLE_RATE,
        open_timeout: float = 6.0,
        capture_factory: Callable[[int], Any] | None = None,
    ) -> None:
        self.pid = int(pid)
        self._samplerate = int(samplerate)
        self._open_timeout = max(0.5, float(open_timeout))
        self._factory = capture_factory or _default_capture_factory()
        self._resample = self._build_resampler()
        self._buffer = np.zeros(0, dtype=np.float32)
        self._chunks: "queue.Queue[np.ndarray | None]" = queue.Queue(maxsize=400)
        self._ready = threading.Event()
        self._closed = False
        self._error = ""
        self._thread = threading.Thread(
            target=self._run, name=f"app-capture-{self.pid}", daemon=True
        )
        self._thread.start()
        if not self._ready.wait(self._open_timeout):
            self._closed = True
            raise RuntimeError(
                f"Audio von PID {self.pid} antwortet nicht (spielt die Anwendung Ton?)."
            )
        if self._error:
            self._closed = True
            raise RuntimeError(f"Audio von PID {self.pid} nicht verfügbar: {self._error}")

    # -- Hintergrund-Thread ---------------------------------------------------
    def _run(self) -> None:
        capture: Any | None = None
        try:
            capture = self._factory(self.pid)
            capture.start()
            self._ready.set()
            while not self._closed:
                payload = capture.read(timeout=0.2)
                if not payload:
                    time.sleep(0.005)
                    continue
                chunk = self._convert(payload)
                if chunk.size == 0:
                    continue
                try:
                    self._chunks.put_nowait(chunk)
                except queue.Full:
                    pass  # Echtzeit: lieber verwerfen als Speicher füllen
        except Exception as exc:  # noqa: BLE001 - Fehler an den Leser melden
            if not self._closed:
                self._error = str(exc)
            self._ready.set()
        finally:
            if capture is not None:
                for action in (capture.stop, capture.close):
                    try:
                        action()
                    except Exception:  # noqa: BLE001 - Aufräumen darf nicht werfen
                        pass

    def _build_resampler(self) -> Callable[[np.ndarray], np.ndarray]:
        source = PROCESS_SAMPLE_RATE
        target = self._samplerate
        if source == target:
            return lambda samples: samples
        try:
            from scipy.signal import resample_poly
        except Exception:  # noqa: BLE001 - scipy ist optional
            return lambda samples: resample_linear(samples, source, target)
        divisor = gcd(source, target)
        up, down = target // divisor, source // divisor

        def _apply(samples: np.ndarray) -> np.ndarray:
            return np.ascontiguousarray(resample_poly(samples, up, down), dtype=np.float32)

        return _apply

    def _convert(self, payload: bytes) -> np.ndarray:
        audio = np.frombuffer(payload, dtype=np.float32)
        if audio.size == 0:
            return audio
        if audio.size % PROCESS_CHANNELS == 0:
            audio = audio.reshape(-1, PROCESS_CHANNELS).mean(axis=1)
        return self._resample(np.ascontiguousarray(audio, dtype=np.float32))

    # -- CaptureStream -------------------------------------------------------
    def read(self, frames: int) -> np.ndarray:
        frames = max(1, int(frames))
        if self._error and not self._closed:
            raise RuntimeError(self._error)
        if self._closed:
            return np.zeros(frames, dtype=np.float32)
        deadline = time.monotonic() + 0.5
        while self._buffer.size < frames and time.monotonic() < deadline:
            try:
                chunk = self._chunks.get(timeout=0.1)
            except queue.Empty:
                continue
            if chunk is None:
                break
            self._buffer = np.concatenate([self._buffer, chunk])
        if self._buffer.size == 0:
            # Gerade kein Ton: Stille liefern, damit die Spur weiterläuft.
            return np.zeros(frames, dtype=np.float32)
        take = min(frames, self._buffer.size)
        block = self._buffer[:take].copy()
        self._buffer = self._buffer[take:]
        if take < frames:
            block = np.concatenate([block, np.zeros(frames - take, dtype=np.float32)])
        return np.ascontiguousarray(block, dtype=np.float32)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self._chunks.put_nowait(None)
        except queue.Full:
            pass
        self._thread.join(timeout=1.5)


__all__ = [
    "AppAudioStream",
    "AppProcess",
    "PROCESS_CHANNELS",
    "PROCESS_SAMPLE_RATE",
    "app_capture_available",
    "app_key",
    "list_apps",
    "open_app_stream",
]
