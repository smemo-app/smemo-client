"""CA-Vertrauen für den Aufnahme-Client hinterlegen (Kombi-Bundle).

Server mit **öffentlichem** Zertifikat (Let's Encrypt, Firmen-CA) brauchen nichts:
der Client nutzt den System-Store bzw. ``certifi``. Nur bei einer **eigenen**
Smemo-CA (z. B. ``https://smemo.local:8443``) muss die CA zusätzlich bekannt sein –
entweder im System-Zertifikatsspeicher (wie beim Browser) oder über eine CA-Datei.

:func:`install_ca` legt dafür ein Kombi-Bundle an – die öffentlichen Wurzeln aus
``certifi`` **plus** die Smemo-CA – und trägt es in ``recorder.json`` ein
(``ca_bundle``). So bleiben öffentliche Zertifikate weiterhin gültig.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from .settings import config_path, default_config_dir, load_config, save_config

BUNDLE_NAME = "ca-bundle.pem"
PEM_HEADER = "-----BEGIN CERTIFICATE-----"


class TrustError(RuntimeError):
    """CA-Datei fehlt oder enthält kein PEM-Zertifikat."""


def bundle_path(base_dir: Path | None = None) -> Path:
    """Ablage des Kombi-Bundles (Standard: Benutzerprofil, neben ``recorder.json``)."""
    return Path(base_dir) / BUNDLE_NAME if base_dir else default_config_dir() / BUNDLE_NAME


def read_ca(ca_file: Path) -> str:
    """CA-Datei lesen und grob prüfen (PEM)."""
    path = Path(ca_file).expanduser()
    if not path.is_file():
        raise TrustError(f"CA-Datei nicht gefunden: {path}")
    text = path.read_text(encoding="utf-8", errors="replace")
    if PEM_HEADER not in text:
        raise TrustError(
            f"{path} enthält kein PEM-Zertifikat (erwartet eine Datei mit "
            f"{PEM_HEADER})."
        )
    return text


def certifi_bundle() -> str:
    """Inhalt der Standard-Wurzeln (leer, wenn ``certifi`` fehlt)."""
    try:
        import certifi
    except ImportError:  # pragma: no cover - certifi kommt mit httpx
        return ""
    try:
        return Path(certifi.where()).read_text(encoding="utf-8", errors="replace")
    except OSError:  # pragma: no cover - defekte Installation
        return ""


def build_bundle(ca_file: Path, target: Path | None = None) -> Path:
    """Kombi-Bundle schreiben: öffentliche Wurzeln + ``ca_file``."""
    content = read_ca(ca_file)
    path = Path(target) if target else bundle_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    parts = [part.rstrip("\n") for part in (certifi_bundle(), content) if part.strip()]
    path.write_text("\n".join(parts) + "\n", encoding="utf-8")
    return path


def install_ca(
    ca_file: Path,
    config_file: Path | None = None,
    target: Path | None = None,
) -> tuple[Path, Path]:
    """Bundle bauen und in der Konfiguration eintragen.

    Rückgabe: ``(bundle, config_file)``.
    """
    config = Path(config_file) if config_file else config_path()
    bundle = build_bundle(ca_file, target)
    current = load_config(config)
    save_config(replace(current, ca_bundle=str(bundle), source="file"), config)
    return bundle, config


def clear_ca(config_file: Path | None = None) -> Path:
    """Eintrag ``ca_bundle`` entfernen (zurück zu System-Store bzw. ``certifi``)."""
    config = Path(config_file) if config_file else config_path()
    save_config(replace(load_config(config), ca_bundle=""), config)
    return config


__all__ = [
    "BUNDLE_NAME",
    "TrustError",
    "build_bundle",
    "bundle_path",
    "certifi_bundle",
    "clear_ca",
    "install_ca",
    "read_ca",
]
