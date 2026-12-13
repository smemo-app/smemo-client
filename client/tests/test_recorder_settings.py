"""Tests für die Konfiguration des eigenständigen Aufnahme-Clients."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

CLIENT_ROOT = Path(__file__).resolve().parents[1]
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

from smemo_client import settings as settings_module  # noqa: E402
from smemo_client.settings import (  # noqa: E402
    RecorderConfig,
    config_path,
    default_config_dir,
    load_config,
    needs_setup,
    normalize_server_url,
    resolve_config,
    save_config,
)


def test_normalize_server_url() -> None:
    assert normalize_server_url("192.168.1.20:8080") == "http://192.168.1.20:8080"
    assert normalize_server_url(" https://smemo.example.org/ ") == "https://smemo.example.org"
    assert normalize_server_url("http://[::1]:8080") == "http://[::1]:8080"


@pytest.mark.parametrize(
    "value",
    (
        "",
        "   ",
        "ftp://host",
        "http://host/pfad",
        "http://user:pw@host",
        "http://host?x=1",
    ),
)
def test_normalize_server_url_rejects_bad_input(value: str) -> None:
    with pytest.raises(ValueError):
        normalize_server_url(value)


def test_config_roundtrip(tmp_path: Path) -> None:
    path = tmp_path / "recorder.json"
    assert load_config(path) == RecorderConfig()  # fehlende Datei = leer
    config = RecorderConfig(
        url="http://server:8080",
        token="zugangs-token",
        username="anna",
        session_token="sitzung",
    )
    save_config(config, path)
    loaded = load_config(path)
    assert loaded.url == "http://server:8080"
    assert loaded.token == "zugangs-token"
    assert loaded.username == "anna"
    assert loaded.session_token == "sitzung"
    assert loaded.source == "file"
    assert loaded.mode == "session"
    assert loaded.configured is True
    if os.name != "nt":
        assert path.stat().st_mode & 0o777 == 0o600


def test_broken_config_is_ignored(tmp_path: Path) -> None:
    path = tmp_path / "recorder.json"
    path.write_text("{kaputt", encoding="utf-8")
    assert load_config(path) == RecorderConfig()


def test_config_with_bom_is_read(tmp_path: Path) -> None:
    """Editor/Notepad schreiben UTF-8 mit BOM – die Einrichtung darf nicht verloren gehen."""
    path = tmp_path / "recorder.json"
    path.write_text(
        '\ufeff{"url": "http://server:8080", "token": "t"}', encoding="utf-8"
    )
    config = load_config(path)
    assert config.url == "http://server:8080"
    assert config.token == "t"


def test_env_has_priority_over_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "recorder.json"
    save_config(
        RecorderConfig(
            url="http://datei:1", token="datei-token", session_token="sitzung", username="anna"
        ),
        path,
    )
    monkeypatch.setenv("SMEMO_API", "http://127.0.0.1:9000/")
    monkeypatch.setenv("SMEMO_TOKEN", "env-token")
    monkeypatch.delenv("SMEMO_USER", raising=False)

    resolved = resolve_config(path)
    assert resolved.url == "http://127.0.0.1:9000"
    assert resolved.token == "env-token"
    assert resolved.username == "anna"  # aus der Datei übernommen
    assert resolved.session_token == ""  # Token hat Vorrang vor der Sitzung
    assert resolved.source == "env"


def test_env_without_token_keeps_session(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "recorder.json"
    save_config(RecorderConfig(url="http://datei:1", session_token="sitzung"), path)
    monkeypatch.setenv("SMEMO_API", "http://127.0.0.1:9000")
    monkeypatch.delenv("SMEMO_TOKEN", raising=False)
    resolved = resolve_config(path)
    assert resolved.session_token == "sitzung"
    assert resolved.url == "http://127.0.0.1:9000"


def test_config_path_can_be_redirected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = tmp_path / "profil" / "recorder.json"
    monkeypatch.setenv("SMEMO_RECORDER_CONFIG", str(target))
    assert config_path() == target.resolve()
    assert default_config_dir() == target.resolve().parent


def test_default_config_dir_per_platform(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("SMEMO_RECORDER_CONFIG", raising=False)
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setattr(settings_module.sys, "platform", "win32")
    assert default_config_dir() == tmp_path / "appdata" / "Smemo"

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.setattr(settings_module.sys, "platform", "linux")
    assert default_config_dir() == tmp_path / "xdg" / "smemo"


def _fake_exe(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Gebündelte Anwendung vortäuschen (``sys.frozen`` + Pfad der EXE)."""
    exe = tmp_path / "SmemoAufnahme.exe"
    exe.write_bytes(b"MZ")
    monkeypatch.setattr(settings_module.sys, "frozen", True, raising=False)
    monkeypatch.setattr(settings_module.sys, "executable", str(exe))
    return exe


