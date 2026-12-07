"""Guard: Installer und Einstiegspunkt des eigenständigen Programms bleiben synchron."""

from __future__ import annotations

import sys
from pathlib import Path

CLIENT_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = CLIENT_ROOT.parent
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))


def test_pyproject_declares_gui_entrypoint() -> None:
    pyproject = (CLIENT_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert "[project.gui-scripts]" in pyproject
    assert 'smemo-recorder = "smemo_client.gui:main"' in pyproject


def test_windows_installer_uses_entrypoint() -> None:
    script = (REPO_ROOT / "installer" / "install.ps1").read_text(encoding="utf-8")
    assert "$env:LOCALAPPDATA" in script
    assert "smemo-recorder.exe" in script
    assert "Smemo Aufnahme.lnk" in script
    assert "-m venv" in script


def test_windows_installer_validates_python() -> None:
    """`py`/`python` im PATH können Platzhalter sein (py-Launcher, Store-Alias)."""
    script = (REPO_ROOT / "installer" / "install.ps1").read_text(encoding="utf-8")
    assert "Test-PythonCandidate" in script
    assert "sys.version_info" in script
    assert "-CheckOnly" in script
    # Ein `Get-Command` allein darf nicht mehr entscheiden.
    assert "Get-Command $candidate" not in script


def test_powershell_scripts_have_utf8_bom() -> None:
    """PowerShell 5.1 liest BOM-lose Dateien als ANSI – Umlaute brechen den Parser."""
    for name in ("install.ps1", "uninstall.ps1"):
        raw = (REPO_ROOT / "installer" / name).read_bytes()
        assert raw.startswith(b"\xef\xbb\xbf"), f"{name}: UTF-8-BOM fehlt"


def test_unix_installer_uses_entrypoint() -> None:
    script = (REPO_ROOT / "installer" / "install.sh").read_text(encoding="utf-8")
    assert "venv" in script
    assert "smemo-recorder" in script
    assert "pyproject.toml" in script


def test_unix_installer_validates_python() -> None:
    raw = (REPO_ROOT / "installer" / "install.sh").read_bytes()
    assert raw.startswith(b"#!")  # kein BOM – sonst startet der Shebang nicht
    script = raw.decode("utf-8")
    assert "find_python" in script
    assert "sys.version_info" in script


def test_installer_docs_and_uninstall_exist() -> None:
    installer = REPO_ROOT / "installer"
    assert (installer / "README.md").is_file()
    assert (installer / "uninstall.ps1").is_file()
    assert (installer / "uninstall.sh").is_file()


def test_logo_assets_exist() -> None:
    """Fenster-Symbol (PNG) und Verknüpfungs-Symbol (ICO) müssen mitgeliefert werden."""
    assets = CLIENT_ROOT / "smemo_client" / "assets"
    png = assets / "logo.png"
    ico = assets / "smemo.ico"
    assert png.is_file() and png.stat().st_size > 1000
    assert ico.is_file()
    raw = ico.read_bytes()
    assert raw[:4] == b"\x00\x00\x01\x00"  # ICONDIR, Typ 1 = Icon
    count = int.from_bytes(raw[4:6], "little")
    assert count >= 4  # mehrere Größen für Taskleiste/Explorer
    assert (REPO_ROOT / "scripts" / "make_icons.ps1").is_file()


def test_pyproject_ships_assets() -> None:
    pyproject = (CLIENT_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert "[tool.setuptools.package-data]" in pyproject
    assert "assets/*.png" in pyproject and "assets/*.ico" in pyproject


def test_windows_installer_sets_logo() -> None:
    script = (REPO_ROOT / "installer" / "install.ps1").read_text(encoding="utf-8")
    assert "smemo.ico" in script
    assert "IconLocation" in script
