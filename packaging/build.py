"""Baut die portablen Pakete des Smemo-Aufnahme-Clients (Windows/Linux).

PyInstaller bündelt Python, Tk und die Audio-Bibliotheken zu einem Programm, das
**ohne installiertes Python** läuft. Erzeugt werden je Plattform:

* **Ordner-Paket** (``--onedir``) → ZIP (Windows) bzw. ``tar.gz`` (Linux),
  schneller Start, enthält ``SmemoAufnahme(.exe)`` plus ``_internal/``.
* **Einzeldatei** (``--onefile``) → eine einzige EXE zum Draufklicken
  (entpackt sich beim Start nach ``%TEMP%``, Start dadurch langsamer).

Beide Pakete sind portabel: ``portable.txt`` neben dem Programm sorgt dafür,
dass Einstellungen, Aufnahmen und Protokoll im Ordner ``data`` **neben** der
Anwendung liegen (siehe ``smemo_client/settings.py``).

Aufruf im Build-venv (Details: ``packaging/README.md``):

    python packaging/build.py                  # Ordner-Paket + Archiv
    python packaging/build.py --onefile        # Einzeldatei-EXE + ZIP
    python packaging/build.py --console        # Variante mit Konsole (Diagnose)
    python packaging/build.py --no-archive     # nur nach dist/ bauen
"""

from __future__ import annotations

import argparse
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

PACKAGING_ROOT = Path(__file__).resolve().parent
REPO_ROOT = PACKAGING_ROOT.parent
CLIENT_ROOT = REPO_ROOT / "client"
ASSETS = CLIENT_ROOT / "smemo_client" / "assets"
ENTRY = PACKAGING_ROOT / "entry.py"
DEFAULT_DIST = REPO_ROOT / "dist"
DEFAULT_WORK = REPO_ROOT / ".pyinstaller"

APP_NAME = "SmemoAufnahme"
#: Markierungsdatei für den Portabel-Modus (Daten neben dem Programm).
PORTABLE_MARKER = "portable.txt"
#: Beidokument im Paket (Start, Einrichtung, Daten, Deinstallation).
README_NAME = "LIESMICH.txt"

#: Werden dynamisch importiert bzw. von cffi/native Extensions gebraucht.
HIDDEN_IMPORTS = ("_cffi_backend",)
WINDOWS_HIDDEN_IMPORTS = ("proctap",)
#: Nicht mitbündeln: im Client nicht genutzt, kostet nur Platz/Startzeit.
EXCLUDED_MODULES = ("scipy", "pytest", "_pytest", "tkinter.test", "test")

WINDOWS = sys.platform.startswith("win")
MACOS = sys.platform == "darwin"


def read_client_version() -> str:
    """Version aus ``smemo_client/__init__.py`` lesen (ohne Installation)."""
    init = CLIENT_ROOT / "smemo_client" / "__init__.py"
    try:
        text = init.read_text(encoding="utf-8")
    except OSError:
        return "0.0.0"
    match = re.search(r'__version__\s*=\s*"([^"]+)"', text)
    return match.group(1) if match else "0.0.0"


def platform_tag() -> str:
    """Kurzname der Zielplattform für Dateinamen (z. B. ``windows-x64``)."""
    machine = platform.machine().lower()
    if machine in {"amd64", "x86_64", "x64"}:
        machine = "x64"
    elif machine in {"arm64", "aarch64"}:
        machine = "arm64"
    if WINDOWS:
        system = "windows"
    elif MACOS:
        system = "macos"
    else:
        system = "linux"
    return f"{system}-{machine}"


def executable_name(name: str) -> str:
    """Dateiname des Programms auf dieser Plattform."""
    return f"{name}.exe" if WINDOWS else name