def test_portable_package_keeps_data_next_to_exe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``portable.txt`` neben der EXE: Daten bleiben im Programmordner."""
    monkeypatch.delenv("SMEMO_RECORDER_CONFIG", raising=False)
    monkeypatch.delenv("SMEMO_PORTABLE", raising=False)
    _fake_exe(tmp_path, monkeypatch)
    (tmp_path / "portable.txt").write_text("portabel\n", encoding="utf-8")

    assert default_config_dir() == tmp_path / "data"
    assert config_path() == tmp_path / "data" / "recorder.json"


def test_portable_mode_can_be_switched_off(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``SMEMO_PORTABLE=0`` schaltet den Portabel-Modus ab (Profil gilt)."""
    monkeypatch.delenv("SMEMO_RECORDER_CONFIG", raising=False)
    monkeypatch.setenv("SMEMO_PORTABLE", "0")
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setattr(settings_module.sys, "platform", "win32")
    _fake_exe(tmp_path, monkeypatch)
    (tmp_path / "portable.txt").write_text("portabel\n", encoding="utf-8")

    assert default_config_dir() == tmp_path / "appdata" / "Smemo"


def test_portable_marker_is_ignored_without_exe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Im Python-Betrieb (Entwicklung) bleibt das Benutzerprofil zuständig."""
    monkeypatch.delenv("SMEMO_RECORDER_CONFIG", raising=False)
    monkeypatch.delenv("SMEMO_PORTABLE", raising=False)
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setattr(settings_module.sys, "platform", "win32")
    monkeypatch.setattr(settings_module.sys, "frozen", False, raising=False)
    monkeypatch.chdir(tmp_path)
    (tmp_path / "portable.txt").write_text("portabel\n", encoding="utf-8")

    assert default_config_dir() == tmp_path / "appdata" / "Smemo"


def test_explicit_config_beats_portable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``SMEMO_RECORDER_CONFIG`` hat immer Vorrang."""
    target = tmp_path / "profil" / "recorder.json"
    monkeypatch.setenv("SMEMO_RECORDER_CONFIG", str(target))
    _fake_exe(tmp_path, monkeypatch)
    (tmp_path / "portable.txt").write_text("portabel\n", encoding="utf-8")

    assert config_path() == target.resolve()
    assert default_config_dir() == target.resolve().parent


def test_ca_bundle_roundtrip_and_env_priority(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """CA-Datei gehört zur Konfiguration – Umgebung hat Vorrang."""
    path = tmp_path / "recorder.json"
    save_config(
        RecorderConfig(url="https://smemo.local:8443", token="t", ca_bundle="C:/ca.pem"),
        path,
    )
    assert load_config(path).ca_bundle == "C:/ca.pem"

    monkeypatch.delenv("SMEMO_API", raising=False)
    monkeypatch.delenv("SMEMO_TOKEN", raising=False)
    monkeypatch.setenv("SMEMO_CA_BUNDLE", "D:/bundle.pem")
    resolved = resolve_config(path)
    assert resolved.ca_bundle == "D:/bundle.pem"
    # Nur die CA kam aus der Umgebung: Quelle bleibt die Datei.
    assert resolved.source == "file"

    monkeypatch.delenv("SMEMO_CA_BUNDLE")
    assert resolve_config(path).ca_bundle == "C:/ca.pem"


def test_tokens_are_not_stored_in_plain_json(tmp_path: Path) -> None:
    """Token/Sitzung liegen getrennt (DPAPI bzw. 0600-Datei), nicht in der JSON."""
    path = tmp_path / "recorder.json"
    save_config(
        RecorderConfig(url="http://server:8080", token="geheim", session_token="sitzung"),
        path,
    )
    text = path.read_text(encoding="utf-8")
    assert "geheim" not in text
    assert "sitzung" not in text
    loaded = load_config(path)
    assert loaded.token == "geheim"
    assert loaded.session_token == "sitzung"


def test_plaintext_token_is_migrated(tmp_path: Path) -> None:
    """Altbestand: Klartext-Token wandert beim Laden in die geschützte Ablage."""
    path = tmp_path / "recorder.json"
    path.write_text(
        '{"url": "http://server:8080", "token": "alt", "session_token": "sitzung"}',
        encoding="utf-8",
    )
    loaded = load_config(path)
    assert loaded.token == "alt"
    assert loaded.session_token == "sitzung"
    assert "alt" not in path.read_text(encoding="utf-8")
    assert (tmp_path / "recorder.secrets").is_file()


def test_encrypt_recordings_roundtrip_and_env_override(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "recorder.json"
    save_config(
        RecorderConfig(url="http://server:8080", token="t", encrypt_recordings=True), path
    )
    assert load_config(path).encrypt_recordings is True
    monkeypatch.setenv("SMEMO_ENCRYPT_RECORDINGS", "0")
    monkeypatch.delenv("SMEMO_API", raising=False)
    monkeypatch.delenv("SMEMO_TOKEN", raising=False)
    monkeypatch.delenv("SMEMO_CA_BUNDLE", raising=False)
    assert resolve_config(path).encrypt_recordings is False


def test_needs_setup_only_without_address() -> None:
    assert needs_setup(RecorderConfig()) is True
    assert needs_setup(RecorderConfig(url="http://server:8080")) is False
