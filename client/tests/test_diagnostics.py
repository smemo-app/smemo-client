"""Tests für die Diagnose (Protokoll, Fehlermeldungen beim Start)."""

from __future__ import annotations

import sys
import threading
from pathlib import Path

import pytest

CLIENT_ROOT = Path(__file__).resolve().parents[1]
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

from smemo_client import diagnostics  # noqa: E402


@pytest.fixture(autouse=True)
def log_in_tmp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Protokoll in ein temporäres Profil schreiben (nicht ins echte %APPDATA%."""
    target = tmp_path / "profil" / "client.log"
    monkeypatch.setenv("SMEMO_RECORDER_CONFIG", str(target.parent / "recorder.json"))
    return target


def test_log_writes_timestamped_lines(log_in_tmp: Path) -> None:
    diagnostics.log("erste Zeile")
    diagnostics.log("zweite Zeile")
    text = log_in_tmp.read_text(encoding="utf-8")
    assert "erste Zeile" in text and "zweite Zeile" in text
    assert text.startswith("[")


def test_log_survives_unwritable_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    blocker = tmp_path / "datei"
    blocker.write_text("x", encoding="utf-8")
    monkeypatch.setenv("SMEMO_RECORDER_CONFIG", str(blocker / "unterordner" / "recorder.json"))
    diagnostics.log("darf nicht scheitern")  # kein OSError nach außen


def test_log_is_trimmed_when_large(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = tmp_path / "client.log"
    monkeypatch.setenv("SMEMO_RECORDER_CONFIG", str(tmp_path / "recorder.json"))
    target.write_text("x" * (diagnostics.MAX_LOG_BYTES + 1000), encoding="utf-8")
    diagnostics.log("neu")
    assert target.stat().st_size < diagnostics.MAX_LOG_BYTES


def test_log_exception_returns_traceback(log_in_tmp: Path) -> None:
    try:
        raise ValueError("kaputt")
    except ValueError as exc:
        text = diagnostics.log_exception("Startfehler", exc)
    assert "ValueError: kaputt" in text
    assert "Startfehler" in log_in_tmp.read_text(encoding="utf-8")


def test_stderr_write_without_stderr(monkeypatch: pytest.MonkeyPatch) -> None:
    """Unter ``pythonw`` ist ``sys.stderr`` ``None`` – Schreiben darf nicht knallen."""
    monkeypatch.setattr(sys, "stderr", None)
    diagnostics.stderr_write("kein Kanal vorhanden")


def test_excepthooks_are_installed(log_in_tmp: Path) -> None:
    original_sys, original_thread = sys.excepthook, threading.excepthook
    try:
        diagnostics.install_excepthooks()
        sys.excepthook(ValueError, ValueError("unbehandelt"), None)
        threading.excepthook(
            threading.ExceptHookArgs(
                (
                    ValueError,
                    ValueError("im Thread"),
                    None,
                    threading.current_thread(),
                )
            )
        )
    finally:
        sys.excepthook, threading.excepthook = original_sys, original_thread
    text = log_in_tmp.read_text(encoding="utf-8")
    assert "unbehandelt" in text and "im Thread" in text


def test_stream_redirect_when_streams_missing(log_in_tmp: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Unter ``pythonw`` sind stdout/stderr ``None`` – Ausgaben gehören ins Protokoll."""
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    diagnostics.install_stream_redirect()
    assert sys.stderr is not None and sys.stdout is not None
    sys.stderr.write("Bibliothek meldet ein Problem\n")
    assert "Bibliothek meldet ein Problem" in log_in_tmp.read_text(encoding="utf-8")


def test_stream_redirect_keeps_real_streams(monkeypatch: pytest.MonkeyPatch) -> None:
    before = sys.stdout
    diagnostics.install_stream_redirect()
    assert sys.stdout is before


def test_stream_redirect_does_not_recurse(
    log_in_tmp: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``log`` schreibt auf ``stderr`` – ist das das Protokoll, darf nichts passieren."""
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    diagnostics.install_stream_redirect()
    diagnostics.log("nur einmal")
    text = log_in_tmp.read_text(encoding="utf-8")
    assert "nur einmal" in text
    assert len(text) < 2000  # keine Endlosrekursion


def test_report_error_mentions_log_path(log_in_tmp: Path) -> None:
    message = diagnostics.report_error("Titel", "Es ging schief")
    assert "Es ging schief" in message
    assert str(log_in_tmp) in message
    assert "FEHLERMELDUNG" in log_in_tmp.read_text(encoding="utf-8")
