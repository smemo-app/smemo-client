"""Einfach-Modus (EZ) für die Aufnahme-GUI.

Zielgruppe: Anwender, die **nicht** Geräte, Spuren oder Optionen einstellen wollen.
Sie entscheiden nur noch *ob* aufgenommen wird:

* **Mikrofon (Standardgerät)** – an oder „stumm" (= nicht aufnehmen)
* **Systemton (Standardausgang)** – an oder „stumm"
* **Start / Stopp**

Die Geräte werden automatisch über die Systemvorgabe aufgelöst
(``soundcard.default_microphone()`` / ``default_speaker()``). Der Standardausgang
wird bewusst **nicht** als feste ID gespeichert (``id=None`` = „Systemvorgabe"):
so gilt nach einem Wechsel der Windows-Ausgabe automatisch das neue Gerät, ohne
Neustart der App. Zusätzlich liest die GUI die Vorgaben vor jedem Start und über
„Geräte prüfen" neu ein.

Alles hier ist ohne Audio-Hardware testbar (Geräteabfrage injizierbar).
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

EASY_MODE_ENV = "SMEMO_GUI_EASY"
PREFERENCES_NAME = "gui-preferences.json"
DEFAULT_MIC_LABEL = "Standard-Mikrofon"
DEFAULT_SYSTEM_LABEL = "Systemton (Standardausgang)"


@dataclass(frozen=True, slots=True)
class DeviceChoice:
    """Ein automatisch gewähltes Gerät (``id=None`` = Systemvorgabe)."""

    name: str
    id: str | None = None
    role: str = "default"

    @property
    def is_default(self) -> bool:
        return self.id is None

    @property
    def label(self) -> str:
        return self.name or self.role


@dataclass(frozen=True, slots=True)
class EasyDefaults:
    """Ergebnis der automatischen Gerätewahl."""

    microphone: DeviceChoice | None = None
    outputs: tuple[DeviceChoice, ...] = ()
    notes: tuple[str, ...] = field(default=())

    @property
    def system(self) -> DeviceChoice | None:
        return self.outputs[0] if self.outputs else None

    @property
    def system_label(self) -> str:
        choice = self.system
        return (choice.name if choice and choice.name else "") or DEFAULT_SYSTEM_LABEL

    @property
    def mic_label(self) -> str:
        if self.microphone is None or not self.microphone.name:
            return DEFAULT_MIC_LABEL
        return self.microphone.name


@dataclass(frozen=True, slots=True)
class EasySelection:
    """Was im Einfach-Modus tatsächlich aufgenommen wird."""

    mic_devices: tuple[str | None, ...] = ()
    system_devices: tuple[str | None, ...] = ()

    @property
    def source(self) -> str:
        """``split`` (beides), ``mic``, ``system`` oder ``""`` (nichts)."""
        if self.mic_devices and self.system_devices:
            return "split"
        if self.mic_devices:
            return "mic"
        if self.system_devices:
            return "system"
        return ""

    @property
    def empty(self) -> bool:
        return not self.source


def easy_mode_enabled(preferences: dict[str, Any] | None = None) -> bool:
    """Einfach-Modus aktiv? Standard **an**, per ENV/Einstellung abschaltbar."""
    override = (os.environ.get(EASY_MODE_ENV) or "").strip().lower()
    if override in {"0", "false", "no", "off", "nein"}:
        return False
    if override in {"1", "true", "yes", "on", "ja"}:
        return True
    if preferences and "easy_mode" in preferences:
        return bool(preferences["easy_mode"])
    return True


def _soundcard_defaults() -> tuple[str | None, str | None]:
    """(Mikrofonname, Lautsprechername) der Systemvorgaben – oder ``(None, None)``."""
    try:
        import soundcard as sc
    except Exception:  # noqa: BLE001 - ohne soundcard bleibt es bei der Systemvorgabe
        return None, None
    microphone = speaker = None
    try:
        microphone = str(sc.default_microphone().name)
    except Exception:  # noqa: BLE001
        microphone = None
    try:
        speaker = str(sc.default_speaker().name)
    except Exception:  # noqa: BLE001
        speaker = None
    return microphone, speaker


def resolve_defaults(
    *, defaults: Callable[[], tuple[str | None, str | None]] | None = None
) -> EasyDefaults:
    """Standard-Mikrofon und Standard-Ausgang ermitteln.

    ``defaults`` liefert ``(Mikrofonname, Lautsprechername)`` (Standard:
    :func:`_soundcard_defaults`) – damit ist die Auswahl ohne Hardware testbar.
    """
    mic_name, speaker_name = (defaults or _soundcard_defaults)()
    notes: list[str] = []
    if not speaker_name:
        notes.append(
            "Kein Standardausgang gemeldet – die Aufnahme nutzt die Systemvorgabe."
        )
    if not mic_name:
        notes.append("Kein Standard-Mikrofon gemeldet – die Systemvorgabe wird genutzt.")
    return EasyDefaults(
        microphone=DeviceChoice(mic_name or DEFAULT_MIC_LABEL, None, "microphone"),
        # id=None: beim Öffnen wird die Systemvorgabe erneut aufgelöst (immer aktuell).
        outputs=(DeviceChoice(speaker_name or DEFAULT_SYSTEM_LABEL, None, "default"),),
        notes=tuple(notes),
    )


def build_selection(
    defaults: EasyDefaults, *, mic_muted: bool = False, system_muted: bool = False
) -> EasySelection:
    """Aufnahme-Auswahl bauen: stumme Quellen werden weggelassen."""
    mic_devices: tuple[str | None, ...] = ()
    if not mic_muted and defaults.microphone is not None:
        mic_devices = (defaults.microphone.id,)
    system_devices: tuple[str | None, ...] = ()
    if not system_muted and defaults.outputs:
        system_devices = (defaults.outputs[0].id,)
    return EasySelection(mic_devices=mic_devices, system_devices=system_devices)


def preferences_path(project_root: Path | str | None = None) -> Path:
    """Ablage der GUI-Einstellungen (Einfach-Modus, stumm-Schalter)."""
    base = Path(project_root) if project_root is not None else Path.cwd()
    return base / PREFERENCES_NAME


def load_preferences(path: Path) -> dict[str, Any]:
    """Einstellungen lesen; kaputte/fehlende Datei = leere Einstellungen."""
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    return payload if isinstance(payload, dict) else {}


def save_preferences(path: Path, values: dict[str, Any]) -> None:
    """Einstellungen schreiben (Fehler dürfen die Oberfläche nicht stören)."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(values, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
    except OSError:
        pass


__all__ = [
    "DEFAULT_MIC_LABEL",
    "DEFAULT_SYSTEM_LABEL",
    "DeviceChoice",
    "EASY_MODE_ENV",
    "EasyDefaults",
    "EasySelection",
    "PREFERENCES_NAME",
    "build_selection",
    "easy_mode_enabled",
    "load_preferences",
    "preferences_path",
    "resolve_defaults",
    "save_preferences",
]