def write_windows_version_file(version: str, target: Path) -> Path:
    """Versionsinformationen für die EXE (Eigenschaften → Details)."""
    numbers = [int(part) for part in re.findall(r"\d+", version)[:4]]
    numbers += [0] * (4 - len(numbers))
    quad = ", ".join(str(part) for part in numbers)
    target.write_text(
        f"""\
VSVersionInfo(
  ffi=FixedFileInfo(
    filevers=({quad}),
    prodvers=({quad}),
    mask=0x3f,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0)
  ),
  kids=[
    StringFileInfo([
      StringTable(
        '040704b0',
        [StringStruct('CompanyName', 'Smemo'),
         StringStruct('FileDescription', 'Smemo Aufnahme'),
         StringStruct('FileVersion', '{version}'),
         StringStruct('InternalName', '{APP_NAME}'),
         StringStruct('OriginalFilename', '{APP_NAME}.exe'),
         StringStruct('ProductName', 'Smemo Aufnahme'),
         StringStruct('ProductVersion', '{version}')])
    ]),
    VarFileInfo([VarStruct('Translation', [1031, 1200])])
  ]
)
""",
        encoding="utf-8",
    )
    return target


def readme_text(version: str, *, name: str, onefile: bool, console: bool) -> str:
    """Kurzanleitung (LIESMICH.txt) für das Paket."""
    program = executable_name(name)
    lines = [f"Smemo Aufnahme {version}", "=" * (len(f"Smemo Aufnahme {version}")), ""]
    lines += ["Start", "-----"]
    if onefile:
        lines += [
            f"Doppelklick auf {program}. Die Datei entpackt sich beim Start kurz",
            "und öffnet das Aufnahmefenster.",
        ]
    elif WINDOWS:
        lines += [
            f"Im Ordner \"{name}\": Doppelklick auf {program}.",
            "Der Ordner _internal daneben gehört dazu – bitte nicht verschieben.",
        ]
    else:
        lines += [f"Im Ordner \"{name}\": ./{program}", "(oder Doppelklick im Dateimanager)"]
    lines += [
        "",
        "Erster Start",
        "------------",
        "Server-Adresse eintragen (z. B. http://192.168.1.20:8080) und den",
        "Zugangs-Token – er steht auf dem Server in der .env als SMEMO_API_TOKEN.",
        "Optional: Benutzername + Passwort, wenn Aufnahmen einem Konto zugeordnet",
        "werden sollen (das Passwort wird nicht gespeichert).",
        "",
        "Daten (portabel)",
        "----------------",
        "Einstellungen, Aufnahmen und Protokoll liegen im Ordner \"data\" neben dem",
        "Programm – es wird nichts im System installiert:",
        "",
        "  data/recorder.json   Serveradresse und Zugang",
        "  data/recordings/     lokale Sicherungskopien der Aufnahmen",
        "  data/client.log      Protokoll (bei Startproblemen)",
        "",
        "Der Ordner darf verschoben oder auf einen USB-Stick kopiert werden. Ist er",
        "nicht beschreibbar (z. B. unter Programme), nutzt das Programm automatisch",
        "%APPDATA%\\Smemo (Linux: ~/.config/smemo).",
        "",
        "Aktualisieren / Entfernen",
        "-------------------------",
        "Neues Paket darüber entpacken und den Ordner \"data\" behalten. Entfernen:",
        "Programm schließen und den Programmordner löschen (keine Registry-Einträge,",
        "kein Dienst, kein Startmenü-Eintrag).",
    ]
    if not WINDOWS:
        lines += [
            "",
            "Linux",
            "-----",
            "Systemaudio (Loopback) braucht PulseAudio bzw. PipeWire mit",
            "PulseAudio-Kompatibilität (Paket libpulse0 ist meist schon vorhanden).",
        ]
    if WINDOWS:
        lines += [
            "",
            "Windows-Hinweis",
            "---------------",
            "Die Datei ist nicht signiert. Windows zeigt beim ersten Start",
            "möglicherweise eine SmartScreen-Warnung: \"Weitere Informationen\" →",
            "\"Trotzdem ausführen\".",
        ]
    if console:
        lines += [
            "",
            "Diagnose",
            "--------",
            "Diese Variante öffnet zusätzlich ein Konsolenfenster und zeigt Fehler",
            "direkt an.",
        ]
    return "\n".join(lines) + "\n"


