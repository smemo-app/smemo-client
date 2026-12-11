"""Guard: Portable Pakete (PyInstaller + GitHub Actions) bleiben baubar.

Die Pakete entstehen ohne Python-Kenntnisse des Anwenders: eine EXE bzw. ein
Ordner auf Linux. Diese Tests sichern die Stellschrauben ab, die dabei leicht
kaputtgehen (Assets, Theme-Daten, dynamisch geladene Audio-Backends).
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

CLIENT_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = CLIENT_ROOT.parent
PACKAGING = REPO_ROOT / "packaging"


def _load_build_module():
    """``packaging/build.py`` als Modul laden (kein installiertes Paket nötig)."""
    spec = importlib.util.spec_from_file_location("smemo_build", PACKAGING / "build.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_prepare_package_drops_test_data(tmp_path: Path) -> None:
    """Der Portabel-Ordner ``data`` eines Probelaufs darf nicht ins Paket."""
    module = _load_build_module()
    package = tmp_path / "SmemoAufnahme"
    (package / "data").mkdir(parents=True)
    (package / "data" / "client.log").write_text("Probelauf\n", encoding="utf-8")
    (package / "SmemoAufnahme.exe").write_bytes(b"MZ")

    module.prepare_package(
        package, name="SmemoAufnahme", version="0.5.3", onefile=False, console=False
    )

    assert not (package / "data").exists()
    assert (package / module.PORTABLE_MARKER).is_file()
    assert (package / module.README_NAME).is_file()
    assert "0.5.3" in (package / module.README_NAME).read_text(encoding="utf-8")


def test_entrypoint_starts_the_gui() -> None:
    text = (PACKAGING / "entry.py").read_text(encoding="utf-8")
    assert "from smemo_client.gui import main" in text
    assert "sys.exit(main())" in text


def test_build_script_packs_assets_theme_and_audio_hooks() -> None:
    script = (PACKAGING / "build.py").read_text(encoding="utf-8")
    assert "PyInstaller" in script
    assert "smemo_client/assets" in script  # Fenster-Logo
    assert "sv_ttk" in script and "--collect-data" in script  # Sun-Valley-Theme
    assert "smemo.ico" in script  # EXE-Symbol
    assert "portable.txt" in script  # Daten neben dem Programm
    assert "--version-file" in script  # Dateiversion in den Eigenschaften
    # soundcard (cffi) und proc-tap werden dynamisch geladen.
    assert "_cffi_backend" in script and "proctap" in script


def test_windows_helper_script_has_bom_and_builds_both_variants() -> None:
    """PowerShell 5.1 liest BOM-lose Dateien als ANSI – Umlaute brechen den Parser."""
    script = PACKAGING / "build-exe.ps1"
    raw = script.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf"), "build-exe.ps1: UTF-8-BOM fehlt"
    text = raw.decode("utf-8-sig")
    assert "build.py" in text
    assert "--onefile" in text


def test_smoke_tests_exist() -> None:
    shell = PACKAGING / "smoke-test.sh"
    assert shell.is_file()
    assert shell.read_bytes().startswith(b"#!/usr/bin/env bash")
    windows = PACKAGING / "smoke-test.ps1"
    assert windows.is_file()
    assert windows.read_bytes().startswith(b"\xef\xbb\xbf")


def test_workflow_builds_windows_and_linux() -> None:
    workflow = REPO_ROOT / ".github" / "workflows" / "client-exe.yml"
    text = workflow.read_text(encoding="utf-8")
    assert "windows-latest" in text
    assert "ubuntu-22.04" in text  # glibc: aeltere Basis = mehr Zielsysteme
    assert "packaging/build.py" in text
    assert "actions/upload-artifact" in text
    assert "contents: write" in text  # Release-Assets
    assert "refs/tags/v" in text
