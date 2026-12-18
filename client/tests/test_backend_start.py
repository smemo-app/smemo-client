"""Tests für den lokalen Backend-Start aus dem Aufnahme-Fenster.

Auf Linux/macOS wurde vorher immer ``start.ps1`` (PowerShell) aufgerufen – das
konnte dort nie funktionieren. Jetzt entscheidet ``backend_start_command``
plattformgerecht, und ``backend_failure_hint`` nennt den nächsten Schritt.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

CLIENT_ROOT = Path(__file__).resolve().parents[1]
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

from smemo_client.gui import (  # noqa: E402
    backend_failure_hint,
    backend_start_command,
    find_project_root,
)


def _project(tmp_path: Path) -> Path:
    (tmp_path / "scripts").mkdir(parents=True)
    (tmp_path / "docker-compose.yml").write_text("services: {}\n", encoding="utf-8")
    return tmp_path


def test_linux_uses_docker_access_script(tmp_path: Path) -> None:
    root = _project(tmp_path)
    access = root / "scripts" / "docker-access.sh"
    access.write_text("#!/usr/bin/env bash\n", encoding="utf-8")
    command = backend_start_command(root, windows=False)
    assert command == ["bash", str(access), "run", "compose", "up", "-d"]


def test_windows_uses_start_script(tmp_path: Path) -> None:
    root = _project(tmp_path)
    script = root / "scripts" / "start.ps1"
    script.write_text("# start\n", encoding="utf-8")
    command = backend_start_command(root, windows=True)
    assert command is not None
    assert command[:5] == ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File"]
    assert str(script) in command
    assert "-NoBrowser" in command


def test_without_project_root_no_command() -> None:
    assert backend_start_command(None) is None


def test_without_scripts_no_command(tmp_path: Path) -> None:
    (tmp_path / "docker-compose.yml").write_text("services: {}\n", encoding="utf-8")
    assert backend_start_command(tmp_path, windows=False) is None
    assert backend_start_command(tmp_path, windows=True) is None


def test_autostart_can_be_disabled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``SMEMO_ALLOW_BACKEND_AUTOSTART=0`` verhindert den automatischen Start."""
    root = _project(tmp_path)
    (root / "scripts" / "start.ps1").write_text("# start\n", encoding="utf-8")
    monkeypatch.setenv("SMEMO_ALLOW_BACKEND_AUTOSTART", "0")
    assert backend_start_command(root, windows=True) is None
    assert backend_start_command(root, windows=False) is None


def test_frozen_package_ignores_project_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Portable EXE: kein Projektordner -> kein ``start.ps1``-Aufruf.

    In einer gebündelten Anwendung liegt ``__file__`` im entpackten
    PyInstaller-Ordner; das aktuelle Verzeichnis darf nicht zufällig als
    Projekt gelten (sonst startet das Fenster ein Backend, das es nicht gibt).
    """
    root = _project(tmp_path)
    (root / "scripts" / "start.ps1").write_text("# start\n", encoding="utf-8")
    monkeypatch.chdir(root)
    monkeypatch.delenv("SMEMO_ROOT", raising=False)
    monkeypatch.setattr(sys, "frozen", True, raising=False)

    assert find_project_root() is None
    assert backend_start_command(find_project_root()) is None


def test_frozen_package_honours_smemo_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Wer ``SMEMO_ROOT`` setzt, will den lokalen Start auch aus der EXE."""
    root = _project(tmp_path)
    monkeypatch.setenv("SMEMO_ROOT", str(root))
    monkeypatch.setattr(sys, "frozen", True, raising=False)

    assert find_project_root() == root.resolve()


def test_python_run_still_finds_project_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _project(tmp_path)
    monkeypatch.chdir(root)
    monkeypatch.delenv("SMEMO_ROOT", raising=False)
    monkeypatch.setattr(sys, "frozen", False, raising=False)

    assert find_project_root() == root.resolve()


def test_failure_hint_explains_socket_permission() -> None:
    hint = backend_failure_hint(
        "permission denied while trying to connect to the Docker daemon socket"
    )
    assert "docker-access.sh fix" in hint


def test_failure_hint_explains_sg_terminal() -> None:
    assert "docker-access.sh fix" in backend_failure_hint("sg: cannot open terminal")


def test_failure_hint_explains_daemon() -> None:
    assert "Docker-Daemon läuft nicht" in backend_failure_hint(
        "Cannot connect to the Docker daemon at unix:///var/run/docker.sock"
    )


def test_failure_hint_ignores_removed_token_message() -> None:
    """Der gemeinsame Zugangs-Token ist weg – dazu gibt es keinen Hinweis mehr."""
    assert backend_failure_hint("Set SMEMO_API_TOKEN in the .env file (pre-secret)") == ""


def test_failure_hint_is_empty_when_unknown() -> None:
    assert backend_failure_hint("irgendwas anderes") == ""