def pyinstaller_command(
    *,
    name: str,
    onefile: bool,
    console: bool,
    clean: bool,
    dist: Path,
    work: Path,
    version: str,
) -> list[str]:
    """PyInstaller-Aufruf für das aktuelle Betriebssystem zusammenbauen."""
    command = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--name",
        name,
        "--distpath",
        str(dist),
        "--workpath",
        str(work),
        "--specpath",
        str(work),
        # Paket direkt aus dem Quellordner (kein installiertes smemo-client nötig).
        "--paths",
        str(CLIENT_ROOT),
        # Das Fenster liest smemo_client/assets/logo.png.
        "--add-data",
        f"{ASSETS}{os.pathsep}smemo_client/assets",
        # Sun-Valley-Theme bringt Tcl-/JSON-Dateien mit.
        "--collect-data",
        "sv_ttk",
    ]
    if clean:
        command.append("--clean")
    for module in HIDDEN_IMPORTS:
        command += ["--hidden-import", module]
    if WINDOWS:
        for module in WINDOWS_HIDDEN_IMPORTS:
            command += ["--hidden-import", module]
    for module in EXCLUDED_MODULES:
        command += ["--exclude-module", module]
    command.append("--onefile" if onefile else "--onedir")
    if console:
        command.append("--console")
    elif WINDOWS or MACOS:
        # Ohne --windowed wäre die EXE eine Konsolenanwendung (schwarzes Fenster).
        command.append("--windowed")
    if WINDOWS:
        icon = ASSETS / "smemo.ico"
        if icon.is_file():
            command += ["--icon", str(icon)]
        command += [
            "--version-file",
            str(write_windows_version_file(version, work / "version_info.txt")),
        ]
    command.append(str(ENTRY))
    return command


def run_pyinstaller(command: list[str]) -> None:
    """PyInstaller ausführen und Fehler klar melden."""
    print("+ " + " ".join(command), flush=True)
    result = subprocess.run(command, cwd=str(REPO_ROOT), check=False)
    if result.returncode != 0:
        raise SystemExit(f"PyInstaller fehlgeschlagen (Rückgabecode {result.returncode}).")


def make_zip(folder: Path, target: Path, *, arc_root: str) -> Path:
    """Ordner als ZIP schreiben (Einträge unter ``arc_root/``)."""
    target.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for path in sorted(folder.rglob("*")):
            if path.is_file():
                archive.write(path, arcname=str(Path(arc_root) / path.relative_to(folder)))
    return target


def make_tar(folder: Path, target: Path, *, arc_root: str) -> Path:
    """Ordner als ``.tar.gz`` schreiben (Dateirechte bleiben erhalten)."""
    target.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(target, "w:gz") as archive:
        archive.add(folder, arcname=arc_root)
    return target


