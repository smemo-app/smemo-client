"""Minimale WAV-/PCM-Helfer im Client (keine Backend-Abhängigkeit)."""

from __future__ import annotations

import wave
from pathlib import Path

import numpy as np

SAMPLE_RATE = 16_000


def pcm16_bytes(samples: np.ndarray) -> bytes:
    """float32 [-1, 1] -> int16 little-endian."""
    clipped = np.clip(np.asarray(samples, dtype=np.float32).ravel(), -1.0, 1.0)
    return (clipped * 32767.0).astype("<i2").tobytes()


def resample_linear(samples: np.ndarray, source_rate: int, target_rate: int) -> np.ndarray:
    audio = np.asarray(samples, dtype=np.float32).ravel()
    if source_rate == target_rate or audio.size == 0:
        return audio
    duration = audio.size / float(source_rate)
    target_length = max(1, int(round(duration * target_rate)))
    positions = np.linspace(0.0, audio.size - 1, num=target_length, dtype=np.float64)
    return np.interp(positions, np.arange(audio.size, dtype=np.float64), audio).astype(np.float32)


def write_wav(path: Path, samples: np.ndarray, sample_rate: int = SAMPLE_RATE) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(int(sample_rate))
        handle.writeframes(pcm16_bytes(samples))
    return path


def write_wav_from_pcm(pcm_path: Path, wav_path: Path, sample_rate: int = SAMPLE_RATE) -> Path | None:
    pcm_path = Path(pcm_path)
    if not pcm_path.is_file() or pcm_path.stat().st_size == 0:
        return None
    data = pcm_path.read_bytes()
    usable = len(data) - (len(data) % 2)
    samples = np.frombuffer(data[:usable], dtype="<i2").astype(np.float32) / 32768.0
    return write_wav(wav_path, samples, sample_rate)


def read_wav(path: Path) -> tuple[np.ndarray, int]:
    """Liest 8/16/24/32-bit PCM oder float32 WAV als mono float32."""
    path = Path(path)
    with wave.open(str(path), "rb") as handle:
        channels = handle.getnchannels()
        width = handle.getsampwidth()
        rate = handle.getframerate()
        frames = handle.readframes(handle.getnframes())

    if width == 1:
        data = (np.frombuffer(frames, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    elif width == 2:
        data = np.frombuffer(frames, dtype="<i2").astype(np.float32) / 32768.0
    elif width == 3:
        raw = np.frombuffer(frames, dtype=np.uint8).reshape(-1, 3).astype(np.int32)
        values = raw[:, 0] | (raw[:, 1] << 8) | (raw[:, 2] << 16)
        values = np.where(values >= 0x800000, values - 0x1000000, values)
        data = values.astype(np.float32) / 8388608.0
    elif width == 4:
        data = np.frombuffer(frames, dtype="<i4").astype(np.float32) / 2147483648.0
    else:
        raise ValueError(f"Nicht unterstützte Sample-Breite: {width} Byte")

    if channels > 1:
        data = data.reshape(-1, channels).mean(axis=1)
    return np.ascontiguousarray(data, dtype=np.float32), int(rate)


__all__ = [
    "SAMPLE_RATE",
    "pcm16_bytes",
    "read_wav",
    "resample_linear",
    "write_wav",
    "write_wav_from_pcm",
]
