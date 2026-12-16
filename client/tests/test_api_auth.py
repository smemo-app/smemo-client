"""API-Client: Registrierung, Login, 2FA, Passwort und Anmeldeverlauf."""

from __future__ import annotations

import sys
from pathlib import Path

CLIENT_ROOT = Path(__file__).resolve().parents[1]
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

import pytest

from smemo_client.api import SmemoApiClient, SmemoApiError


class FakeResponse:
    def __init__(self, payload: object) -> None:
        self.payload = payload

    def json(self) -> object:
        return self.payload


def test_login_and_register_payloads() -> None:
    api = SmemoApiClient("http://smemo.example.org", "gate")
    calls: list[tuple[str, dict[str, object]]] = []

    def post(path: str, payload: dict[str, object]) -> dict[str, object]:
        calls.append((path, payload))
        api.session_token = "sitzung-1"
        return {"user": {"username": payload["username"]}}

    api._post_session = post  # type: ignore[method-assign]
    api.login("anna", "geheim")
    api.login("anna", "geheim", "123456")
    api.register("bob", "passwort123")

    assert calls == [
        ("/api/auth/login", {"username": "anna", "password": "geheim"}),
        (
            "/api/auth/login",
            {"username": "anna", "password": "geheim", "totp": "123456"},
        ),
        ("/api/auth/register", {"username": "bob", "password": "passwort123"}),
    ]


def test_account_endpoints_and_parameters(monkeypatch: pytest.MonkeyPatch) -> None:
    api = SmemoApiClient("http://smemo.example.org", "gate", session_token="sid")
    calls: list[tuple[str, str, dict[str, object]]] = []

    def request(method: str, path: str, **kwargs: object) -> FakeResponse:
        calls.append((method, path, kwargs))
        if path == "/api/auth/totp":
            return FakeResponse(
                {"enabled": True, "confirmed_at": "2026-01-01T10:00:00"}
            )
        if path == "/api/auth/totp/setup":
            return FakeResponse(
                {"secret": "ABC", "uri": "otpauth://totp/x", "qr_svg": ""}
            )
        if path == "/api/auth/logins":
            return FakeResponse({"events": [{"at": "2026-01-01T10:00:00"}]})
        return FakeResponse({"ok": True})

    monkeypatch.setattr(api, "_request", request)

    assert api.auth_status()["ok"] is True
    assert api.totp_status()["enabled"] is True
    assert api.start_totp_setup()["secret"] == "ABC"
    assert api.enable_totp("123456")["ok"] is True
    assert api.disable_totp("geheim", "123456")["ok"] is True
    assert api.change_password("alt1234567", "neu1234567")["ok"] is True
    events = api.login_history(10)

    assert events == [{"at": "2026-01-01T10:00:00"}]
    paths = [(method, path) for method, path, _kwargs in calls]
    assert paths == [
        ("GET", "/api/auth/status"),
        ("GET", "/api/auth/totp"),
        ("POST", "/api/auth/totp/setup"),
        ("POST", "/api/auth/totp/enable"),
        ("POST", "/api/auth/totp/disable"),
        ("POST", "/api/auth/password"),
        ("GET", "/api/auth/logins"),
    ]
    payloads = [kwargs.get("json") for _method, _path, kwargs in calls]
    assert {"code": "123456"} in payloads
    assert {"password": "geheim", "code": "123456"} in payloads
    assert {
        "current_password": "alt1234567",
        "new_password": "neu1234567",
    } in payloads
    logins_kwargs = calls[-1][2]
    assert logins_kwargs["params"] == {"limit": 10}


def test_logout_clears_session_even_on_error(monkeypatch: pytest.MonkeyPatch) -> None:
    api = SmemoApiClient("http://smemo.example.org", "gate", session_token="sid")

    def boom(*_args: object, **_kwargs: object) -> FakeResponse:
        raise SmemoApiError("POST /api/auth/logout -> 500: Serverfehler")

    monkeypatch.setattr(api, "_request", boom)

    with pytest.raises(SmemoApiError):
        api.logout()
    assert api.session_token == ""
    assert api.user == {}