def prepare_package(
    binary: Path, *, name: str, version: str, onefile: bool, console: bool
) -> Path:
    """Portabel-Marker und Kurzanleitung neben das Programm legen."""
    if onefile:
        package_dir = binary.parent / f"{name}-einzeldatei"
        if package_dir.exists():
            shutil.rmtree(package_dir)
        package_dir.mkdir(parents=True)
        shutil.copy2(binary, package_dir / binary.name)
    else:
        package_dir = binary
    # Reste eines Probelaufs (Portabel-Modus legt data/ an) gehören nicht ins Paket.
    leftover = package_dir / "data"
    if leftover.is_dir():
        shutil.rmtree(leftover)
    newline = "\r\n" if WINDOWS else "\n"
    (package_dir / PORTABLE_MARKER).write_text(
        "Dieses Paket ist portabel: Einstellungen, Aufnahmen und Protokoll liegen\n"
        "im Ordner data neben dem Programm.\n",
        encoding="utf-8",
        newline=newline,
    )
    (package_dir / README_NAME).write_text(
        readme_text(version, name=name, onefile=onefile, console=console),
        encoding="utf-8",
        newline=newline,
    )
    return package_dir


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Baut die portablen Pakete des Smemo-Aufnahme-Clients.",
    )
    parser.add_argument(
        "--onefile", action="store_true", help="eine einzelne EXE statt Ordner-Paket"
    )
    parser.add_argument(
        "--console", action="store_true", help="Konsolenfenster anzeigen (Diagnose)"
    )
    parser.add_argument("--suffix", default="", help="Zusatz im Dateinamen, z. B. -Diagnose")
    parser.add_argument("--no-archive", action="store_true", help="kein ZIP/tar.gz erzeugen")
    parser.add_argument(
        "--no-clean", action="store_true", help="PyInstaller-Zwischendateien behalten"
    )
    parser.add_argument("--dist", default=str(DEFAULT_DIST), help="Zielordner (Standard: dist)")
    parser.add_argument(
        "--work", default=str(DEFAULT_WORK), help="Arbeitsordner (Standard: .pyinstaller)"
    )
    options = parser.parse_args(argv)

    if not ENTRY.is_file():
        parser.error(f"Einstiegspunkt fehlt: {ENTRY}")
    try:
        import PyInstaller  # noqa: F401
    except ImportError:
        print(
            "PyInstaller fehlt. Installieren mit: python -m pip install pyinstaller",
            file=sys.stderr,
        )
        return 2

    dist = Path(options.dist).resolve()
    work = Path(options.work).resolve()
    dist.mkdir(parents=True, exist_ok=True)
    work.mkdir(parents=True, exist_ok=True)

    version = read_client_version()
    name = APP_NAME + ("-Diagnose" if options.console else "")
    print(f"Smemo Aufnahme {version} – {name} ({platform_tag()})", flush=True)

    run_pyinstaller(
        pyinstaller_command(
            name=name,
            onefile=options.onefile,
            console=options.console,
            clean=not options.no_clean,
            dist=dist,
            work=work,
            version=version,
        )
    )

    if options.onefile:
        # Einzeldatei: dist\SmemoAufnahme.exe
        binary = dist / executable_name(name)
        if not binary.is_file():
            raise SystemExit(f"Erwartete Datei fehlt: {binary}")
    else:
        # Ordner-Paket: dist\SmemoAufnahme\SmemoAufnahme.exe (+ _internal\)
        binary = dist / name
        if not (binary / executable_name(name)).is_file():
            raise SystemExit(f"Erwarteter Ordner fehlt: {binary}")

    package_dir = prepare_package(
        binary,
        name=name,
        version=version,
        onefile=options.onefile,
        console=options.console,
    )

    artifacts = [package_dir]
    if not options.no_archive:
        suffix = re.sub(r"[^A-Za-z0-9]+", "", options.suffix.strip())
        parts = [APP_NAME, platform_tag()]
        if options.onefile:
            parts.append("einzeldatei")
        if suffix and suffix.lower() != "einzeldatei":
            parts.append(suffix.lower())
        stem = "-".join(parts)
        if WINDOWS:
            artifacts.append(make_zip(package_dir, dist / f"{stem}.zip", arc_root=name))
        else:
            artifacts.append(make_tar(package_dir, dist / f"{stem}.tar.gz", arc_root=name))

    print("", flush=True)
    print("Fertig:", flush=True)
    for artifact in artifacts:
        if artifact.is_file():
            size = artifact.stat().st_size
        else:
            size = sum(path.stat().st_size for path in artifact.rglob("*") if path.is_file())
        print(f"  {artifact}  ({size / (1024 * 1024):.1f} MB)", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())



