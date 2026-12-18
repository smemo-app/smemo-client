"""Chat-Client: API-Aufrufe und Dialog-Struktur (ohne Netz/Tk)."""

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


def test_chat_crud_payloads(monkeypatch: pytest.MonkeyPatch) -> None:
    api = SmemoApiClient("http://smemo.example.org", "gate")
    calls: list[tuple[str, str, dict[str, object]]] = []

    def request(method: str, path: str, **kwargs: object) -> FakeResponse:
        calls.append((method, path, kwargs))
        if method == "GET" and path == "/api/chats":
            return FakeResponse({"chats": [{"id": "c1", "title": "Test"}]})
        if method == "GET" and path == "/api/chat/models":
            return FakeResponse({"providers": []})
        if method == "GET" and path == "/api/chat/skills":
            return FakeResponse({"skills": [{"key": "concise"}]})
        if method == "POST" and path == "/api/chats":
            return FakeResponse({"chat": {"id": "c1"}})
        if method == "PATCH" and path == "/api/chats/c1":
            return FakeResponse({"chat": {"id": "c1"}})
        if method == "POST" and path == "/api/chats/c1/messages":
            return FakeResponse({"chat": {"id": "c1"}, "user_message": {}, "assistant_message": {}})
        return FakeResponse({"chat": {"id": "c1"}, "messages": []})

    monkeypatch.setattr(api, "_request", request)

    assert api.list_chats()[0]["id"] == "c1"
    assert api.chat_models() == {"providers": []}
    assert api.chat_skills()[0]["key"] == "concise"

    api.create_chat(provider="local", model="llama3.2:3b", skills=["concise"])
    api.update_chat("c1", title="Neu", skills=["review"])
    api.get_chat("c1")
    api.send_chat_message("c1", content="Hallo", attachments=["a1"])
    api.delete_chat("c1")

    assert calls[3] == (
        "POST",
        "/api/chats",
        {"json": {"title": "", "provider": "local", "model": "llama3.2:3b", "skills": ["concise"]}},
    )
    assert calls[4] == ("PATCH", "/api/chats/c1", {"json": {"title": "Neu", "skills": ["review"]}})
    assert calls[6] == (
        "POST",
        "/api/chats/c1/messages",
        {"json": {"content": "Hallo", "provider": "", "model": "", "attachments": ["a1"]}},
    )
    assert calls[7] == ("DELETE", "/api/chats/c1", {})


def test_chat_dialog_exposes_methods() -> None:
    pytest.importorskip("tkinter")
    from smemo_client.chat import ChatDialog

    for name in ("_load_catalog", "_load_chats", "_open_chat", "_send", "_attach", "_new_chat", "_delete_chat", "show"):
        assert hasattr(ChatDialog, name), name
