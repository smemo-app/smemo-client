"""Client: Tags & Favoriten (Aufnahmen-Fenster, Plan 25)."""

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
    api = SmemoApiClient("http://smemo.example.org", "gate")
    calls: list[tuple[str, str, dict[str, object]]] = []

    def request(method: str, path: str, **kwargs: object) -> FakeResponse:
        calls.append((method, path, kwargs))
        if path == "/api/tags":
            return FakeResponse({"tags": [{"id": "t1", "label": "Wichtig", "color": "#ff0000"}]})
        if path == "/api/sessions/s1/tags":
            return FakeResponse({"tags": [{"id": "t1", "label": "Wichtig", "color": "#ff0000"}]})
        if path == "/api/sessions/s1":
            return FakeResponse({"session": {"id": "s1"}})
        return FakeResponse({})

    monkeypatch.setattr(api, "_request", request)

    assert api.list_tags()[0]["id"] == "t1"
    assert api.set_session_tags("s1", [{"label": "Wichtig", "color": "#ff0000"}])[0]["id"] == "t1"
    api.set_session_favorite("s1", True)
    api.delete_session("s1")

    assert calls[0] == ("GET", "/api/tags", {})
    assert calls[1] == (
        "PUT",
        "/api/sessions/s1/tags",
        {"json": {"tags": [{"label": "Wichtig", "color": "#ff0000"}]}},
    )
    assert calls[2] == ("PATCH", "/api/sessions/s1", {"json": {"favorite": True}})
    assert calls[3] == ("DELETE", "/api/sessions/s1", {})


def test_recordings_dialog_exposes_methods() -> None:
    pytest.importorskip("tkinter")
    from smemo_client.recordings import RecordingsDialog

    for name in ("_reload", "_render", "_edit_tags", "_save_tags", "_toggle_fav", "show"):
        assert hasattr(RecordingsDialog, name), name
