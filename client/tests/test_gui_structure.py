"""Struktur-Guard: Methoden, die die Event-Schleife aufruft, müssen existieren."""

from __future__ import annotations

import sys
from pathlib import Path

CLIENT_ROOT = Path(__file__).resolve().parents[1]
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

from smemo_client.gui import SmemoGui  # noqa: E402

# Diese Namen werden aus `_poll`/`_handle_event`/Callbacks heraus aufgerufen.
# Fehlt einer, bricht die Event-Schleife ab und die Oberfläche friert ein –
# genau das soll dieser Test verhindern (ohne Tk-Fenster).
REQUIRED_METHODS = (
    "_poll",
    "_handle_event",
    "_client",
    "_open_settings",
    "_open_account_online",
    "_lock_now",
    "_check_idle_lock",
    "_note_activity",
    "_update_lock_button",
    "_update_timer",
    "_apply_easy_levels",
    "_apply_easy_defaults",
    "_refresh_easy_defaults",
    "_set_easy_defaults",
    "_update_mute_labels",
    "_easy_selection",
    "_preview_sources",
    "_apply_mode_layout",
    "_schedule_preview",
    "_restart_preview",
    "_start_recording",
    "_finish_recording",
    "_fail_recording",
    "_report_callback_error",
)


def test_event_loop_methods_exist() -> None:
    missing = [name for name in REQUIRED_METHODS if not hasattr(SmemoGui, name)]
    assert not missing, f"Fehlende Methoden in SmemoGui: {missing}"


def test_preview_and_levels_are_separate_concerns() -> None:
    """Pegel-Anzeige darf nicht von der Aufnahme-Auswahl abhängen."""
    source = (CLIENT_ROOT / "smemo_client" / "gui.py").read_text(encoding="utf-8")
    assert "def _apply_easy_levels" in source
    assert "_apply_easy_levels(levels)" in source


def test_workers_never_touch_tk_variables() -> None:
    """Tk-Variablen im Hintergrund-Thread → ``main thread is not in main loop``."""
    source = (CLIENT_ROOT / "smemo_client" / "gui.py").read_text(encoding="utf-8")
    for name in ("_connect_worker", "_devices_worker", "_apps_worker", "_record_worker"):
        start = source.index(f"def {name}(")
        end = source.find("\n    def ", start + 1)
        block = source[start : end if end != -1 else len(source)]
        assert "_var.get()" not in block, f"{name}: Tk-Variable im Worker gelesen"


def test_source_entry_roundtrip_marks_apps_unavailable() -> None:
    """Programme werden über den Namen gemerkt – die PID wird neu gesucht."""
    from smemo_client.gui import SourceEntry

    entry = SourceEntry(
        kind="app",
        device_id="1234",
        name="Teams (Teams.exe)",
        app_name="Teams.exe",
    )
    raw = entry.as_dict()
    assert raw["app_name"] == "Teams.exe"
    assert raw["device_id"] == "1234"
    restored = SourceEntry.from_dict(raw)
    assert restored is not None
    assert restored.kind == "app"
    assert restored.device_id is None
    assert restored.available is False
    assert restored.app_name == "Teams.exe"


def test_source_entry_identity_is_stable_across_pids() -> None:
    from smemo_client.gui import SourceEntry

    first = SourceEntry(kind="app", device_id="1", name="X", app_name="x.exe")
    second = SourceEntry(kind="app", device_id="2", name="X", app_name="x.exe")
    assert first.key == second.key
    assert first.meter_key == "app:1"
    assert second.meter_key == "app:2"


def test_source_entry_rejects_bad_input() -> None:
    from smemo_client.gui import SourceEntry

    assert SourceEntry.from_dict({"kind": "unbekannt", "name": "x"}) is None
    assert SourceEntry.from_dict({"kind": "mic", "name": ""}) is None
    assert SourceEntry.from_dict("kein dict") is None
