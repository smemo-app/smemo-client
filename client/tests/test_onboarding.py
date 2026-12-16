"""Tests für die Erst-Einrichtung (Adresse, Zugangs-Token, Benutzerkonto)."""

from __future__ import annotations

import sys
from pathlib import Path

from typing import ClassVar

import pytest

CLIENT_ROOT = Path(__file__).resolve().parents[1]
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

from smemo_client.api import SmemoApiError  # noqa: E402
from smemo_client.onboarding import (  # noqa: E402
    build_config,
    probe_connection,
    register_account,
)
from smemo_client.settings import RecorderConfig  # noqa: E402


class FakeApi:
    """Ersatz für ``SmemoApiClient`` ohne Netzwerk."""

    instances: ClassVar[list[FakeApi]] = []
    fail_health = False

    def __init__(
        self,
        url: str,
        token: str | None = None,
        *,
        session_token: str = "",
        timeout: float = 0.0,
        **_: object,
    ) -> None:
        self.url = url
        self.token = token or ""
        self.session_token = session_token
        self.timeout = timeout
        self.calls: list[object] = []
        self.closed = False
        FakeApi.instances.append(self)

    def health(self) -> dict[str, str]:
        self.calls.append("health")
        if FakeApi.fail_health:
            raise SmemoApiError("Backend nicht erreichbar")
        return {"status": "ok"}

    def login(
        self, username: str, password: str, totp: str | None = None
    ) -> dict[str, object]:
        call = ("login", username, password)
        self.calls.append(call + ((totp,) if totp else ()))
        if password == "falsch":
            raise SmemoApiError("POST /api/auth/login -> 401: Ungültige Zugangsdaten.")
        self.session_token = "sitzung-1"
        return {"user": {"username": username, "role": "admin"}}

    def me(self) -> dict[str, object]:
        self.calls.append("me")
        if self.session_token:
            return {"authenticated": True, "user": {"username": "anna", "role": "admin"}}
        return {"authenticated": False, "user": None}

    def register(self, username: str, password: str) -> dict[str, object]:
        self.calls.append(("register", username, password))
        if password == "backendfehler":
            raise SmemoApiError("POST /api/auth/register -> 400: Benutzername vergeben")
        self.session_token = "sitzung-neu"
        return {"user": {"username": username, "role": "user"}}

    def list_sessions(self) -> list[dict[str, object]]:
        self.calls.append("list")
        return []

    def close(self) -> None:
        self.closed = True


@pytest.fixture(autouse=True)
def _reset_fake() -> None:
    FakeApi.instances.clear()
    FakeApi.fail_health = False


def test_build_config_token_mode() -> None:
    config = build_config(url="server:8080", token=" abc ", api_factory=FakeApi)
    assert config.url == "http://server:8080"
    assert config.token == "abc"
    assert config.session_token == ""
    assert config.mode == "token"


def test_build_config_requires_token() -> None:
    with pytest.raises(ValueError) as excinfo:
        build_config(url="server:8080", api_factory=FakeApi)
    assert "Zugangs-Token" in str(excinfo.value)


def test_build_config_account_logs_in_without_storing_password() -> None:
    config = build_config(
        url="https://smemo.example.org",
        token="gate",
        username="anna",
        password="geheim",
        api_factory=FakeApi,
    )
    assert config.url == "https://smemo.example.org"
    assert config.username == "anna"
    assert config.token == "gate"  # Token bleibt immer erhalten
    assert config.session_token == "sitzung-1"
    assert config.mode == "session"
    assert "geheim" not in config.as_dict().values()
    assert FakeApi.instances[0].calls == [("login", "anna", "geheim")]
    assert FakeApi.instances[0].closed is True


def test_build_config_forwards_totp_code() -> None:
    """2FA-Code geht nur an die Anmeldung – nicht in die gespeicherte Konfiguration."""
    config = build_config(
        url="https://smemo.example.org",
        token="gate",
        username="anna",
        password="geheim",
        totp="123456",
        api_factory=FakeApi,
    )
    assert config.session_token == "sitzung-1"
    assert "123456" not in str(config.as_dict())
    assert FakeApi.instances[0].calls == [("login", "anna", "geheim", "123456")]


def test_build_config_reports_bad_password() -> None:
    with pytest.raises(ValueError) as excinfo:
        build_config(
            url="http://server:8080",
            token="gate",
            username="anna",
            password="falsch",
            api_factory=FakeApi,
        )
    assert "Anmeldung fehlgeschlagen" in str(excinfo.value)


def test_build_config_account_fields_must_match() -> None:
    """Benutzername ohne Passwort (und umgekehrt) ist ein Eingabefehler."""
    with pytest.raises(ValueError) as excinfo:
        build_config(url="http://s:1", token="gate", username="anna", api_factory=FakeApi)
    assert "Passwort" in str(excinfo.value)
    with pytest.raises(ValueError) as excinfo:
        build_config(url="http://s:1", token="gate", password="geheim", api_factory=FakeApi)
    assert "Benutzernamen" in str(excinfo.value)


