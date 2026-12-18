"""Client: Tags (ohne Farbe), Favoriten, Ordner (Aufnahmen-Fenster)."""

from __future__ import annotations

import sys
from pathlib import Path

CLIENT_ROOT = Path(__file__).resolve().parents[1]
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

import pytest  # noqa: E402

from smemo_client.api import SmemoApiClient  # noqa: E402


class FakeResponse:
    def __init__(self, payload: object) -> None:
        self.payload = payload

    def json(self) -> object:
        return self.payload


def test_tags_and_favorite_payloads(monkeypatch: pytest.MonkeyPatch) -> None:
    api = SmemoApiClient("http://smemo.example.org")
    calls: list[tuple[str, str, dict[str, object]]] = []

    def request(method: str, path: str, **kwargs: object) -> FakeResponse:
        calls.append((method, path, kwargs))
        if path == "/api/tags":
            return FakeResponse({"tags": [{"id": "t1", "label": "Wichtig"}]})
        if path == "/api/sessions/s1/tags":
            return FakeResponse({"tags": [{"id": "t1", "label": "Wichtig"}]})
        if path == "/api/sessions/s1":
            return FakeResponse({"session": {"id": "s1"}})
        return FakeResponse({})

    monkeypatch.setattr(api, "_request", request)

    assert api.list_tags()[0]["id"] == "t1"
    # Nur das Label wird gesendet – eine (alte) Farbe wird verworfen.
    assert api.set_session_tags("s1", [{"label": "Wichtig", "color": "#ff0000"}])[0]["id"] == "t1"
    api.set_session_favorite("s1", True)
    api.delete_session("s1")

    assert calls[0] == ("GET", "/api/tags", {})
    assert calls[1] == (
        "PUT",
        "/api/sessions/s1/tags",
        {"json": {"tags": [{"label": "Wichtig"}]}},
    )
    assert calls[2] == ("PATCH", "/api/sessions/s1", {"json": {"favorite": True}})
    assert calls[3] == ("DELETE", "/api/sessions/s1", {})


def test_update_session_renames(monkeypatch: pytest.MonkeyPatch) -> None:
    api = SmemoApiClient("http://smemo.example.org")
    calls: list[tuple[str, str, dict[str, object]]] = []

    def request(method: str, path: str, **kwargs: object) -> FakeResponse:
        calls.append((method, path, kwargs))
        return FakeResponse({"session": {"id": "s1"}})

    monkeypatch.setattr(api, "_request", request)
    api.update_session("s1", title="Neuer Titel")
    assert calls[0] == ("PATCH", "/api/sessions/s1", {"json": {"title": "Neuer Titel"}})


def test_list_sessions_is_folder_aware(monkeypatch: pytest.MonkeyPatch) -> None:
    api = SmemoApiClient("http://smemo.example.org")
    calls: list[tuple[str, str, dict[str, object]]] = []

    def request(method: str, path: str, **kwargs: object) -> FakeResponse:
        calls.append((method, path, kwargs))
        return FakeResponse({"sessions": [{"id": "s1"}]})

    monkeypatch.setattr(api, "_request", request)

    assert api.list_sessions()[0]["id"] == "s1"
    assert calls[0] == ("GET", "/api/sessions", {})
    api.list_sessions(folder="root")
    assert calls[1] == ("GET", "/api/sessions", {"params": {"folder": "root"}})
    api.list_sessions(folder="f1")
    assert calls[2] == ("GET", "/api/sessions", {"params": {"folder": "f1"}})


def test_folder_endpoints(monkeypatch: pytest.MonkeyPatch) -> None:
    api = SmemoApiClient("http://smemo.example.org")
    calls: list[tuple[str, str, dict[str, object]]] = []

    def request(method: str, path: str, **kwargs: object) -> FakeResponse:
        calls.append((method, path, kwargs))
        if path == "/api/folders" and method == "GET":
            return FakeResponse({"folders": [{"id": "f1", "name": "2026", "parent_id": None}]})
        if path == "/api/folders" and method == "POST":
            return FakeResponse({"folder": {"id": "f2", "name": "Januar", "parent_id": "f1"}})
        if path == "/api/folders/f1":
            return FakeResponse({"folder": {"id": "f1", "name": "2027", "parent_id": None}})
        if path == "/api/sessions/move":
            return FakeResponse({"moved": 2, "folder_id": "f1"})
        return FakeResponse({})

    monkeypatch.setattr(api, "_request", request)

    assert api.list_folders()[0]["id"] == "f1"
    created = api.create_folder("Januar", parent_id="f1")
    assert created["id"] == "f2"
    assert api.update_folder("f1", name="2027")["name"] == "2027"
    api.update_folder("f1", parent_id=None, move=True)
    assert api.move_sessions(["s1", "s2"], "f1") == {"moved": 2, "folder_id": "f1"}
    api.delete_folder("f1")

    assert calls[0] == ("GET", "/api/folders", {})
    assert calls[1] == (
        "POST",
        "/api/folders",
        {"json": {"name": "Januar", "parent_id": "f1"}},
    )
    assert calls[2] == ("PATCH", "/api/folders/f1", {"json": {"name": "2027"}})
    assert calls[3] == (
        "PATCH",
        "/api/folders/f1",
        {"json": {"move": True, "parent_id": None}},
    )
    assert calls[4] == (
        "POST",
        "/api/sessions/move",
        {"json": {"ids": ["s1", "s2"], "folder_id": "f1"}},
    )
    assert calls[5] == ("DELETE", "/api/folders/f1", {})


def test_update_preferences_payload(monkeypatch: pytest.MonkeyPatch) -> None:
    api = SmemoApiClient("http://smemo.example.org")
    calls: list[tuple[str, str, dict[str, object]]] = []

    def request(method: str, path: str, **kwargs: object) -> FakeResponse:
        calls.append((method, path, kwargs))
        return FakeResponse({"preferences": {"context_latest_limit": 8}})

    monkeypatch.setattr(api, "_request", request)
    assert api.update_preferences(context_latest_limit=8) == {"context_latest_limit": 8}
    assert calls[0] == (
        "PATCH",
        "/api/auth/preferences",
        {"json": {"context_latest_limit": 8}},
    )


def test_recordings_dialog_exposes_methods() -> None:
    pytest.importorskip("tkinter")
    from smemo_client.recordings import RecordingsDialog

    for name in (
        "_reload",
        "_render",
        "_edit_tags",
        "_save_tags",
        "_toggle_fav",
        "_render_folders",
        "_new_folder",
        "_new_subfolder",
        "_rename_folder",
        "_delete_folder",
        "_move_checked",
        "show",
    ):
        assert hasattr(RecordingsDialog, name), name
