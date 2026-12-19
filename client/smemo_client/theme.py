"""Design-Einstellung (hell/dunkel) mit Systemerkennung.

Die Einstellung ist ein Code: ``system`` (dem Betriebssystem folgen), ``light``
oder ``dark``. :func:`resolve_theme` liefert daraus das tatsächliche Design.
Die Umgebungsvariable ``SMEMO_GUI_THEME`` (Launcher/Debug) hat weiterhin
Vorrang – so lässt sich das Design beim Start erzwingen.
"""

from __future__ import annotations

import os
import subprocess
import sys
from typing import Any

from .i18n import tr

#: Auswahl in den Einstellungen: (Code, deutscher Klartext).
THEMES: tuple[tuple[str, str], ...] = (
    ("system", "System"),
    ("light", "Hell"),
    ("dark", "Dunkel"),
)
THEME_CODES = tuple(code for code, _label in THEMES)
THEME_LABELS = {code: label for code, label in THEMES}
ENV_THEME = "SMEMO_GUI_THEME"


def normalize_theme(value: Any) -> str:
    """Beliebigen Wert auf einen bekannten Design-Code abbilden."""
    code = str(value or "").strip().lower()
    return code if code in THEME_CODES else "system"


def theme_label(code: str) -> str:
    return tr(THEME_LABELS.get(normalize_theme(code), "System"))


def theme_labels() -> tuple[str, ...]:
    """Beschriftungen in Reihenfolge von :data:`THEME_CODES` (übersetzt)."""
    return tuple(theme_label(code) for code in THEME_CODES)


def system_theme() -> str:
    """Vom Betriebssystem gemeldetes Design (``light``/``dark``); sonst ``light``."""
    if sys.platform == "win32":
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
            ) as key:
                value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
            return "light" if int(value) else "dark"
        except Exception:  # noqa: BLE001 - Registry/Umgebung kann fehlen
            return "light"
    if sys.platform == "darwin":
        try:
            result = subprocess.run(
                ["defaults", "read", "-g", "AppleInterfaceStyle"],
                capture_output=True,
                text=True,
                timeout=2.0,
                check=False,
            )
            if "dark" in (result.stdout or "").strip().lower():
                return "dark"
        except Exception:  # noqa: BLE001 - `defaults` kann fehlen
            pass
        return "light"
    # Linux/andere: GTK-Farbschema abfragen, sonst hell.
    try:
        result = subprocess.run(
            ["gsettings", "get", "org.gnome.desktop.interface", "color-scheme"],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
        if "dark" in (result.stdout or "").strip().lower():
            return "dark"
    except Exception:  # noqa: BLE001 - gsettings kann fehlen
        pass
    return "light"


def resolve_theme(preference: Any) -> str:
    """Tatsächliches Design: Umgebung > Einstellung > System."""
    env = (os.environ.get(ENV_THEME) or "").strip().lower()
    if env in {"light", "dark"}:
        return env
    code = normalize_theme(preference)
    if code == "system":
        return system_theme()
    return code


__all__ = [
    "ENV_THEME",
    "THEMES",
    "THEME_CODES",
    "THEME_LABELS",
    "normalize_theme",
    "resolve_theme",
    "system_theme",
    "theme_label",
    "theme_labels",
]
