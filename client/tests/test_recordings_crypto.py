"""Tests für die optionale Verschlüsselung lokaler Aufnahmen."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

CLIENT_ROOT = Path(__file__).resolve().parents[1]
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

from smemo_client import recordings_crypto as rc  # noqa: E402


def _sample(tmp_path: Path, name: str = "aufnahme.wav", size: int = 300_000) -> Path:
    path = tmp_path / name
    path.write_bytes(b"RIFF" + bytes(range(256)) * (size // 256) + b"WAVE")
    return path


def test_seal_and_open_roundtrip(tmp_path: Path) -> None:
    config = tmp_path / "recorder.json"
    source = _sample(tmp_path)
    original = source.read_bytes()
    assert rc.seal_file(source, config_file=config) is True
    assert rc.is_sealed(source)
    assert source.read_bytes() != original
    restored = tmp_path / "restored.wav"
    written = rc.open_file(source, restored, config_file=config)
    assert written == restored
    assert restored.read_bytes() == original


def test_seal_is_idempotent(tmp_path: Path) -> None:
    config = tmp_path / "recorder.json"
    source = _sample(tmp_path)
    assert rc.seal_file(source, config_file=config) is True
    assert rc.seal_file(source, config_file=config) is False


def test_key_is_stable(tmp_path: Path) -> None:
    config = tmp_path / "recorder.json"
    assert rc.key(config) == rc.key(config)
    assert len(rc.key(config)) == 32


def test_wrong_key_is_rejected(tmp_path: Path) -> None:
    source = _sample(tmp_path)
    rc.seal_file(source, config_file=tmp_path / "a" / "recorder.json")
    with pytest.raises(rc.RecordingCryptoError):
        rc.open_file(source, None, config_file=tmp_path / "b" / "recorder.json")


def test_renamed_file_is_rejected(tmp_path: Path) -> None:
    config = tmp_path / "recorder.json"
    source = _sample(tmp_path)
    rc.seal_file(source, config_file=config)
    renamed = source.with_name("umbenannt.wav")
    source.replace(renamed)
    with pytest.raises(rc.RecordingCryptoError):
        rc.open_file(renamed, None, config_file=config)


def test_plain_file_is_not_opened(tmp_path: Path) -> None:
    source = _sample(tmp_path)
    with pytest.raises(rc.RecordingCryptoError):
        rc.open_file(source, config_file=tmp_path / "recorder.json")


def test_unseal_file_roundtrip_in_place(tmp_path: Path) -> None:
    config = tmp_path / "recorder.json"
    source = _sample(tmp_path)
    original = source.read_bytes()
    rc.seal_file(source, config_file=config)
    assert rc.is_sealed(source)
    assert rc.unseal_file(source, config_file=config) is True
    assert not rc.is_sealed(source)
    assert source.read_bytes() == original
    # Ein zweiter Aufruf hat nichts mehr zu tun.
    assert rc.unseal_file(source, config_file=config) is False


def test_recording_files_lists_wav_and_pcm(tmp_path: Path) -> None:
    (tmp_path / "unterordner").mkdir()
    a = _sample(tmp_path, "a.wav")
    b = _sample(tmp_path / "unterordner", "b.pcm")
    _sample(tmp_path, "notiz.txt")
    found = rc.recording_files(tmp_path)
    assert set(found) == {a, b}
    assert rc.recording_files(tmp_path / "fehlt") == []
