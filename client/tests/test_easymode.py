"""Tests für den Einfach-Modus (Standardgeräte, stumm-Schalter, Einstellungen)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

CLIENT_ROOT = Path(__file__).resolve().parents[1]
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

from smemo_client import easymode  # noqa: E402
from smemo_client.easymode import (  # noqa: E402
    EasyDefaults,
    build_selection,
    easy_mode_enabled,
    load_preferences,
    resolve_defaults,
    save_preferences,
)


@pytest.fixture()
def defaults(monkeypatch: pytest.MonkeyPatch):
    """Standardgeräte ohne Hardware."""
    monkeypatch.setattr(
        easymode,
        "_soundcard_defaults",
        lambda: ("Mikrofon (USB)", "Lautsprecher (Realtek)"),
    )
    return easymode


def test_easy_mode_is_default_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(easymode.EASY_MODE_ENV, raising=False)
    assert easy_mode_enabled({}) is True
    assert easy_mode_enabled({"easy_mode": False}) is False
    monkeypatch.setenv(easymode.EASY_MODE_ENV, "0")
    assert easy_mode_enabled({"easy_mode": True}) is False
    monkeypatch.setenv(easymode.EASY_MODE_ENV, "1")
    assert easy_mode_enabled({"easy_mode": False}) is True


def test_default_sources_are_automatic(defaults) -> None:
    resolved = defaults.resolve_defaults()
    assert resolved.mic_label == "Mikrofon (USB)"
    assert resolved.system_label == "Lautsprecher (Realtek)"
    # Genau eine Ausgangsquelle, und die bleibt "Systemvorgabe" (None):
    # beim Öffnen wird sie neu aufgelöst -> folgt geänderten Windows-Vorgaben.
    assert len(resolved.outputs) == 1
    assert resolved.system is not None and resolved.system.id is None
    assert resolved.microphone is not None and resolved.microphone.id is None


def test_changed_system_default_is_picked_up(defaults, monkeypatch) -> None:
    first = defaults.resolve_defaults()
    assert first.system_label == "Lautsprecher (Realtek)"

    monkeypatch.setattr(
        easymode,
        "_soundcard_defaults",
        lambda: ("Mikrofon (USB)", "Kopfhörer (USB)"),
    )
    second = defaults.resolve_defaults()
    assert second.system_label == "Kopfhörer (USB)"
    assert second.system.id is None


def test_missing_devices_are_reported(defaults, monkeypatch) -> None:
    monkeypatch.setattr(easymode, "_soundcard_defaults", lambda: (None, None))
    resolved = defaults.resolve_defaults()
    assert resolved.system_label == easymode.DEFAULT_SYSTEM_LABEL
    assert resolved.mic_label == easymode.DEFAULT_MIC_LABEL
    assert len(resolved.notes) == 2


def test_build_selection_mute_options(defaults) -> None:
    resolved = defaults.resolve_defaults()

    both = build_selection(resolved)
    assert both.source == "split"
    assert both.mic_devices == (None,)
    assert both.system_devices == (None,)

    only_system = build_selection(resolved, mic_muted=True)
    assert only_system.source == "system"
    assert only_system.mic_devices == ()

    only_mic = build_selection(resolved, system_muted=True)
    assert only_mic.source == "mic"
    assert only_mic.system_devices == ()

    nothing = build_selection(resolved, mic_muted=True, system_muted=True)
    assert nothing.source == ""
    assert nothing.empty is True


def test_device_choice_defaults_are_open_ended(defaults) -> None:
    resolved = defaults.resolve_defaults()
    assert resolved.microphone.is_default is True
    assert resolved.system.is_default is True
    assert resolved.microphone.label == "Mikrofon (USB)"


def test_preferences_roundtrip(tmp_path: Path) -> None:
    path = tmp_path / "gui-preferences.json"
    assert load_preferences(path) == {}
    save_preferences(path, {"easy_mode": False, "mic_muted": True, "system_muted": False})
    assert load_preferences(path) == {
        "easy_mode": False,
        "mic_muted": True,
        "system_muted": False,
    }
    path.write_text("{kaputt", encoding="utf-8")
    assert load_preferences(path) == {}


def test_empty_defaults_produce_empty_selection() -> None:
    empty = EasyDefaults()
    assert empty.mic_label == easymode.DEFAULT_MIC_LABEL
    assert empty.system_label == easymode.DEFAULT_SYSTEM_LABEL
    assert build_selection(empty).empty is True
