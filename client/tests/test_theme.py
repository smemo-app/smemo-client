"""Tests für die Design-Einstellung (System/hell/dunkel)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

CLIENT_ROOT = Path(__file__).resolve().parents[1]
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

from smemo_client import theme  # noqa: E402


def test_normalize_theme() -> None:
    assert theme.normalize_theme("dark") == "dark"
    assert theme.normalize_theme("light") == "light"
    assert theme.normalize_theme("system") == "system"
    assert theme.normalize_theme("HELL") == "system"
    assert theme.normalize_theme(None) == "system"


def test_env_overrides_preference(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(theme.ENV_THEME, "dark")
    assert theme.resolve_theme("light") == "dark"
    monkeypatch.setenv(theme.ENV_THEME, "light")
    assert theme.resolve_theme("dark") == "light"


def test_preference_used_without_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(theme.ENV_THEME, raising=False)
    assert theme.resolve_theme("dark") == "dark"
    assert theme.resolve_theme("light") == "light"


def test_system_preference_uses_detected_theme(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(theme.ENV_THEME, raising=False)
    monkeypatch.setattr(theme, "system_theme", lambda: "dark")
    assert theme.resolve_theme("system") == "dark"
    monkeypatch.setattr(theme, "system_theme", lambda: "light")
    assert theme.resolve_theme("system") == "light"


def test_theme_labels_are_translated() -> None:
    from smemo_client import i18n

    i18n.set_language("de")
    assert theme.theme_labels() == ("System", "Hell", "Dunkel")
    i18n.set_language("en")
    assert theme.theme_labels() == ("System", "Light", "Dark")
    i18n.set_language("de")
