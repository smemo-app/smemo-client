"""Client-Tests: Recorder mit Datei-Backend und Fake-API (ohne Audio-Hardware)."""

from __future__ import annotations

import sys
import threading
import time
import wave
from pathlib import Path

import numpy as np
import pytest

CLIENT_ROOT = Path(__file__).resolve().parents[1]
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

from smemo_client.levels import mic_key  # noqa: E402
from smemo_client.recorder import Recorder, RecordOptions  # noqa: E402
from smemo_client import recordings_crypto  # noqa: E402
from smemo_client.wavio import pcm16_bytes, read_wav, resample_linear, write_wav  # noqa: E402


class FakeApi:
    """Minimal-Double der Capture-API."""

    def __init__(self) -> None:
        self.chunks: list[dict] = []
        self.finished: list[str] = []
        self.created: list[dict] = []

    def create_capture(self, *, title, source, live, language="", speakers=0):
        self.created.append(
            {"title": title, "source": source, "live": live, "speakers": speakers}
        )
        roles = {
            "mic": ["microphone"],
            "system": ["system"],
            "mixed": ["mixed"],
            "split": ["microphone", "system"],
        }[source]
        return {
            "session_id": "session-1",
            "tracks": [{"id": f"track-{index}", "role": role} for index, role in enumerate(roles)],
        }

    def upload_chunk(self, session_id, track_id, seq, payload):
        self.chunks.append(
            {"session_id": session_id, "track": track_id, "seq": seq, "bytes": len(payload)}
        )
        return {"duration_ms": 0}

    def finish(self, session_id):
        self.finished.append(session_id)
        return {"session": {"id": session_id}}


@pytest.fixture()
def wav_file(tmp_path: Path) -> Path:
    sample_rate = 16_000
    timeline = np.arange(int(6 * sample_rate), dtype=np.float32) / sample_rate
    samples = (0.2 * np.sin(2 * np.pi * 440 * timeline)).astype(np.float32)
    path = tmp_path / "input.wav"
    write_wav(path, samples, sample_rate)
    return path


def test_recorder_chunks_and_finishes(tmp_path: Path, wav_file: Path) -> None:
    api = FakeApi()
    options = RecordOptions(
        source="split",
        title="Test",
        chunk_seconds=2.0,
        block_seconds=0.25,
        simulate=wav_file,
        out_dir=tmp_path / "out",
    )
    summary = Recorder(options, api).run()

    assert api.created[0]["source"] == "split"
    assert api.finished == ["session-1"]
    assert summary["pipeline_started"] is True
    assert not summary["errors"]

    tracks = {item["role"]: item for item in summary["tracks"]}
    assert set(tracks) == {"microphone", "system"}
    for item in tracks.values():
        assert item["seconds"] == pytest.approx(6.0, abs=0.3)
        assert item["chunks"] >= 3
        assert Path(item["pcm"]).is_file()
        assert Path(item["wav"]).is_file()

    # Sequenznummern sind lückenlos je Track
    for track_id in {"track-0", "track-1"}:
        sequences = [chunk["seq"] for chunk in api.chunks if chunk["track"] == track_id]
        assert sequences == list(range(len(sequences)))


def test_recorder_offline_mode(tmp_path: Path, wav_file: Path) -> None:
    options = RecordOptions(
        source="mic",
        chunk_seconds=1.0,
        simulate=wav_file,
        out_dir=tmp_path / "offline",
        upload=False,
    )
    summary = Recorder(options, None).run()
    assert summary["tracks"][0]["uploaded_bytes"] == 0
    assert summary["tracks"][0]["wav"] is not None
    assert "pipeline_started" not in summary


