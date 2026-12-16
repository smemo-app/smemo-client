"""CLI: Login, Registrierung, 2FA, Passwort und gespeicherte Sitzung."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import ClassVar

import pytest

CLIENT_ROOT = Path(__file__).resolve().parents[1]
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

from smemo_client import cli  # noqa: E402
from smemo_client.settings import (  # noqa: E402
    RecorderConfig,
    load_config,
    save_config,
)


class FakeCliApi:
    instances: ClassVar[list[FakeCliApi]] = []

    def __init__(
        self,
        base_url: str,
        token: str | None = None,
        *,
        session_token: str = "",
        timeout: float = 0.0,
        ca_bundle: str = "",
    ) -> None:
        self.base_url = base_url
        self.token = token or ""
        self.session_token = session_token
        self.ca_bundle = ca_bundle
        self.timeout = timeout
        self.calls: list[object] = []
        FakeCliApi.instances.append(self)

    def login(
        self, username: str, password: str, totp: str | None = None
    ) -> dict[str, object]:
        self.calls.append(("login", username, password, totp))
        self.session_token = "sitzung-login"
        return {"user": {"username": username, "role": "user", "id": "u1"}}

    def register(self, username: str, password: str) -> dict[str, object]:
        self.calls.append(("register", username, password))
        self.session_token = "sitzung-register"
        return {"user": {"username": username, "role": "user", "id": "u2"}}

    def logout(self) -> None:
        self.calls.append("logout")
        self.session_token = ""

    def me(self) -> dict[str, object]:
        return {
            "authenticated": bool(self.session_token),
            "user": {"username": "anna", "role": "user", "id": "u1"},
        }

    def auth_status(self) -> dict[str, object]:
        return {"registration": True, "public_origin": "https://smemo.example.org"}

    def totp_status(self) -> dict[str, object]:
        return {"enabled": False, "confirmed_at": ""}

    def start_totp_setup(self) -> dict[str, object]:
        return {"secret": "ABC123", "uri": "otpauth://totp/x", "qr_svg": ""}

    def enable_totp(self, code: str) -> dict[str, object]:
        self.calls.append(("enable_totp", code))
        return {"enabled": True}

    def disable_totp(self, password: str, code: str | None = None) -> dict[str, object]:
        self.calls.append(("disable_totp", password, code))
        return {"enabled": False}

    def change_password(self, current: str, new: str) -> dict[str, object]:
        self.calls.append(("change_password", current, new))
        return {"ok": True}

    def login_history(self, limit: int = 25) -> list[dict[str, object]]:
        return [
            {
                "at": "2026-01-01T10:00:00",
                "success": True,
                "method": "password",
                "client": "Smemo-Client/CLI",
                "ip": "127.0.0.1",
            }
        ]

    def close(self) -> None:
        self.calls.append("close")


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    FakeCliApi.instances.clear()
    for name in (
        "SMEMO_API",
        "SMEMO_TOKEN",
        "SMEMO_USER",
        "SMEMO_CA_BUNDLE",
        "SMEMO_RECORDER_CONFIG",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(cli, "SmemoApiClient", FakeCliApi)


def _config(tmp_path: Path, **overrides: object) -> Path:
    path = tmp_path / "recorder.json"
    values: dict[str, object] = {"url": "http://server:8080", "token": "gate"}
    values.update(overrides)
    save_config(RecorderConfig(**values), path)  # type: ignore[arg-type]
    return path


def _args(*argv: str) -> object:
    return cli.build_parser().parse_args(list(argv))


def test_parser_contains_account_commands() -> None:
    parser = cli.build_parser()
    choices = parser._subparsers._group_actions[0].choices  # type: ignore[attr-defined]
    for command in (
        "login",
        "register",
        "logout",
        "whoami",
        "totp",
        "password",
        "logins",
    ):
        assert command in choices


def test_login_saves_session(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config_file = _config(tmp_path)
    code = cli._handle_login(
        _args(
            "login",
            "--username",
            "anna",
            "--password",
            "geheim1234",
            "--totp",
            "123456",
            "--config",
            str(config_file),
        )
    )

    assert code == 0
    saved = load_config(config_file)
    assert saved.username == "anna"
    assert saved.session_token == "sitzung-login"
    assert FakeCliApi.instances[0].calls[-1] == "close"
    assert "Angemeldet als anna" in capsys.readouterr().out


def test_register_saves_session(tmp_path: Path) -> None:
    config_file = _config(tmp_path)
    code = cli._handle_register(
        _args(
            "register",
            "--username",
            "bob",
            "--password",
            "passwort1234",
            "--config",
            str(config_file),
        )
    )

    assert code == 0
    saved = load_config(config_file)
    assert saved.username == "bob"
    assert saved.session_token == "sitzung-register"
    assert ("register", "bob", "passwort1234") in FakeCliApi.instances[0].calls


def test_logout_removes_session(tmp_path: Path) -> None:
    config_file = _config(tmp_path, session_token="sitzung-alt", username="anna")
    code = cli._handle_logout(_args("logout", "--config", str(config_file)))

    assert code == 0
    saved = load_config(config_file)
    assert saved.session_token == ""
    assert saved.username == "anna"
    assert "logout" in FakeCliApi.instances[0].calls


def test_totp_setup_enable_disable(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config_file = _config(tmp_path, session_token="sitzung-1", username="anna")

    assert cli._handle_totp(_args("totp", "setup", "--config", str(config_file))) == 0
    assert "ABC123" in capsys.readouterr().out

    assert (
        cli._handle_totp(
            _args("totp", "enable", "123456", "--config", str(config_file))
        )
        == 0
    )
    api = FakeCliApi.instances[-1]
    assert ("enable_totp", "123456") in api.calls

    assert (
        cli._handle_totp(
            _args(
                "totp",
                "disable",
                "--password",
                "geheim1234",
                "--code",
                "123456",
                "--config",
                str(config_file),
            )
        )
        == 0
    )
    api = FakeCliApi.instances[-1]
    assert ("disable_totp", "geheim1234", "123456") in api.calls


def test_password_change_clears_session(tmp_path: Path) -> None:
    config_file = _config(tmp_path, session_token="sitzung-1", username="anna")
    code = cli._handle_password(
        _args(
            "password",
            "change",
            "--current",
            "alt1234567",
            "--new",
            "neu1234567",
            "--config",
            str(config_file),
        )
    )

    assert code == 0
    saved = load_config(config_file)
    assert saved.session_token == ""
    assert (
        "change_password",
        "alt1234567",
        "neu1234567",
    ) in FakeCliApi.instances[0].calls


def test_connection_uses_saved_session(tmp_path: Path) -> None:
    config_file = _config(tmp_path, session_token="sitzung-1")
    args = _args("record", "--no-upload", "--config", str(config_file))

    api_url, token, _ca_bundle, session = cli._connection(args)

    assert api_url == "http://server:8080"
    assert token == "gate"
    assert session == "sitzung-1"
