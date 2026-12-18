"""Chat-Client: API-Aufrufe und Dialog-Struktur (ohne Netz/Tk)."""

from __future__ import annotations

import sys
from pathlib import Path

CLIENT_ROOT = Path(__file__).resolve().parents[1]
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

import pytest  # noqa: E402

from smemo_client.api import SmemoApiClient, SmemoApiError  # noqa: E402


class FakeResponse:
    def __init__(self, payload: object) -> None:
        self.payload = payload

    def json(self) -> object:
        return self.payload


def test_chat_crud_payloads(monkeypatch: pytest.MonkeyPatch) -> None:
    api = SmemoApiClient("http://smemo.example.org")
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
        {
            "json": {
                "title": "",
                "provider": "local",
                "model": "llama3.2:3b",
                "skills": ["concise"],
                "context_session_ids": [],
            }
        },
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


class _FakeStreamResponse:
    def __init__(self, lines: list[str], status_code: int = 200) -> None:
        self.status_code = status_code
        self._lines = lines
        self.headers: dict[str, str] = {}

    def iter_lines(self) -> object:
        return iter(self._lines)

    def read(self) -> bytes:
        return b"kaputt"


class _FakeStreamContext:
    def __init__(self, response: _FakeStreamResponse) -> None:
        self._response = response

    def __enter__(self) -> _FakeStreamResponse:
        return self._response

    def __exit__(self, *exc_info: object) -> bool:
        return False


class _FakeClient:
    def __init__(self, lines: list[str], status_code: int = 200) -> None:
        self._lines = lines
        self._status = status_code
        self.calls: list[tuple[str, str, dict[str, object]]] = []

    def stream(self, method: str, path: str, **kwargs: object) -> _FakeStreamContext:
        self.calls.append((method, path, kwargs))
        return _FakeStreamContext(_FakeStreamResponse(self._lines, self._status))

    def close(self) -> None:
        pass


def test_stream_chat_message_parses_sse_events() -> None:
    lines = [
        'data: {"type": "user", "message": {"id": "m1", "role": "user", "content": "Hi"}}',
        'data: {"type": "thinking", "delta": "hm"}',
        'data: {"type": "content", "delta": "Hallo"}',
        'data: {"type": "done", "chat": {"id": "c1"}, "message": {"id": "m2"}}',
        "",
    ]
    fake = _FakeClient(lines)
    api = SmemoApiClient("http://smemo.example.org", session=fake)  # type: ignore[arg-type]

    events = list(api.stream_chat_message("c1", content="Hi", attachments=["a1"]))

    assert [event["type"] for event in events] == ["user", "thinking", "content", "done"]
    method, path, kwargs = fake.calls[0]
    assert (method, path) == ("POST", "/api/chats/c1/messages/stream")
    assert kwargs["json"] == {
        "content": "Hi",
        "provider": "",
        "model": "",
        "attachments": ["a1"],
    }


def test_stream_chat_message_reports_http_error() -> None:
    fake = _FakeClient([], status_code=500)
    api = SmemoApiClient("http://smemo.example.org", session=fake)  # type: ignore[arg-type]
    with pytest.raises(SmemoApiError):
        list(api.stream_chat_message("c1", content="Hi"))


def test_stream_chat_message_reports_expired_session() -> None:
    fake = _FakeClient([], status_code=401)
    api = SmemoApiClient("http://smemo.example.org", session=fake)  # type: ignore[arg-type]
    with pytest.raises(SmemoApiError) as excinfo:
        list(api.stream_chat_message("c1", content="Hi"))
    assert "Sitzung abgelaufen oder nicht angemeldet" in str(excinfo.value)


def test_chat_context_payloads(monkeypatch: pytest.MonkeyPatch) -> None:
    api = SmemoApiClient("http://smemo.example.org")
    calls: list[tuple[str, str, dict[str, object]]] = []

    def request(method: str, path: str, **kwargs: object) -> FakeResponse:
        calls.append((method, path, kwargs))
        if path == "/api/rag/sources":
            return FakeResponse({"retrieval": False, "mode": "auto", "sources": [{"id": "s1"}]})
        return FakeResponse({"chat": {"id": "c1"}})

    monkeypatch.setattr(api, "_request", request)

    assert api.rag_sources()["sources"][0]["id"] == "s1"
    api.create_chat(context_session_ids=["s1"])
    api.update_chat("c1", context_session_ids=["s1"])

    assert calls[0] == ("GET", "/api/rag/sources", {})
    assert calls[1][0] == "POST" and calls[1][2]["json"]["context_session_ids"] == ["s1"]
    assert calls[2][0] == "PATCH" and calls[2][2]["json"]["context_session_ids"] == ["s1"]
