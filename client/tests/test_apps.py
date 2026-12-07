"""Tests für Prozess-Audio (ohne echte Audio-Hardware)."""

from __future__ import annotations

import sys
import time
from pathlib import Path

import numpy as np
import pytest

CLIENT_ROOT = Path(__file__).resolve().parents[1]
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

from smemo_client.apps import (  # noqa: E402
    AppAudioStream,
    AppProcess,
    app_capture_available,
    app_key,
    list_apps,
)
from smemo_client.levels import MeterSource, source_key  # noqa: E402


class FakeCapture:
    """Minimal-Double für ``proc-tap.ProcessAudioCapture``."""

    def __init__(self, payloads: list[bytes] | None = None) -> None:
        self._payloads = list(payloads or [])
        self.started = False
        self.stopped = False
        self.closed = False

    def start(self) -> None:
        self.started = True

    def stop(self) -> None:
        self.stopped = True

    def close(self) -> None:
        self.closed = True

    def read(self, timeout: float = 1.0) -> bytes | None:
        if not self._payloads:
            return None
        return self._payloads.pop(0)


def _stereo_tone(
    seconds: float = 0.1,
    rate: int = 48_000,
    freq: float = 440.0,
    amp: float = 0.4,
) -> bytes:
    timeline = np.arange(int(rate * seconds), dtype=np.float32) / rate
    tone = (amp * np.sin(2 * np.pi * freq * timeline)).astype(np.float32)
    return np.column_stack([tone, tone]).ravel().astype(np.float32).tobytes()


def test_app_keys_and_labels() -> None:
    assert app_key(4711) == "app:4711"
    assert app_key("4711") == "app:4711"
    assert source_key("app", "4711") == "app:4711"

    entry = AppProcess(pid=4711, name="ms-teams.exe", title="Teams")
    assert entry.key == "app:4711"
    assert entry.label == "Teams (ms-teams.exe)"
    assert AppProcess(pid=1, name="vlc.exe").label == "vlc.exe"

    source = MeterSource("app", "4711", "Teams")
    assert source.key == "app:4711"
    assert source.is_app
    assert not source.loopback


def test_app_stream_resamples_to_16k_mono() -> None:
    payloads = [_stereo_tone() for _ in range(3)]
    capture = FakeCapture(payloads)
    stream = AppAudioStream(4711, capture_factory=lambda _pid: capture)

    assert capture.started
    block = stream.read(1600)
    assert block.size == 1600
    assert block.dtype == np.float32
    assert 0.2 < float(np.sqrt(np.mean(block**2))) < 0.5

    stream.close()
    assert capture.stopped and capture.closed


def test_app_stream_returns_silence_without_audio() -> None:
    stream = AppAudioStream(4711, capture_factory=lambda _pid: FakeCapture())
    block = stream.read(800)
    assert block.size == 800
    assert float(np.abs(block).max()) == 0.0
    stream.close()


def test_app_stream_reports_capture_errors() -> None:
    def failing(_pid: int):
        raise RuntimeError("kein Audio")

    with pytest.raises(RuntimeError, match="nicht verfügbar"):
        AppAudioStream(4711, capture_factory=failing)


def test_app_stream_times_out_on_slow_capture() -> None:
    def slow(_pid: int):
        time.sleep(2.0)
        return FakeCapture()

    started = time.monotonic()
    with pytest.raises(RuntimeError, match="antwortet nicht"):
        # Timeout wird intern auf mindestens 0,5 s begrenzt.
        AppAudioStream(4711, open_timeout=0.2, capture_factory=slow)
    assert time.monotonic() - started < 1.2


def test_availability_and_app_listing() -> None:
    available, detail = app_capture_available()
    assert isinstance(available, bool)
    assert isinstance(detail, str) and detail

    apps = list_apps()
    assert isinstance(apps, list)
    for item in apps:
        assert item.pid > 0
        assert item.name
