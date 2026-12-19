"""Tests für die Erst-Einrichtung (Server-Adresse, Benutzerkonto)."""

from __future__ import annotations

import sys
from pathlib import Path

from typing import ClassVar

import pytest

CLIENT_ROOT = Path(__file__).resolve().parents[1]
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

from smemo_client.api import SmemoApiError  # noqa: E402
from smemo_client.applock import LockSettings, load_lock_settings  # noqa: E402
from smemo_client.onboarding import (  # noqa: E402
    build_config,
    persist_lock_and_config,
    probe_connection,
)
from smemo_client.settings import RecorderConfig, load_config  # noqa: E402


class FakeApi:
    """Ersatz für ``SmemoApiClient`` ohne Netzwerk."""

    instances: ClassVar[list[FakeApi]] = []
    fail_health = False

    def __init__(
        self,
        url: str,
        *,
        session_token: str = "",
        timeout: float = 0.0,
        ca_bundle: str = "",
        **_: object,
    ) -> None:
        self.url = url
        self.session_token = session_token
        self.ca_bundle = ca_bundle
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

    def close(self) -> None:
        self.closed = True


@pytest.fixture(autouse=True)
def _reset_fake() -> None:
    FakeApi.instances.clear()
    FakeApi.fail_health = False


def test_build_config_requires_username() -> None:
    with pytest.raises(ValueError) as excinfo:
        build_config(url="server:8080", api_factory=FakeApi)
    assert "Benutzernamen" in str(excinfo.value)


def test_build_config_requires_password_without_session() -> None:
    with pytest.raises(ValueError) as excinfo:
        build_config(url="server:8080", username="anna", api_factory=FakeApi)
    assert "Passwort" in str(excinfo.value)


def test_build_config_account_logs_in_without_storing_password() -> None:
    config = build_config(
        url="https://smemo.example.org",
        username="anna",
        password="geheim",
        api_factory=FakeApi,
    )
    assert config.url == "https://smemo.example.org"
    assert config.username == "anna"
    assert config.session_token == "sitzung-1"
    assert "geheim" not in config.as_dict().values()
    assert FakeApi.instances[0].calls == [("login", "anna", "geheim")]
    assert FakeApi.instances[0].closed is True


def test_build_config_forwards_totp_code() -> None:
    """2FA-Code geht nur an die Anmeldung – nicht in die gespeicherte Konfiguration."""
    config = build_config(
        url="https://smemo.example.org",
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
            username="anna",
            password="falsch",
            api_factory=FakeApi,
        )
    assert "Anmeldung fehlgeschlagen" in str(excinfo.value)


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
        url="https://smemo.local:8443",
        username="anna",
        password="geheim",
        ca_bundle=str(ca),
        api_factory=FakeApi,
    )
    assert config.ca_bundle == str(ca)
    assert config.as_dict()["ca_bundle"] == str(ca)


def test_build_config_keeps_encryption_flag() -> None:
    """Die Installer-Frage landet in der Konfiguration (nicht nur in einer Anzeige)."""
    config = build_config(
        url="http://server:8080",
        username="anna",
        password="geheim",
        encrypt_recordings=True,
        api_factory=FakeApi,
    )
    assert config.encrypt_recordings is True
    assert config.as_dict()["encrypt_recordings"] is True


def test_build_config_rejects_missing_ca_file(tmp_path: Path) -> None:
    with pytest.raises(ValueError) as excinfo:
        build_config(
            url="https://smemo.local:8443",
            username="anna",
            password="geheim",
            ca_bundle=str(tmp_path / "fehlt.crt"),
            api_factory=FakeApi,
        )
    assert "CA-Datei nicht gefunden" in str(excinfo.value)


def test_probe_connection_user_mode() -> None:
    ok, detail = probe_connection(
        RecorderConfig(url="http://server:8080", session_token="sitzung-1"),
        api_factory=FakeApi,
    )
    assert ok is True
    assert "anna" in detail


def test_probe_connection_reports_not_authenticated() -> None:
    ok, detail = probe_connection(
        RecorderConfig(url="http://server:8080"), api_factory=FakeApi
    )
    assert ok is False
    assert "nicht angemeldet" in detail


def test_probe_connection_reports_errors() -> None:
    FakeApi.fail_health = True
    ok, detail = probe_connection(RecorderConfig(url="http://server:8080"), api_factory=FakeApi)
    assert ok is False
    assert "nicht erreichbar" in detail

    ok, detail = probe_connection(RecorderConfig(), api_factory=FakeApi)
    assert ok is False
    assert "Adresse" in detail


def test_build_config_uses_existing_session() -> None:
    """Beim erneuten Speichern bleibt die Sitzung – kein zweiter Login."""
    config = build_config(
        url="server:8080",
        username="anna",
        password="",
        session_token="sitzung-neu",
        api_factory=FakeApi,
    )

    assert config.username == "anna"
    assert config.session_token == "sitzung-neu"
    assert FakeApi.instances == []


def test_persist_lock_and_config_writes_both(tmp_path: Path) -> None:
    """Konfiguration und geänderte Sperre landen zusammen in der Ablage."""
    target = tmp_path / "recorder.json"
    config = RecorderConfig(
        url="http://server:8080", username="anna", session_token="sitzung-1"
    )
    lock = LockSettings(enabled=False)

    persist_lock_and_config(config, lock=lock, lock_changed=True, config_file=target)

    assert load_config(target).session_token == "sitzung-1"
    assert load_lock_settings(target).enabled is False


def test_persist_lock_and_config_keeps_lock_when_unchanged(tmp_path: Path) -> None:
    """Ohne Änderung bleibt die Sperre auf Standard (an)."""
    target = tmp_path / "recorder.json"
    config = RecorderConfig(url="http://server:8080", session_token="sitzung-1")

    persist_lock_and_config(
        config, lock=LockSettings(enabled=False), lock_changed=False, config_file=target
    )

    assert load_config(target).session_token == "sitzung-1"
    assert load_lock_settings(target).enabled is True  # Standard, nicht überschrieben


def test_device_login_applies_lock_changes() -> None:
    """Die Geräte-Code-Anmeldung nutzt dieselbe Sperr-Speicherung."""
    source = (CLIENT_ROOT / "smemo_client" / "onboarding.py").read_text(encoding="utf-8")
    start = source.index("def _device_login(")
    block = source[start : start + 1800]
    assert "persist_lock_and_config" in block
    assert "lock_changed" in block
