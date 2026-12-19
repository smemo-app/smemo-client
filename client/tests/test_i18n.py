"""Tests für die Oberflächen-Übersetzung (Deutsch/Englisch)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

CLIENT_ROOT = Path(__file__).resolve().parents[1]
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

from smemo_client import i18n  # noqa: E402


@pytest.fixture(autouse=True)
def _reset_language():
    i18n.set_language("de")
    yield
    i18n.set_language("de")


def test_default_is_german() -> None:
    assert i18n.get_language() == "de"
    assert i18n.tr("Einstellungen") == "Einstellungen"


def test_english_translation() -> None:
    i18n.set_language("en")
    assert i18n.get_language() == "en"
    assert i18n.tr("Einstellungen") == "Settings"
    assert i18n.tr("Ergebnisse") == "Results"


def test_unknown_text_falls_back_to_german() -> None:
    i18n.set_language("en")
    assert i18n.tr("Ein völlig neuer Satz") == "Ein völlig neuer Satz"


def test_normalize_language() -> None:
    assert i18n.normalize_language("EN") == "en"
    assert i18n.normalize_language("englisch") == "de"
    assert i18n.normalize_language(None) == "de"


def test_language_lookup_tables_are_consistent() -> None:
    assert i18n.LANGUAGE_CODES["Deutsch"] == "de"
    assert i18n.LANGUAGE_NAMES["en"] == "English"


def test_catalog_has_no_empty_translations() -> None:
    assert i18n._EN
    assert all(value for value in i18n._EN.values())
    assert "Einstellungen" in i18n._EN