def test_dialog_reads_fields_before_starting_worker() -> None:
    """Tk-Variablen nur im Hauptthread lesen – sonst „main thread is not in main loop"."""
    source = (CLIENT_ROOT / "smemo_client" / "onboarding.py").read_text(encoding="utf-8")
    assert "values = self._values()" in source
    for name in ("_test", "_save"):
        start = source.index(f"def {name}(")
        block = source[start : start + 800]
        assert "self._collect()" not in block, f"{name}: Felder im Worker gelesen"
        assert "self.url_var.get()" not in block, f"{name}: Tk-Variable im Worker gelesen"


def test_build_config_keeps_ca_bundle(tmp_path: Path) -> None:
    """Eigene CA: der Pfad wird geprüft und gespeichert."""
    ca = tmp_path / "smemo-ca.crt"
    ca.write_text("-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----\n", encoding="utf-8")

    config = build_config(
        url="https://smemo.local:8443", token="gate", ca_bundle=str(ca), api_factory=FakeApi
    )
    assert config.ca_bundle == str(ca)
    assert config.as_dict()["ca_bundle"] == str(ca)


def test_build_config_keeps_encryption_flag() -> None:
    """Die Installer-Frage landet in der Konfiguration (nicht nur in einer Anzeige)."""
    config = build_config(
        url="http://server:8080",
        token="gate",
        encrypt_recordings=True,
        api_factory=FakeApi,
    )
    assert config.encrypt_recordings is True
    assert config.as_dict()["encrypt_recordings"] is True


def test_build_config_rejects_missing_ca_file(tmp_path: Path) -> None:
    with pytest.raises(ValueError) as excinfo:
        build_config(
            url="https://smemo.local:8443",
            token="gate",
            ca_bundle=str(tmp_path / "fehlt.crt"),
            api_factory=FakeApi,
        )
    assert "CA-Datei nicht gefunden" in str(excinfo.value)


def test_probe_connection_token_mode() -> None:
    ok, detail = probe_connection(
        RecorderConfig(url="http://server:8080", token="t"), api_factory=FakeApi
    )
    assert ok is True
    assert "Zugangs-Token" in detail
    api = FakeApi.instances[0]
    # Ohne Anmeldung wird der Zugang über einen echten Datenaufruf geprüft.
    assert api.calls == ["health", "me", "list"]
    assert api.closed is True


def test_probe_connection_user_mode() -> None:
    ok, detail = probe_connection(
        RecorderConfig(url="http://server:8080", session_token="sitzung-1"),
        api_factory=FakeApi,
    )
    assert ok is True
    assert "anna" in detail


def test_probe_connection_reports_errors() -> None:
    FakeApi.fail_health = True
    ok, detail = probe_connection(RecorderConfig(url="http://server:8080"), api_factory=FakeApi)
    assert ok is False
    assert "nicht erreichbar" in detail

    ok, detail = probe_connection(RecorderConfig(), api_factory=FakeApi)
    assert ok is False
    assert "Adresse" in detail


# -- Selbst-Registrierung ------------------------------------------------------
def test_register_account_creates_and_returns_session() -> None:
    username, session = register_account(
        url="server:8080",
        token="gate",
        username="anna",
        password="geheim1234",
        password_confirm="geheim1234",
        api_factory=FakeApi,
    )

    assert username == "anna"
    assert session == "sitzung-neu"
    api = FakeApi.instances[0]
    assert api.url == "http://server:8080"
    assert api.token == "gate"
    assert api.calls == [("register", "anna", "geheim1234")]
    assert api.closed is True


def test_register_account_validates_inputs() -> None:
    with pytest.raises(ValueError) as excinfo:
        register_account(
            url="server:8080",
            token="",
            username="anna",
            password="geheim1234",
            api_factory=FakeApi,
        )
    assert "Zugangs-Token" in str(excinfo.value)

    with pytest.raises(ValueError) as excinfo:
        register_account(
            url="server:8080",
            token="gate",
            username="an",
            password="geheim1234",
            api_factory=FakeApi,
        )
    assert "3 Zeichen" in str(excinfo.value)

    with pytest.raises(ValueError) as excinfo:
        register_account(
            url="server:8080",
            token="gate",
            username="anna",
            password="kurz",
            api_factory=FakeApi,
        )
    assert "10 Zeichen" in str(excinfo.value)

    with pytest.raises(ValueError) as excinfo:
        register_account(
            url="server:8080",
            token="gate",
            username="anna",
            password="geheim1234",
            password_confirm="anders12345",
            api_factory=FakeApi,
        )
    assert "stimmen nicht" in str(excinfo.value)


def test_register_account_reports_backend_error() -> None:
    with pytest.raises(ValueError) as excinfo:
        register_account(
            url="server:8080",
            token="gate",
            username="anna",
            password="backendfehler",
            api_factory=FakeApi,
        )
    assert "Registrierung fehlgeschlagen" in str(excinfo.value)


def test_build_config_uses_existing_session() -> None:
    """Nach der Registrierung liegt die Sitzung vor – kein zweiter Login."""
    config = build_config(
        url="server:8080",
        token="gate",
        username="anna",
        password="",
        session_token="sitzung-neu",
        api_factory=FakeApi,
    )

    assert config.username == "anna"
    assert config.session_token == "sitzung-neu"
    assert config.mode == "session"
    assert FakeApi.instances == []
