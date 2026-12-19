"""Tests für die App-Sperre (Einstellungen, PIN-Hash, Passwort-Bestätigung)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

CLIENT_ROOT = Path(__file__).resolve().parents[1]
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

from smemo_client import applock  # noqa: E402
from smemo_client.applock import (  # noqa: E402
    DEFAULT_IDLE_SECONDS,
    LockSettings,
    build_lock_settings,
    load_lock_settings,
    lock_settings_changed,
    save_lock_settings,
    validate_pin,
    verify_pin,
)


def test_default_is_enabled(tmp_path: Path) -> None:
    """Ohne Eintrag ist die Sperre aktiv – der sichere Zustand ist Standard."""
    settings = load_lock_settings(tmp_path / "recorder.json")
    assert settings.enabled is True
    assert settings.pin_set is False
    assert settings.idle_seconds == DEFAULT_IDLE_SECONDS


def test_save_and_load_roundtrip(tmp_path: Path) -> None:
    config = tmp_path / "recorder.json"
    stored = LockSettings(enabled=False, pin_hash=applock.hash_pin("123456"))
    save_lock_settings(stored, config)
    loaded = load_lock_settings(config)
    assert loaded.enabled is False
    assert loaded.pin_set is True
    assert loaded.pin_hash == stored.pin_hash


def test_lock_flag_is_not_in_plain_config(tmp_path: Path) -> None:
    """Die Sperre liegt in der geschützten Ablage – nicht in recorder.json."""
    config = tmp_path / "recorder.json"
    config.write_text('{"url": "http://server:8080"}\n', encoding="utf-8")
    save_lock_settings(LockSettings(enabled=False), config)
    assert "app_lock" not in config.read_text(encoding="utf-8")
    assert "enabled" not in config.read_text(encoding="utf-8")


def test_hash_and_verify_pin() -> None:
    stored = applock.hash_pin("654321")
    assert stored.startswith("pbkdf2_sha256$")
    assert "654321" not in stored
    assert verify_pin("654321", stored) is True
    assert verify_pin("654322", stored) is False
    assert verify_pin("", stored) is False


def test_verify_rejects_garbage() -> None:
    assert verify_pin("123456", "") is False
    assert verify_pin("123456", "nonsense") is False
    assert verify_pin("123456", "md5$1$aa$bb") is False


def test_validate_pin_rules() -> None:
    with pytest.raises(ValueError):
        validate_pin("")
    with pytest.raises(ValueError):
        validate_pin("12ab56")
    with pytest.raises(ValueError):
        validate_pin("12345")  # zu kurz
    assert validate_pin("123456") == "123456"
    assert validate_pin(" 987654 ") == "987654"


def test_build_keeps_existing_pin() -> None:
    current = LockSettings(enabled=True, pin_hash=applock.hash_pin("123456"))
    new = build_lock_settings(enabled=False, current=current)
    assert new.enabled is False
    assert new.pin_hash == current.pin_hash  # PIN bleibt, wenn keine neue eingegeben wird


def test_build_sets_new_pin() -> None:
    new = build_lock_settings(
        enabled=True, pin="654321", pin_confirm="654321", current=LockSettings()
    )
    assert new.pin_set is True
    assert verify_pin("654321", new.pin_hash) is True


def test_build_rejects_mismatch() -> None:
    with pytest.raises(ValueError):
        build_lock_settings(
            enabled=True, pin="123456", pin_confirm="123457", current=LockSettings()
        )


def test_build_clear_pin() -> None:
    current = LockSettings(enabled=True, pin_hash=applock.hash_pin("123456"))
    new = build_lock_settings(enabled=True, current=current, clear_pin=True)
    assert new.pin_set is False


def test_changed_detection() -> None:
    current = LockSettings(enabled=True, pin_hash=applock.hash_pin("123456"))
    assert lock_settings_changed(current, current) is False
    assert lock_settings_changed(current, LockSettings(enabled=False, pin_hash=current.pin_hash)) is True
    # Neue PIN ergibt einen neuen Hash -> gilt als Änderung (Passwort nötig).
    new_pin = build_lock_settings(
        enabled=True, pin="654321", pin_confirm="654321", current=current
    )
    assert lock_settings_changed(current, new_pin) is True
