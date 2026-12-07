"""Diagnose für den eigenständigen Aufnahme-Client.

Ein ``gui-script`` (``smemo-recorder.exe``) läuft unter ``pythonw`` – dort gibt es
**keine Konsole und kein ``sys.stderr``**. Ein Fehler beim Start wäre damit
unsichtbar („es passiert nichts"). Dieses Modul schreibt deshalb alles in eine
Protokolldatei und zeigt bei einem Startfehler eine Meldung an.
"""

from __future__ import annotations

import sys
import threading
import time
import traceback
from pathlib import Path

from .settings import default_config_dir

LOG_NAME = "client.log"
MAX_LOG_BYTES = 512 * 1024


def log_path() -> Path:
    """Pfad der Protokolldatei (im Benutzerprofil)."""
    return default_config_dir() / LOG_NAME


def log(message: str) -> None:
    """Zeile protokollieren – darf niemals einen Fehler auslösen."""
    line = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {message}\n"
    target = log_path()
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.is_file() and target.stat().st_size > MAX_LOG_BYTES:
            # Nur die letzte Hälfte behalten: Protokoll bleibt lesbar, wächst nicht.
            content = target.read_text(encoding="utf-8", errors="replace")
            target.write_text(content[-MAX_LOG_BYTES // 2 :], encoding="utf-8")
        with target.open("a", encoding="utf-8") as handle:
            handle.write(line)
    except OSError:
        pass
    stderr_write(line.rstrip("\n"))


def stderr_write(text: str) -> None:
    """Nach ``stderr`` schreiben, auch wenn es unter ``pythonw`` ``None`` ist.

    Ist ``stderr`` bereits auf das Protokoll umgeleitet (``_LogStream``), wird
    nichts ausgegeben – sonst schreibt ``log`` sich selbst endlos.
    """
    stream = sys.stderr
    if stream is None or isinstance(stream, _LogStream):
        return
    try:
        print(text, file=stream)
    except Exception:  # noqa: BLE001 - Ausgabe darf nie scheitern
        pass


def log_exception(context: str, exc: BaseException) -> str:
    """Traceback protokollieren und zurückgeben (für die Fehlermeldung)."""
    text = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    log(f"{context}: {type(exc).__name__}: {exc}")
    for line in text.strip().splitlines():
        log("    " + line)
    return text


def install_excepthooks() -> None:
    """Unerwartete Fehler (Hauptthread und Worker) ins Protokoll schreiben."""

    def handle(exc_type, exc_value, exc_tb) -> None:
        if exc_value is None:
            return
        log("Unbehandelter Fehler: " + "".join(
            traceback.format_exception(exc_type, exc_value, exc_tb)
        ).strip())

    def handle_thread(args) -> None:
        if args.exc_value is None:
            return
        log("Unbehandelter Fehler (Thread): " + "".join(
            traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback)
        ).strip())

    sys.excepthook = handle
    threading.excepthook = handle_thread


def install_stream_redirect() -> None:
    """Unter ``pythonw`` fehlen ``sys.stdout``/``sys.stderr`` – ins Protokoll umleiten.

    Ohne das verschwinden Tracebacks von Bibliotheken und von Python selbst
    spurlos („es passiert nichts").
    """
    for name in ("stdout", "stderr"):
        if getattr(sys, name) is not None:
            continue
        stream = _LogStream(name.upper())
        setattr(sys, name, stream)


class _LogStream:
    """Minimaler Datei-Ersatz, der alles ins Protokoll schreibt."""

    def __init__(self, name: str = "LOG") -> None:
        self.name = name

    def write(self, text: str) -> int:
        text = str(text)
        for line in text.splitlines():
            if line.strip():
                log(f"{self.name}: {line}")
        return len(text)

    def flush(self) -> None:
        return

    def isatty(self) -> bool:
        return False


def report_error(title: str, text: str) -> str:
    """Fehler protokollieren und den Meldungstext bauen (ohne Fenster)."""
    log(f"FEHLERMELDUNG: {title} – {text}")
    return f"{text}\n\nProtokoll: {log_path()}"


def show_error(title: str, text: str) -> None:
    """Modale Fehlermeldung – ohne Tk (z. B. Server) nur ins Protokoll.

    Ein **zweiter** Tk-Interpreter neben einem laufenden Fenster führt zu
    ``RuntimeError: main thread is not in main loop``. Deshalb wird ein bereits
    vorhandenes Hauptfenster mitbenutzt.
    """
    message = report_error(title, text)
    try:
        import tkinter as tk
        from tkinter import messagebox

        root = getattr(tk, "_default_root", None)
        own_root = root is None
        if own_root:
            root = tk.Tk()
        try:
            root.withdraw()
            messagebox.showerror(title, message)
        finally:
            if own_root:
                root.destroy()
    except Exception:  # noqa: BLE001 - ohne Fenster bleibt das Protokoll
        pass


__all__ = [
    "LOG_NAME",
    "install_excepthooks",
    "log",
    "log_exception",
    "log_path",
    "report_error",
    "show_error",
    "stderr_write",
]
