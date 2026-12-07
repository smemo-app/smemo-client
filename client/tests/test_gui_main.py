"""Tests für den Programmstart: Einrichtung beim ersten Start (ohne Tk-Fenster)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

CLIENT_ROOT = Path(__file__).resolve().parents[1]
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

from smemo_client import gui  # noqa: E402
from smemo_client.settings import RecorderConfig  # noqa: E402


class FakeRoot:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def withdraw(self) -> None:
        self.calls.append("withdraw")

    def deiconify(self) -> None:
        self.calls.append("deiconify")

    def destroy(self) -> None:
        self.calls.append("destroy")

    def mainloop(self) -> None:
        self.calls.append("mainloop")


@pytest.fixture()
def environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    """Startumgebung ohne Hardware, ohne Fenster, ohne Projektordner."""
    state: dict[str, object] = {"root": FakeRoot(), "gui": None, "dialogs": [], "errors": []}
    # Protokoll und Konfiguration ins temporäre Profil (nicht ins echte %APPDATA%).
    monkeypatch.setenv("SMEMO_RECORDER_CONFIG", str(tmp_path / "recorder.json"))

    class FakeDialog:
        def __init__(self, root, *, config, config_file, first_run=False) -> None:
            self.config = config
            self.config_file = config_file
            self.first_run = first_run
            state["dialogs"].append(self)  # type: ignore[union-attr]

        def show(self):
            return state.get("saved")

    def fake_gui(root, *, preview=True, config=None, config_file=None):
        if state.get("raise_in_gui"):
            raise RuntimeError("Fenster konnte nicht aufgebaut werden")
        state["gui"] = {"root": root, "preview": preview, "config": config}
        return state["gui"]

    monkeypatch.setattr(gui, "tk", type("Tk", (), {"Tk": lambda: state["root"]}))
    monkeypatch.setattr(gui, "SmemoGui", fake_gui)
    monkeypatch.setattr(gui, "RecorderSetupDialog", FakeDialog)
    monkeypatch.setattr(gui, "config_path", lambda: tmp_path / "recorder.json")
    monkeypatch.setattr(gui, "find_project_root", lambda: None)
    monkeypatch.setattr(gui, "resolve_config", lambda path=None: state["config"])
    monkeypatch.setattr(
        gui.diagnostics,
        "show_error",
        lambda title, text: state["errors"].append((title, text)),  # type: ignore[union-attr]
    )
    return state


def _set_config(state: dict, config: RecorderConfig) -> None:
    state["config"] = config


def test_first_run_opens_setup_and_cancel_stops(environment) -> None:
    _set_config(environment, RecorderConfig())
    environment["saved"] = None

    assert gui.main([]) == 1
    dialogs = environment["dialogs"]
    assert len(dialogs) == 1
    assert dialogs[0].first_run is True
    assert environment["gui"] is None
    assert environment["root"].calls == ["withdraw", "destroy"]


def test_first_run_with_saved_config_starts_gui(environment) -> None:
    _set_config(environment, RecorderConfig())
    saved = RecorderConfig(url="http://server:8080", token="t", source="file")
    environment["saved"] = saved

    assert gui.main([]) == 0
    assert environment["gui"]["config"] is saved
    assert environment["root"].calls == ["withdraw", "deiconify", "mainloop"]


def test_configured_start_skips_setup(environment) -> None:
    _set_config(environment, RecorderConfig(url="http://server:8080", token="t"))

    assert gui.main(["--no-preview"]) == 0
    assert environment["dialogs"] == []
    assert environment["gui"]["preview"] is False
    assert environment["root"].calls == ["mainloop"]


def test_settings_flag_reopens_setup(environment) -> None:
    config = RecorderConfig(url="http://server:8080", token="t")
    _set_config(environment, config)
    environment["saved"] = None  # abbrechen: Fenster startet trotzdem

    assert gui.main(["--settings"]) == 0
    assert environment["dialogs"][0].first_run is False
    assert environment["gui"]["config"] is config


def test_config_option_is_used(environment, tmp_path: Path) -> None:
    _set_config(environment, RecorderConfig())
    environment["saved"] = RecorderConfig(url="http://server:8080", token="t")

    other = tmp_path / "andere.json"
    assert gui.main(["--config", str(other)]) == 0
    assert environment["dialogs"][0].config_file == other


def test_start_failure_is_logged_and_reported(environment, tmp_path: Path) -> None:
    """Unter pythonw gibt es keine Konsole: Fehler müssen im Protokoll landen."""
    _set_config(environment, RecorderConfig(url="http://server:8080", token="t"))
    environment["raise_in_gui"] = True

    assert gui.main([]) == 1
    errors = environment["errors"]
    assert errors and "Fenster konnte nicht aufgebaut werden" in errors[0][1]

    log = (tmp_path / "client.log").read_text(encoding="utf-8")
    assert "Startfehler" in log
    assert "RuntimeError" in log
    assert "Konfiguration:" in log  # Startprotokoll vorhanden


def test_startup_is_logged(environment, tmp_path: Path) -> None:
    _set_config(environment, RecorderConfig(url="http://server:8080", token="t"))
    assert gui.main([]) == 0
    log = (tmp_path / "client.log").read_text(encoding="utf-8")
    assert "Start: Python" in log
    assert "Tkinter gestartet" in log
    assert "Fenster aufgebaut" in log
