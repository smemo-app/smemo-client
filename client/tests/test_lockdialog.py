"""Struktur-Guards für den Sperr-Bildschirm (getrennte PIN-/Passwort-Eingabe).

Ohne Tk-Fenster: geprüft werden der Quelltext (Seitenaufteilung, Blur-Einbindung)
und die Übersetzungskatalog-Einträge.
"""

from __future__ import annotations

import sys
from pathlib import Path

CLIENT_ROOT = Path(__file__).resolve().parents[1]
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

from smemo_client import i18n  # noqa: E402

SOURCE = (CLIENT_ROOT / "smemo_client" / "lockdialog.py").read_text(encoding="utf-8")


def test_pin_and_password_are_separate_pages() -> None:
    """PIN und Passwort liegen auf getrennten Seiten – nie gleichzeitig sichtbar."""
    assert "def _build_choice_page" in SOURCE
    assert "def _build_pin_page" in SOURCE
    assert "def _build_password_page" in SOURCE
    assert "def _show_page" in SOURCE
    # Das PIN-Feld wird nur auf der PIN-Seite gebaut – nicht dort, wo das
    # Passwortfeld entsteht (und umgekehrt).
    pin_start = SOURCE.index("def _build_pin_page")
    password_start = SOURCE.index("def _build_password_page")
    pin_block = SOURCE[pin_start:password_start]
    assert "self.pin_entry" in pin_block
    assert "self.password_entry" not in pin_block


def test_dialog_starts_on_choice_when_pin_set() -> None:
    """Mit PIN beginnt es mit der Auswahl; ohne PIN direkt am Passwort."""
    assert (
        'self._initial_page = "choice" if lock.pin_set else "password"' in SOURCE
    )


def test_dialog_covers_window_with_blur() -> None:
    """Beim Sperren wird das Aufnahmefenster unscharf abgedeckt."""
    assert "from .lockview import BlurOverlay" in SOURCE
    assert "def _start_overlay" in SOURCE
    assert "def _close_overlay" in SOURCE
    assert "self._overlay = self._start_overlay()" in SOURCE
    assert "self._close_overlay()" in SOURCE


def test_unlock_keys_are_translated() -> None:
    for key in (
        "Wie möchtest du entsperren?",
        "Mit PIN entsperren",
        "Mit Passwort anmelden",
        "Entsperren",
        "Zurück",
    ):
        assert key in i18n._EN, f"Übersetzung fehlt: {key}"