def test_recorder_can_encrypt_local_files(
    tmp_path: Path, wav_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``encrypt_recordings=True``: WAV/PCM liegen danach versiegelt auf der Platte."""
    monkeypatch.setenv("SMEMO_RECORDER_CONFIG", str(tmp_path / "recorder.json"))
    options = RecordOptions(
        source="mic",
        chunk_seconds=1.0,
        simulate=wav_file,
        out_dir=tmp_path / "encrypted",
        upload=False,
        encrypt_recordings=True,
    )
    summary = Recorder(options, None).run()
    assert summary["encrypted"], summary
    assert not summary.get("encryption_error")
    for item in summary["tracks"]:
        assert recordings_crypto.is_sealed(item["wav"])
        assert recordings_crypto.is_sealed(item["pcm"])
    restored = recordings_crypto.open_file(
        summary["tracks"][0]["wav"], tmp_path / "open.wav"
    )
    assert restored.stat().st_size > 44


def test_recorder_forwards_speaker_hint(tmp_path: Path, wav_file: Path) -> None:
    api = FakeApi()
    options = RecordOptions(
        source="split",
        chunk_seconds=2.0,
        simulate=wav_file,
        out_dir=tmp_path / "hint",
        speakers=3,
    )
    Recorder(options, api).run()
    assert api.created[0]["speakers"] == 3


def test_recorder_rejects_unknown_source(wav_file: Path) -> None:
    with pytest.raises(ValueError):
        Recorder(RecordOptions(source="nope", simulate=wav_file), FakeApi()).run()


def test_recorder_uses_apps_without_default_loopback() -> None:
    """Nur Programme ausgewählt -> kein Standard-Loopback dazumischen."""
    recorder = Recorder(RecordOptions(source="system", apps=(4711,)))
    assert recorder._device_ids("system") == ()
    assert recorder._device_ids("mic") == (None,)

    with_devices = Recorder(
        RecordOptions(source="system", apps=(4711,), system_devices=("dev-1",))
    )
    assert with_devices._device_ids("system") == ("dev-1",)


def test_recorder_mixes_devices_and_reports_levels(tmp_path: Path, wav_file: Path) -> None:
    second = tmp_path / "second.wav"
    timeline = np.arange(int(6 * 16_000), dtype=np.float32) / 16_000
    write_wav(second, (0.3 * np.sin(2 * np.pi * 880 * timeline)).astype(np.float32), 16_000)

    api = FakeApi()
    levels: dict[str, float] = {}
    options = RecordOptions(
        source="mic",
        chunk_seconds=2.0,
        simulate=wav_file,
        out_dir=tmp_path / "multi",
        mic_devices=(str(wav_file), str(second)),
    )
    summary = Recorder(options, api, on_level=lambda values: levels.update(values)).run()

    tracks = {item["role"]: item for item in summary["tracks"]}
    assert set(tracks) == {"microphone"}
    assert tracks["microphone"]["seconds"] == pytest.approx(6.0, abs=0.3)
    assert api.finished == ["session-1"]
    # Pegel wird je Gerät gemeldet (nicht nur je Spur)
    assert set(levels) == {mic_key(str(wav_file)), mic_key(str(second))}
    assert all(value >= 0.0 for value in levels.values())


def test_recorder_ignores_audio_while_paused(tmp_path: Path, wav_file: Path) -> None:
    recorder = Recorder(
        RecordOptions(
            source="mic",
            chunk_seconds=0.2,
            block_seconds=0.1,
            simulate=wav_file,
            simulate_realtime=True,
            out_dir=tmp_path / "pause",
        ),
        FakeApi(),
    )
    result: dict = {}
    worker = threading.Thread(target=lambda: result.update(recorder.run()), daemon=True)
    worker.start()
    time.sleep(0.4)
    recorder.request_pause()
    assert recorder.paused
    time.sleep(0.5)
    recorder.request_resume()
    assert not recorder.paused
    time.sleep(0.3)
    recorder.request_stop()
    worker.join(timeout=10)

    assert not worker.is_alive()
    assert result["errors"] == []
    track = result["tracks"][0]
    # In 1,2 s Wandzeit wurde nur ca. 0,7 s aufgenommen (Pause verworfen)
    assert track["seconds"] < 1.15
    assert result["paused_seconds"] >= 0.3
    assert Path(track["wav"]).is_file()


def test_wavio_roundtrip(tmp_path: Path) -> None:
    samples = np.array([0.0, 0.5, -0.5, 1.0], dtype=np.float32)
    path = tmp_path / "test.wav"
    write_wav(path, samples, 16_000)
    loaded, rate = read_wav(path)
    assert rate == 16_000
    assert np.allclose(loaded, samples, atol=1e-3)

    with wave.open(str(path), "rb") as handle:
        assert handle.getnchannels() == 1
        assert handle.getsampwidth() == 2


def test_pcm_and_resample_helpers() -> None:
    payload = pcm16_bytes(np.array([0.0, 1.0, -1.0], dtype=np.float32))
    assert payload == b"\x00\x00\xff\x7f\x01\x80"
    audio = resample_linear(np.zeros(160, dtype=np.float32), 160, 320)
    assert audio.size == 320
