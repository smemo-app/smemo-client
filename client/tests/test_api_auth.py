"""API-Client: Login, 2FA, Passwort, Anmeldeverlauf und Fehlermeldungen."""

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


class FakeHttpResponse:
    """Antwort eines (vorgetäuschten) httpx-Clients mit Status/Kopfzeilen."""

    def __init__(
        self,
        status_code: int,
        payload: object | None = None,
        headers: dict[str, str] | None = None,
        text: str = "",
    ) -> None:
        self.status_code = status_code
        self._payload = payload
        self.headers = headers or {}
        self.text = text

    def json(self) -> object:
        if self._payload is None:
            raise ValueError("kein JSON")
        return self._payload


class FakeHttpClient:
    def __init__(self, response: FakeHttpResponse) -> None:
        self.response = response

    def request(self, _method: str, _path: str, **_kwargs: object) -> FakeHttpResponse:
        return self.response

    def close(self) -> None:
        pass


def test_login_payloads() -> None:
    api = SmemoApiClient("http://smemo.example.org")
    calls: list[tuple[str, dict[str, object]]] = []

    def post(path: str, payload: dict[str, object]) -> dict[str, object]:
        calls.append((path, payload))
        api.session_token = "sitzung-1"
        return {"user": {"username": payload["username"]}}

    api._post_session = post  # type: ignore[method-assign]
    api.login("anna", "geheim")
    api.login("anna", "geheim", "123456")

    assert calls == [
        ("/api/auth/login", {"username": "anna", "password": "geheim"}),
        (
            "/api/auth/login",
            {"username": "anna", "password": "geheim", "totp": "123456"},
        ),
    ]
    assert not hasattr(api, "token")
    assert not hasattr(api, "register")


def test_account_endpoints_and_parameters(monkeypatch: pytest.MonkeyPatch) -> None:
    api = SmemoApiClient("http://smemo.example.org", session_token="sid")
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
    api = SmemoApiClient("http://smemo.example.org", session_token="sid")

    def boom(*_args: object, **_kwargs: object) -> FakeResponse:
        raise SmemoApiError("POST /api/auth/logout -> 500: Serverfehler")

    monkeypatch.setattr(api, "_request", boom)

    with pytest.raises(SmemoApiError):
        api.logout()
    assert api.session_token == ""
    assert api.user == {}


def test_headers_send_bearer_without_shared_token() -> None:
    api = SmemoApiClient("http://smemo.example.org", session_token="sid")
    assert api._headers() == {"Authorization": "Bearer sid"}
    api.session_token = ""
    assert api._headers() == {}


def test_rate_limit_reports_retry_after() -> None:
    response = FakeHttpResponse(
        429,
        {"detail": "Zu viele Fehlversuche – bitte einen Moment warten."},
        headers={"Retry-After": "42"},
    )
    api = SmemoApiClient("http://smemo.example.org", session=FakeHttpClient(response))  # type: ignore[arg-type]

    with pytest.raises(SmemoApiError) as excinfo:
        api.health()
    message = str(excinfo.value)
    assert "429" in message
    assert "Zu viele Fehlversuche" in message
    assert "42" in message


def test_unauthorized_reports_expired_session() -> None:
    response = FakeHttpResponse(401, {"detail": "Anmeldung erforderlich."})
    api = SmemoApiClient("http://smemo.example.org", session=FakeHttpClient(response))  # type: ignore[arg-type]

    with pytest.raises(SmemoApiError) as excinfo:
        api.list_sessions()
    assert "Sitzung abgelaufen oder nicht angemeldet" in str(excinfo.value)


def test_login_unauthorized_keeps_generic_message() -> None:
    """Ein falsches Passwort ist kein „Sitzung abgelaufen“."""
    response = FakeHttpResponse(
        401, {"detail": "Anmeldung fehlgeschlagen – Benutzername/Passwort falsch."}
    )
    message = SmemoApiClient._error_detail(response, "POST", "/api/auth/login")
    assert "Anmeldung fehlgeschlagen" in message
    assert "Sitzung abgelaufen" not in message


class _FakePostClient:
    """Ersetzt ``httpx.Client`` in ``_post_session`` (liefert eine Antwort)."""

    def __init__(self, response: FakeHttpResponse) -> None:
        self.response = response

    def __enter__(self) -> "_FakePostClient":
        return self

    def __exit__(self, *_exc: object) -> bool:
        return False

    def post(self, *_args: object, **_kwargs: object) -> FakeHttpResponse:
        return self.response


def test_login_webauthn_required_explains_hardware_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Passwort korrekt, aber Hardware-Schlüssel nötig: klare Meldung statt „Cookie fehlt“."""
    import smemo_client.api as api_module

    response = FakeHttpResponse(200, {"ok": False, "next": "webauthn"})
    response.cookies = {}  # type: ignore[attr-defined]
    monkeypatch.setattr(
        api_module.httpx, "Client", lambda **_kwargs: _FakePostClient(response)
    )

    api = SmemoApiClient("http://smemo.example.org")
    with pytest.raises(SmemoApiError) as excinfo:
        api.login("admin", "geheim")
    assert "Hardware-Schlüssel" in str(excinfo.value)


def test_login_with_recovery_payloads() -> None:
    api = SmemoApiClient("http://smemo.example.org")
    calls: list[tuple[str, dict[str, object]]] = []

    def post_public(path: str, payload: dict[str, object]) -> tuple[dict[str, object], str]:
        calls.append((path, payload))
        return ({"ok": True, "user": {"username": payload["username"]}}, "sitzung-1")

    api._post_public = post_public  # type: ignore[method-assign]
    api.login_with_recovery("anna", "AB12-CD34-EF56")
    api.login_with_recovery("anna", "AB12-CD34-EF56", password="geheim")

    assert calls == [
        ("/api/auth/login/recovery", {"username": "anna", "code": "AB12-CD34-EF56"}),
        (
            "/api/auth/login/recovery",
            {"username": "anna", "code": "AB12-CD34-EF56", "password": "geheim"},
        ),
    ]
    assert api.session_token == "sitzung-1"


def test_login_with_recovery_needs_password_message() -> None:
    api = SmemoApiClient("http://smemo.example.org")
    api._post_public = lambda path, payload: ({"ok": False, "next": "password"}, "")  # type: ignore[method-assign]

    with pytest.raises(SmemoApiError) as excinfo:
        api.login_with_recovery("anna", "AB12-CD34-EF56")
    assert "Passwort" in str(excinfo.value)
