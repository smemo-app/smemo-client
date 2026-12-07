"""Tests für die Pegel-Helfer (ohne Audio-Hardware)."""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

CLIENT_ROOT = Path(__file__).resolve().parents[1]
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

from smemo_client.levels import (  # noqa: E402
    MeterSource,
    MeteredStream,
    app_key,
    levels_for_sources,
    mic_key,
    rms_of,
    rms_to_db,
    rms_to_percent,
    system_key,
)


class _FakeStream:
    """Minimaler CaptureStream für Pegel-Tests."""

    def __init__(self, block: np.ndarray) -> None:
        self._block = block
        self.closed = False

    def read(self, frames: int) -> np.ndarray:
        return self._block[:frames]

    def close(self) -> None:
        self.closed = True


def test_source_keys_are_stable() -> None:
    assert mic_key(None) == "mic:default"
    assert mic_key("abc") == "mic:abc"
    assert system_key(None) == "system:default"
    assert system_key("guid") == "system:guid"

    mic = MeterSource("mic", "m1", "Mikrofon 1")
    assert mic.key == "mic:m1"
    assert mic.loopback is False
    assert MeterSource("system", None).loopback is True
    assert levels_for_sources([mic, MeterSource("system", None)]) == {
        "mic:m1": 0.0,
        "system:default": 0.0,
    }

    app = MeterSource("app", "4711", "Teams")
    assert app.key == "app:4711"
    assert app.is_app is True
    assert app.loopback is False
    assert app_key(4711) == "app:4711"


def test_rms_helpers() -> None:
    assert rms_of(np.zeros(1600, dtype=np.float32)) == 0.0
    assert rms_to_percent(0.0) == 0.0
    assert rms_to_db(1.0) == 0.0

    sine = (0.5 * np.sin(np.arange(1600, dtype=np.float32) / 10.0)).astype(np.float32)
    level = rms_of(sine)
    assert 0.3 < level < 0.4
    assert 70.0 < rms_to_percent(level) <= 100.0
    assert 0.0 <= rms_to_percent(1e-4) < 100.0


def test_metered_stream_passes_audio_and_reports_level() -> None:
    block = np.full(100, 0.25, dtype=np.float32)
    seen: list[tuple[str, float]] = []
    stream = MeteredStream(_FakeStream(block), mic_key("m1"), lambda key, value: seen.append((key, value)))

    out = stream.read(100)
    assert np.allclose(out, block)
    assert seen and seen[0][0] == "mic:m1"
    assert abs(seen[0][1] - 0.25) < 1e-6

    stream.close()
