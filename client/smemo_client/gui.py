"""Grafische Oberfläche für Smemo-Aufnahmen (Tkinter).

Modernes Fenster (Sun-Valley-Theme, falls installiert) mit Auswahl von Mikrofon,
Ausgängen (Loopback) und Programmen (Prozess-Audio unter Windows), Live-Pegeln je
Quelle sowie Start/Pause/Stopp. Aufruf über ``gui.cmd``/``gui.ps1`` oder
``python -m smemo_client gui``.
"""

from __future__ import annotations

import os
import queue
import subprocess
import sys
import threading
import time
import traceback
import webbrowser
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Callable

import tkinter as tk
from tkinter import messagebox, ttk

from . import diagnostics
from .api import SmemoApiClient
from .apps import app_capture_available, list_apps
from .capture import create_backend, describe_backends
from .easymode import (
    EasyDefaults,
    EasySelection,
    build_selection,
    easy_mode_enabled,
    load_preferences,
    preferences_path,
    resolve_defaults,
    save_preferences,
)
from .levels import (
    LevelMonitor,
    MeterSource,
    app_key,
    mic_key,
    rms_to_db,
    rms_to_percent,
    system_key,
)
from .applock import load_lock_settings
from .i18n import (
    get_language,
    set_language,
    tr,
)
from .lockdialog import UnlockDialog
from .onboarding import RecorderSetupDialog
from .recorder import Recorder, RecordOptions
from .settings import (
    RecorderConfig,
    config_path,
    default_config_dir,
    is_frozen,
    needs_setup,
    recordings_dir,
    resolve_config,
)
from .theme import (
    normalize_theme,
    resolve_theme,
)

POLL_MS = 100
PREVIEW_DELAY_MS = 350
#: Zeitlimit für den lokalen Backend-Start (erster Image-Build braucht Zeit).
BACKEND_START_TIMEOUT = 900.0
LANGUAGES: tuple[tuple[str, str], ...] = (
    ("automatisch erkennen", ""),
    ("Deutsch", "de"),
    ("Schweizerdeutsch (Mundart)", "gsw"),
    ("Englisch", "en"),
    ("Französisch", "fr"),
    ("Italienisch", "it"),
    ("Spanisch", "es"),
    ("Portugiesisch", "pt"),
    ("Niederländisch", "nl"),
    ("Polnisch", "pl"),
    ("Türkisch", "tr"),
    ("Russisch", "ru"),
    ("Ukrainisch", "uk"),
    ("Chinesisch", "zh"),
)
LANGUAGE_LABELS = tuple(label for label, _code in LANGUAGES)
LANGUAGE_CODES = {label: code for label, code in LANGUAGES}
MIC_DEFAULT_LABEL = "Standard-Mikrofon (automatisch)"
SYSTEM_DEFAULT_LABEL = "Standard-Ausgang (Loopback, automatisch)"
KIND_COLORS = {"mic": "#8b5cf6", "system": "#0ea5e9", "app": "#f59e0b"}
KIND_LABELS = {"mic": "MIKROFON", "system": "AUSGANG", "app": "PROGRAMM"}


def find_project_root() -> Path | None:
    """Projektordner finden (enthält ``start.ps1`` oder ``docker-compose.yml``).

    ``None`` = eigenständiger Betrieb ohne Projektordner (installierte App).
    In einem **portablen Paket** (gebündelte EXE) gibt es kein Projekt: dort
    zählt nur ``SMEMO_ROOT``. Sonst würde das aktuelle Verzeichnis greifen und
    das Fenster versuchen, ein ``start.ps1`` zu starten.
    """
    candidates: list[Path] = []
    env_root = os.environ.get("SMEMO_ROOT", "").strip()
    if env_root:
        candidates.append(Path(env_root))
    if not is_frozen():
        candidates.append(Path.cwd())
        candidates.extend(Path(__file__).resolve().parents)
    for candidate in candidates:
        try:
            resolved = candidate.resolve()
        except OSError:
            continue
        if (
            (resolved / "docker-compose.yml").is_file()
            or (resolved / "scripts" / "start.ps1").is_file()
            or (resolved / "start.ps1").is_file()
        ):
            return resolved
    return None


def _env_flag(name: str, default: bool) -> bool:
    """Einfache ``1/0``-Umgebungsvariable (leer = ``default``)."""
    value = (os.environ.get(name) or "").strip().lower()
    if not value:
        return default
    return value not in {"0", "false", "nein", "no", "off"}


def backend_start_command(
    project_root: Path | None, *, windows: bool | None = None
) -> list[str] | None:
    """Befehl, der das lokale Backend startet – je nach Plattform/Projektordner.

    * **Linux/macOS** im Projektordner: ``docker-access.sh run compose up -d``
      (dasselbe Skript wie Launcher/Vorinstallation; regelt die Gruppe „docker“).
    * **Windows** im Projektordner: ``start.ps1 -NoBrowser``.
    * ``None`` = kein lokaler Start möglich (installierte App ohne Projektordner).

    Abschaltbar mit ``SMEMO_ALLOW_BACKEND_AUTOSTART=0`` – sinnvoll, wenn
    ``SMEMO_ROOT`` auf einen fremden/unsicheren Ordner zeigen könnte.
    """
    if project_root is None:
        return None
    if not _env_flag("SMEMO_ALLOW_BACKEND_AUTOSTART", True):
        return None
    root = Path(project_root)
    is_windows = sys.platform.startswith("win") if windows is None else windows
    access = root / "scripts" / "docker-access.sh"
    if not is_windows and access.is_file():
        return ["bash", str(access), "run", "compose", "up", "-d"]
    for candidate in (root / "scripts" / "start.ps1", root / "start.ps1"):
        if candidate.is_file():
            return [
                "powershell",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(candidate),
                "-NoBrowser",
            ]
    return None


def backend_failure_hint(output: str) -> str:
    """Aus einer Fehlerausgabe einen konkreten nächsten Schritt machen."""
    text = (output or "").lower()
    if "permission denied" in text or "access is denied" in text:
        return "kein Zugriff auf den Docker-Socket – sudo ./scripts/docker-access.sh fix"
    if "cannot open terminal" in text or "no tty" in text:
        return (
            "Gruppe „docker“ greift nur in einer Anmeldung – "
            "sudo ./scripts/docker-access.sh fix"
        )
    if "cannot connect" in text or "daemon running" in text:
        return "Docker-Daemon läuft nicht – Docker Desktop bzw. sudo systemctl start docker"
    if "no space left" in text:
        return "kein Speicherplatz mehr auf dem Datenträger"
    return ""


def read_env_file(path: Path) -> dict[str, str]:
    """Einfache ``KEY=WERT``-Datei lesen (wie ``record.ps1``).

    ``utf-8-sig`` toleriert ein BOM (z. B. nach Bearbeitung in Notepad).
    """
    settings: dict[str, str] = {}
    if not path.is_file():
        return settings
    for line in path.read_text(encoding="utf-8-sig", errors="ignore").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        settings[key.strip()] = value.strip()
    return settings


def format_duration(seconds: float) -> str:
    total = max(0, int(seconds))
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def _shade(color: str, factor: float) -> str:
    """Hex-Farbe aufhellen (factor > 0) oder abdunkeln (factor < 0)."""
    try:
        value = str(color).lstrip("#")
        if len(value) == 3:
            value = "".join(ch * 2 for ch in value)
        red, green, blue = (int(value[index : index + 2], 16) for index in (0, 2, 4))
    except (ValueError, TypeError):
        return "#2563eb"
    target = 255 if factor >= 0 else 0

    def mix(channel: int) -> int:
        return max(0, min(255, int(round(channel + (target - channel) * abs(factor)))))

    return f"#{mix(red):02x}{mix(green):02x}{mix(blue):02x}"


def _apply_flat_theme(style: ttk.Style, *, dark: bool) -> None:
    """Fallback-Design ohne Zusatzpaket (flaches, modernes Layout)."""
    background = "#111827" if dark else "#f3f4f6"
    card = "#1f2937" if dark else "#ffffff"
    foreground = "#e5e7eb" if dark else "#111827"
    accent = "#2563eb"
    style.configure(".", background=background, foreground=foreground, font=("Segoe UI", 10))
    style.configure("TFrame", background=background)
    style.configure("TLabel", background=background, foreground=foreground)
    style.configure("TButton", padding=(10, 6), borderwidth=0)
    style.configure(
        "Accent.TButton",
        background=accent,
        foreground="#ffffff",
        padding=(16, 9),
        borderwidth=0,
        focusthickness=0,
    )
    style.map(
        "Accent.TButton",
        background=[("active", _shade(accent, -0.15)), ("disabled", _shade(accent, 0.55))],
        foreground=[("disabled", "#e5e7eb")],
    )
    style.configure("TCheckbutton", background=card, foreground=foreground)
    style.configure("TCombobox", padding=4)
    style.configure("TEntry", padding=4)
    style.configure("TSpinbox", padding=4)
    # Eingabefelder/Comboboxen: Feldhintergrund + Schrift kontrastreich (Darkmode!)
    field_bg = "#2d2d30" if dark else "#ffffff"
    field_edge = "#4a4a50" if dark else "#d1d5db"
    for name in ("TEntry", "TCombobox", "TSpinbox"):
        style.configure(
            name,
            fieldbackground=field_bg,
            background=field_bg,
            foreground=foreground,
            bordercolor=field_edge,
            lightcolor=field_edge,
            darkcolor=field_edge,
            arrowcolor=foreground,
            padding=(6, 4),
        )
    style.map(
        "TEntry",
        fieldbackground=[("readonly", field_bg), ("disabled", _shade(field_bg, 0.08))],
        foreground=[("disabled", _shade(foreground, -0.35 if dark else 0.45))],
        selectbackground=[("!disabled", accent)],
        selectforeground=[("!disabled", "#ffffff")],
    )
    style.map(
        "TCombobox",
        fieldbackground=[("readonly", field_bg), ("disabled", _shade(field_bg, 0.08))],
        foreground=[
            ("readonly", foreground),
            ("disabled", _shade(foreground, -0.35 if dark else 0.45)),
        ],
        background=[("active", field_bg), ("readonly", field_bg)],
        selectbackground=[("readonly", field_bg)],
        selectforeground=[("readonly", foreground)],
    )


def configure_theme(root: tk.Tk, *, mode: str | None = None) -> dict[str, str]:
    """Theme setzen (Sun Valley, sonst eigener Flat-Look) und Farben liefern.

    ``mode`` ist die Einstellung (``system``/``light``/``dark``). Ohne Angabe
    gilt ``SMEMO_GUI_THEME`` bzw. das Betriebssystem-Design.
    """
    style = ttk.Style(root)
    preference = normalize_theme(mode if mode is not None else "system")
    resolved = resolve_theme(preference)
    dark = resolved == "dark"
    used = "Fallback"
    try:
        import sv_ttk  # type: ignore[import-not-found]

        sv_ttk.set_theme("dark" if dark else "light")
        used = "Sun Valley"
    except Exception:  # noqa: BLE001 - ohne Paket geht es im Flat-Design weiter
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        _apply_flat_theme(style, dark=dark)

    background = style.lookup("TFrame", "background") or ("#1c1c1c" if dark else "#f3f4f6")
    foreground = style.lookup("TLabel", "foreground") or ("#e5e7eb" if dark else "#111827")
    accent = style.lookup("Accent.TButton", "background") or "#2563eb"
    card = _shade(background, 0.05 if dark else 0.55)
    edge = _shade(background, 0.12 if dark else -0.08)
    track = _shade(card, 0.14 if dark else -0.10)
    muted = _shade(foreground, -0.25 if dark else 0.30)
    style.configure("Card.TLabel", background=card, foreground=foreground)
    style.configure("Muted.TLabel", background=card, foreground=muted)
    style.configure("Card.TCheckbutton", background=card, foreground=foreground)
    style.map("Card.TCheckbutton", background=[("active", card)])
    field_bg = style.lookup("TEntry", "fieldbackground") or card
    # Aufklapp-Liste der Comboboxen: Font als Tcl-Liste uebergeben, sonst zerlegt
    # Tk "Segoe UI 10" beim Parsen ("expected integer but got UI") und das
    # Aufklappen der Combobox scheitert komplett.
    root.option_add("*TCombobox*Listbox.background", field_bg)
    root.option_add("*TCombobox*Listbox.foreground", foreground)
    root.option_add("*TCombobox*Listbox.selectBackground", accent)
    root.option_add("*TCombobox*Listbox.selectForeground", "#ffffff")
    root.option_add("*TCombobox*Listbox.font", ("Segoe UI", 10))
    try:
        root.configure(background=background)
    except tk.TclError:
        pass
    return {
        "mode": resolved,
        "preference": preference,
        "theme": used,
        "bg": background,
        "card": card,
        "edge": edge,
        "track": track,
        "fg": foreground,
        "muted": muted,
        "accent": accent,
        "ok": "#4ade80" if dark else "#15803d",
        "warn": "#fbbf24" if dark else "#b45309",
        "bad": "#f87171" if dark else "#b91c1c",
    }


def _rounded_points(x1: float, y1: float, x2: float, y2: float, radius: float) -> list[float]:
    radius = max(0.0, min(radius, (x2 - x1) / 2.0, (y2 - y1) / 2.0))
    return [
        x1 + radius,
        y1,
        x2 - radius,
        y1,
        x2,
        y1,
        x2,
        y1 + radius,
        x2,
        y2 - radius,
        x2,
        y2,
        x2 - radius,
        y2,
        x1 + radius,
        y2,
        x1,
        y2,
        x1,
        y2 - radius,
        x1,
        y1 + radius,
        x1,
        y1,
    ]


class LevelMeter(tk.Canvas):
    """Runder Pegelbalken mit Spitzenhalter (-60 dB .. 0 dB)."""

    def __init__(
        self,
        parent: tk.Widget,
        *,
        width: int = 200,
        height: int = 14,
        background: str = "#ffffff",
        track: str = "#e5e7eb",
    ) -> None:
        super().__init__(
            parent,
            width=width,
            height=height,
            highlightthickness=0,
            bd=0,
            background=background,
        )
        self._width = width
        self._height = height
        self._value = 0.0
        self._peak = 0.0
        self._peak_hold = 0
        self.create_polygon(
            _rounded_points(1, 1, width - 1, height - 1, height / 2),
            smooth=True,
            fill=track,
            outline="",
        )
        self._fill_id = self.create_polygon(
            _rounded_points(1, 1, 2, height - 1, height / 2),
            smooth=True,
            fill="#22c55e",
            outline="",
            state="hidden",
        )
        self._peak_id = self.create_line(2, 3, 2, height - 3, fill=background, width=2, state="hidden")

    def set_level(self, rms: float) -> None:
        target = max(0.0, min(1.0, rms_to_percent(rms) / 100.0))
        self._value = target if target > self._value else self._value * 0.8 + target * 0.2
        if self._value >= self._peak:
            self._peak = self._value
            self._peak_hold = 30
        elif self._peak_hold > 0:
            self._peak_hold -= 1
        else:
            self._peak = max(self._value, self._peak - 0.02)
        self._redraw()

    def _redraw(self) -> None:
        usable = self._width - 4
        fill_width = usable * self._value
        if fill_width > 0:
            fill_width = max(self._height - 2, fill_width)
            self.coords(
                self._fill_id,
                *_rounded_points(1, 1, 1 + fill_width, self._height - 1, self._height / 2),
            )
            color = "#22c55e"
            if self._value >= 0.9:
                color = "#ef4444"
            elif self._value >= 0.72:
                color = "#f59e0b"
            self.itemconfigure(self._fill_id, fill=color, state="normal")
        else:
            self.itemconfigure(self._fill_id, state="hidden")
        peak_x = 2 + usable * self._peak
        self.coords(self._peak_id, peak_x, 3, peak_x, self._height - 3)
        self.itemconfigure(self._peak_id, state="normal" if self._peak > 0.03 else "hidden")


@dataclass(slots=True)
class SourceEntry:
    """Eine hinzugefügte Aufnahmequelle.

    ``available`` ist bei Programmen relevant: ein gespeichertes Programm, das
    gerade nicht läuft, bleibt in der Liste – nur als „nicht verfügbar“ markiert.
    """

    kind: str
    device_id: str | None
    name: str
    available: bool = True
    #: Programmname (EXE) zur stabilen Wiedererkennung – nur für ``kind="app"``.
    app_name: str = ""

    @property
    def key(self) -> str:
        """Stabile Kennung der Zeile.

        Programme werden über ihren Programmnamen (EXE) erkannt – **nicht** über
        den Fenstertitel, der sich während der Laufzeit ändert.
        """
        if self.kind == "mic":
            return mic_key(self.device_id)
        if self.kind == "system":
            return system_key(self.device_id)
        return f"app:exe:{(self.app_name or self.name).lower()}"

    @property
    def meter_key(self) -> str | None:
        """Schlüssel der Pegelmessung (Programme ohne PID haben keinen)."""
        if self.kind == "mic":
            return mic_key(self.device_id)
        if self.kind == "system":
            return system_key(self.device_id)
        return app_key(self.device_id) if self.device_id else None

    @property
    def kind_label(self) -> str:
        return tr(KIND_LABELS.get(self.kind, self.kind.upper()))

    @property
    def kind_color(self) -> str:
        return KIND_COLORS.get(self.kind, "#64748b")

    def as_dict(self) -> dict[str, Any]:
        """Speicherbare Fassung (ohne flüchtige PID)."""
        return {
            "kind": self.kind,
            "device_id": self.device_id,
            "name": self.name,
            "app_name": self.app_name,
        }

    @classmethod
    def from_dict(cls, raw: Any) -> "SourceEntry | None":
        if not isinstance(raw, dict):
            return None
        kind = str(raw.get("kind") or "")
        if kind not in KIND_LABELS:
            return None
        name = str(raw.get("name") or "").strip()
        if not name:
            return None
        device = raw.get("device_id")
        device_id = None if device in (None, "", "null") else str(device)
        app_name = str(raw.get("app_name") or "").strip()
        # Programme werden ohne PID geladen (wird beim Aktualisieren gesucht).
        available = True
        if kind == "app":
            device_id = None
            available = False
        return cls(
            kind=kind,
            device_id=device_id,
            name=name,
            available=available,
            app_name=app_name,
        )


class SourceRow:
    """Zeile mit Art, Name, Pegelbalken, dB-Wert und Entfernen-Knopf."""

    def __init__(
        self,
        parent: tk.Widget,
        entry: SourceEntry,
        colors: dict[str, str],
        on_remove: Callable[[str], None],
    ) -> None:
        self.entry = entry
        self._colors = colors
        self.frame = tk.Frame(parent, background=colors["card"])
        self.frame.pack(fill="x", pady=3)
        tk.Label(
            self.frame,
            text=entry.kind_label,
            width=10,
            anchor="w",
            background=colors["card"],
            foreground=entry.kind_color,
            font=("Segoe UI Semibold", 8),
        ).pack(side="left")
        self.name_label = tk.Label(
            self.frame,
            anchor="w",
            background=colors["card"],
            foreground=colors["fg"],
            font=("Segoe UI", 10),
        )
        self.name_label.pack(side="left", fill="x", expand=True)
        self.state_label = tk.Label(
            self.frame,
            anchor="w",
            background=colors["card"],
            foreground=colors["warn"],
            font=("Segoe UI Semibold", 8),
        )
        self.state_label.pack(side="left", padx=(6, 0))
        self.meter = LevelMeter(
            self.frame,
            background=colors["card"],
            track=colors["track"],
            width=190,
            height=14,
        )
        self.meter.pack(side="left", padx=(8, 8))
        self.level = tk.Label(
            self.frame,
            text="—",
            width=9,
            anchor="e",
            background=colors["card"],
            foreground=colors["muted"],
            font=("Consolas", 9),
        )
        self.level.pack(side="left")
        ttk.Button(self.frame, text="✕", width=3, command=lambda: on_remove(entry.key)).pack(
            side="right", padx=(6, 0)
        )
        self.refresh()

    def refresh(self) -> None:
        """Name und Verfügbarkeit aus dem (ggf. geänderten) Eintrag zeichnen."""
        entry = self.entry
        display = tr(entry.name)
        name = display if len(display) <= 46 else display[:43] + "…"
        available = entry.available
        self.name_label.configure(
            text=name,
            foreground=self._colors["fg"] if available else self._colors["muted"],
        )
        if available:
            self.state_label.configure(text="")
        else:
            self.state_label.configure(text="(" + tr("nicht verfügbar") + ")")

    def set_level(self, rms: float) -> None:
        self.meter.set_level(rms)
        percent = rms_to_percent(rms)
        if percent <= 0.0:
            self.level.configure(text="—", foreground=self._colors["muted"])
        else:
            self.level.configure(
                text=f"{rms_to_db(rms):5.1f} dB",
                foreground=self._colors["fg"],
            )

    def destroy(self) -> None:
        self.frame.destroy()


class SmemoGui:
    """Hauptfenster der Aufnahme-GUI."""

    def __init__(
        self,
        root: tk.Tk,
        *,
        preview: bool = True,
        config: RecorderConfig | None = None,
        config_file: Path | None = None,
    ) -> None:
        self.root = root
        # Zugang: Umgebungsvariablen (Launcher/Debug) vor Benutzer-Konfiguration.
        self.config_file = Path(config_file) if config_file else config_path()
        self.config = config or resolve_config(self.config_file)
        self._easy_defaults: EasyDefaults | None = None

        # Projektordner (Launcher/Entwicklung) – sonst Benutzerprofil (installiert).
        self.project_root = find_project_root()
        self.data_root = self.project_root or default_config_dir()
        try:
            self.data_root.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        self._prefs_path = preferences_path(self.data_root)
        self._preferences = load_preferences(self._prefs_path)

        # Sprache/Design aus den Einstellungen (Design: System/hell/dunkel).
        self._language_pref = set_language(self._preferences.get("language", "de"))
        self._theme_pref = normalize_theme(self._preferences.get("theme", "system"))
        self.colors = configure_theme(root, mode=self._theme_pref)
        self.root.title(tr("Smemo Aufnahme"))
        self.root.geometry("1060x800")
        self.root.minsize(960, 700)
        # Tkinter schluckt Fehler in Callbacks (unter pythonw unsichtbar) – sichtbar
        # machen, damit die Oberfläche nie stillschweigend "einfriert".
        self.root.report_callback_exception = self._report_callback_error

        env_settings = read_env_file(self.project_root / ".env") if self.project_root else {}
        port = env_settings.get("SMEMO_PORT", "").strip() or "8080"
        self.api_url = self.config.url or f"http://127.0.0.1:{port}"
        self.session_token = self.config.session_token
        # TLS: optionales CA-Bundle (leer = System-Speicher/öffentliche Zertifikate)
        self.ca_bundle = self.config.ca_bundle
        # App-Sperre (Einstellung in der geschützten Ablage, nicht in recorder.json).
        self._lock = load_lock_settings(self.config_file)
        self._locked = False
        self._last_activity = time.monotonic()

        self._events: queue.Queue[tuple[str, Any]] = queue.Queue()
        self._mic_options: list[tuple[str | None, str]] = []
        self._system_options: list[tuple[str | None, str]] = []
        self._app_options: list[tuple[str, str]] = []
        #: PID -> Programmname (EXE), um Anwendungen wiederzuerkennen.
        self._app_exe: dict[str, str] = {}
        self._entries: dict[str, SourceEntry] = {}
        self._rows: dict[str, SourceRow] = {}
        # Pegel-Schlüssel -> Zeilenkennung (Programme: PID -> Name-Kennung).
        self._meter_rows: dict[str, str] = {}
        self._combos: dict[str, ttk.Combobox] = {}
        self._add_buttons: dict[str, ttk.Button] = {}
        self._monitor: LevelMonitor | None = None
        self._recorder: Recorder | None = None
        self._worker: threading.Thread | None = None
        self._preview_job: str | None = None
        self._poll_job: str | None = None
        self._connected = False
        self._recording = False
        self._finishing = False
        self._closing = False
        self._preview_enabled = preview
        self._last_session_id = ""
        self._record_started = 0.0
        self._paused_total = 0.0
        self._paused_at: float | None = None
        # Während der Aufnahme sind Titel/Sprache/Sprecher nicht änderbar.
        self._recording_fields: list[tk.Widget] = []
        self._appearance_pending = False
        # Protokoll standardmäßig eingeklappt (aufklappbar).
        self._log_collapsed = bool(self._preferences.get("log_collapsed", True))
        # Einfach-Modus (Standard an): nur Mikrofon und Systemton stumm schaltbar.
        self.easy_var = tk.BooleanVar(value=easy_mode_enabled(self._preferences))
        self.easy_mic_muted = tk.BooleanVar(
            value=bool(self._preferences.get("mic_muted", False))
        )
        # Nur der eigene Schlüssel zählt – ein altes Experimentier-Feld
        # ("muted_roles" aus einer Zwischenversion) wird bewusst ignoriert, damit
        # der Systemton nicht ungewollt stumm bleibt.
        self.easy_system_muted = tk.BooleanVar(
            value=bool(self._preferences.get("system_muted", False))
        )
        self._easy_rows: dict[str, dict[str, Any]] = {}
        # Gespeicherte Quellen VOR dem Aufbau sichern: ``_build_ui`` schreibt die
        # Einstellungen neu (ohne Quellen) – danach wären sie verloren.
        self._pending_sources = list(self._preferences.get("sources") or [])

        self._build_ui()
        self._restore_sources()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self._poll_job = self.root.after(POLL_MS, self._poll)
        self._log(tr("Ablage: {path}").format(path=self.data_root))
        self._log(tr("Backend-Ziel: {url}").format(url=self.api_url))
        if self.session_token:
            self._log(
                tr("Anmeldung: Benutzerkonto {user}").format(
                    user=self.config.username or ""
                ).rstrip()
            )
        self._log(
            tr("Design: {theme} ({mode})").format(
                theme=self.colors["theme"], mode=self.colors["mode"]
            )
        )
        self._start_thread(self._connect_worker)
        self._start_thread(self._devices_worker)
        self._start_thread(self._apps_worker)

    # -- Aufbau --------------------------------------------------------------
    def _card(self, parent: tk.Widget) -> tk.Frame:
        return tk.Frame(
            parent,
            background=self.colors["card"],
            highlightthickness=1,
            highlightbackground=self.colors["edge"],
            bd=0,
        )

    def _build_ui(self) -> None:
        wrap = tk.Frame(self.root, background=self.colors["bg"])
        wrap.pack(fill="both", expand=True, padx=18, pady=14)
        self._wrap = wrap

        header = tk.Frame(wrap, background=self.colors["bg"])
        header.pack(fill="x")
        tk.Label(
            header,
            text=tr("Smemo Aufnahme"),
            background=self.colors["bg"],
            foreground=self.colors["fg"],
            font=("Segoe UI Semibold", 18),
        ).pack(side="left")
        self.connect_label = tk.Label(
            header,
            text=tr("● verbinde …"),
            background=self.colors["bg"],
            foreground=self.colors["warn"],
            font=("Segoe UI", 10),
        )
        self.connect_label.pack(side="left", padx=(14, 0), pady=(6, 0))
        self.browser_button = ttk.Button(
            header, text=tr("Ergebnisse"), command=self._open_session, state="disabled"
        )
        self.browser_button.pack(side="right", padx=(6, 0))
        ttk.Button(header, text=tr("Neu verbinden"), command=self._reconnect).pack(
            side="right"
        )
        ttk.Button(header, text=tr("Einstellungen"), command=self._open_settings).pack(
            side="right", padx=(0, 6)
        )
        self.lock_button = ttk.Button(
            header, text=tr("Sperren"), command=self._lock_now
        )
        self.lock_button.pack(side="right", padx=(0, 6))
        ttk.Button(
            header, text=tr("Konto (online)"), command=self._open_account_online
        ).pack(side="right", padx=(0, 6))

        sources_card = self._card(wrap)
        sources_card.pack(fill="x", pady=(14, 0))
        inner = tk.Frame(sources_card, background=self.colors["card"])
        inner.pack(fill="x", padx=16, pady=(12, 14))

        title_row = tk.Frame(inner, background=self.colors["card"])
        title_row.pack(fill="x")
        tk.Label(
            title_row,
            text=tr("AUFNAHME-QUELLEN"),
            background=self.colors["card"],
            foreground=self.colors["muted"],
            font=("Segoe UI Semibold", 9),
        ).pack(side="left")
        ttk.Checkbutton(
            title_row,
            text=tr("Einfacher Modus"),
            variable=self.easy_var,
            style="Card.TCheckbutton",
            command=self._apply_mode_layout,
        ).pack(side="left", padx=(14, 0))
        ttk.Button(title_row, text=tr("Apps ↻"), width=8, command=self._refresh_apps).pack(
            side="right"
        )
        ttk.Button(
            title_row, text=tr("Geräte ↻"), width=10, command=self._refresh_devices
        ).pack(side="right", padx=(0, 6))

        self._easy_frame = tk.Frame(inner, background=self.colors["card"])
        self._build_easy_panel(self._easy_frame)

        self._advanced_frame = tk.Frame(inner, background=self.colors["card"])
        self._build_picker(self._advanced_frame, "mic", tr("Mikrofon"))
        self._build_picker(self._advanced_frame, "system", tr("Ausgang"))
        self._build_picker(self._advanced_frame, "app", tr("Programm"))

        self._default_hint = tr(
            "Ausgang = alles, was ein Ausgabegerät abspielt (Windows-Loopback). "
            "Programm = nur der Ton einer Anwendung (z. B. Teams). "
            "Mikrofon und System/Programm bleiben getrennte Spuren."
        )
        self.hint_label = tk.Label(
            self._advanced_frame,
            text=self._default_hint,
            background=self.colors["card"],
            foreground=self.colors["muted"],
            font=("Segoe UI", 9),
            justify="left",
            anchor="w",
            wraplength=940,
        )
        self.hint_label.pack(fill="x", pady=(10, 0))

        tk.Frame(self._advanced_frame, background=self.colors["edge"], height=1).pack(
            fill="x", pady=(12, 0)
        )

        self.source_list = tk.Frame(self._advanced_frame, background=self.colors["card"])
        self.source_list.pack(fill="x", pady=(6, 0))
        self.empty_hint = tk.Label(
            self.source_list,
            text=tr(
                "Noch keine Quelle hinzugefügt – oben auswählen und „Hinzufügen“ klicken."
            ),
            background=self.colors["card"],
            foreground=self.colors["muted"],
            font=("Segoe UI", 9),
        )
        self.empty_hint.pack(anchor="w", pady=4)

        self._build_options(wrap)
        self._build_controls(wrap)
        self._build_log(wrap)
        self._apply_mode_layout()
        self._update_lock_button()
        # Aktivität für die automatische Sperre mitzählen (Tastatur, Klicks, Maus).
        # Nur einmal binden: ein Neuaufbau (Sprache/Design) darf sie nicht häufen.
        if not getattr(self, "_activity_bound", False):
            for sequence in ("<Any-KeyPress>", "<Any-ButtonPress>", "<Motion>"):
                self.root.bind_all(sequence, self._note_activity, add="+")
            self._activity_bound = True

    def _build_picker(self, parent: tk.Widget, kind: str, label: str) -> None:
        row = tk.Frame(parent, background=self.colors["card"])
        row.pack(fill="x", pady=(10, 0))
        tk.Label(
            row,
            text=f"{label}:",
            width=11,
            anchor="w",
            background=self.colors["card"],
            foreground=self.colors["fg"],
            font=("Segoe UI", 10),
        ).pack(side="left")
        combo = ttk.Combobox(row, state="readonly")
        combo.pack(side="left", fill="x", expand=True, padx=(4, 10))
        button = ttk.Button(
            row,
            text=tr("Hinzufügen"),
            width=12,
            command=lambda: self._add_source(kind),
        )
        button.pack(side="left")
        self._combos[kind] = combo
        self._add_buttons[kind] = button

    # -- Einfach-Modus -------------------------------------------------------
    def _build_easy_panel(self, parent: tk.Widget) -> None:
        """Nur zwei Zeilen: Mikrofon und Systemton – jeweils aufnehmen oder stumm."""
        colors = self.colors
        # Kopf (Text + Knopf) in einem EIGENEN Frame: sonst quetscht Tk die
        # Zeilen darunter nach rechts (side="left"/"right" + "top" im selben Frame).
        header = tk.Frame(parent, background=colors["card"])
        header.pack(fill="x", pady=(10, 10))
        tk.Label(
            header,
            text=tr(
                "Alles ist vorbereitet: Standard-Mikrofon und Standard-Ausgang sind "
                "automatisch gewählt. Nur Häkchen setzen, was NICHT aufgenommen werden "
                "soll – dann „Aufnahme starten“."
            ),
            background=colors["card"],
            foreground=colors["muted"],
            font=("Segoe UI", 9),
            justify="left",
            anchor="w",
            wraplength=700,
        ).pack(side="left", fill="x", expand=True)
        ttk.Button(
            header,
            text=tr("Geräte prüfen"),
            width=14,
            command=self._refresh_devices,
        ).pack(side="right", padx=(10, 0))
        for key, title, muted_var in (
            ("mic", tr("Mikrofon"), self.easy_mic_muted),
            ("system", tr("Systemton"), self.easy_system_muted),
        ):
            row = tk.Frame(parent, background=colors["card"])
            row.pack(fill="x", pady=4)
            tk.Label(
                row,
                text=title,
                width=12,
                anchor="w",
                background=colors["card"],
                foreground=colors["fg"],
                font=("Segoe UI Semibold", 10),
            ).pack(side="left")
            label = tk.Label(
                row,
                text=tr("wird ermittelt …"),
                anchor="w",
                background=colors["card"],
                foreground=colors["muted"],
                font=("Segoe UI", 10),
            )
            label.pack(side="left", fill="x", expand=True)
            meter = LevelMeter(
                row,
                background=colors["card"],
                track=colors["track"],
                width=190,
                height=14,
            )
            meter.pack(side="left", padx=(8, 8))
            level = tk.Label(
                row,
                text="—",
                width=9,
                anchor="e",
                background=colors["card"],
                foreground=colors["muted"],
                font=("Consolas", 9),
            )
            level.pack(side="left")
            check = ttk.Checkbutton(
                row,
                text=tr("nicht aufnehmen"),
                variable=muted_var,
                style="Card.TCheckbutton",
                command=self._on_easy_mute_changed,
            )
            check.pack(side="left", padx=(10, 0))
            self._easy_rows[key] = {
                "label": label,
                "meter": meter,
                "level": level,
                "check": check,
                "var": muted_var,
                "key": mic_key(None) if key == "mic" else system_key(None),
            }

    def _on_easy_mute_changed(self) -> None:
        self._save_preferences()
        self._update_mute_labels()
        self._sync_buttons()
        self._schedule_preview()

    def _update_mute_labels(self) -> None:
        """„(stumm)" direkt in der Zeile anzeigen – auch bei gespeicherten Einstellungen."""
        for role, muted in (("mic", self.easy_mic_muted), ("system", self.easy_system_muted)):
            row = self._easy_rows.get(role)
            if row is None:
                continue
            base = str(row.get("base") or row["label"].cget("text"))
            row["label"].configure(
                text=tr(base)
                + (tr("   (stumm – wird nicht aufgenommen)") if muted.get() else "")
            )

    def _apply_mode_layout(self) -> None:
        """Einfach-Ansicht oder die ausführlichen Gerätelisten anzeigen."""
        if bool(self.easy_var.get()):
            self._advanced_frame.pack_forget()
            self._easy_frame.pack(fill="x", pady=(0, 2))
        else:
            self._easy_frame.pack_forget()
            self._advanced_frame.pack(fill="x")
        self._save_preferences()
        self._sync_buttons()
        self._schedule_preview()

    def _save_preferences(self) -> None:
        """Einstellungen schreiben (Einfach-Modus, Sprache, Design, Quellen …).

        Der bestehende Inhalt der Datei wird ergänzt, nicht ersetzt: Sprache und
        Design legt der Einstellungen-Dialog fest, alles andere diese Methode.
        """
        values = dict(self._preferences)
        values.update(
            {
                "easy_mode": bool(self.easy_var.get()),
                "mic_muted": bool(self.easy_mic_muted.get()),
                "system_muted": bool(self.easy_system_muted.get()),
                "language": self._language_pref,
                "theme": self._theme_pref,
                "sources": [item.as_dict() for item in self._entries.values()],
                "log_collapsed": bool(self._log_collapsed),
            }
        )
        self._preferences = values
        save_preferences(self._prefs_path, values)

    # -- gespeicherte Quellen ------------------------------------------------
    def _restore_sources(self) -> None:
        """Zuletzt gewählte Quellen wiederherstellen (auch „nicht verfügbar“)."""
        for raw in self._pending_sources:
            entry = SourceEntry.from_dict(raw)
            if entry is None or entry.key in self._entries:
                continue
            self._entries[entry.key] = entry
            self._rows[entry.key] = SourceRow(
                self.source_list, entry, self.colors, self._remove_source
            )
        if self._entries:
            self._rebuild_meter_rows()
            self._refresh_sources_ui()
            self._log(
                tr("Aufnahme-Quellen: {sources}").format(
                    sources=", ".join(tr(item.name) for item in self._entries.values())
                )
            )

    def _rebuild_meter_rows(self) -> None:
        """Zuordnung Pegel-Schlüssel -> Zeilenkennung neu aufbauen."""
        self._meter_rows = {}
        for key, entry in self._entries.items():
            meter = entry.meter_key
            if meter:
                self._meter_rows[meter] = key

    def _easy_selection(self) -> EasySelection:
        """Was der Einfach-Modus aufnehmen würde (leer = alles stumm)."""
        return build_selection(
            self._easy_defaults or EasyDefaults(),
            mic_muted=bool(self.easy_mic_muted.get()),
            system_muted=bool(self.easy_system_muted.get()),
        )

    def _set_easy_defaults(self, defaults: EasyDefaults) -> None:
        """Automatisch ermittelte Standardgeräte anzeigen."""
        self._easy_defaults = defaults
        mic_row = self._easy_rows.get("mic")
        if mic_row is not None:
            mic_row["base"] = defaults.mic_label
            mic_row["key"] = mic_key(
                defaults.microphone.id if defaults.microphone else None
            )
        system_row = self._easy_rows.get("system")
        if system_row is not None:
            system_row["base"] = defaults.system_label
            system_row["key"] = system_key(
                defaults.system.id if defaults.system else None
            )
        self._update_mute_labels()
        for note in defaults.notes:
            self._log(tr("Einfach-Modus: {note}").format(note=tr(note)))
        if self.easy_var.get():
            self._log(
                tr("Einfach-Modus aktiv: Mikrofon {mic}, Systemton {system}").format(
                    mic=tr("stumm") if self.easy_mic_muted.get() else tr("an"),
                    system=tr("stumm") if self.easy_system_muted.get() else tr("an"),
                )
            )
        self._sync_buttons()
        self._schedule_preview()

    def _loopback_devices(self) -> list[Any]:
        """Loopback-Geräte (nur für Diagnose/Erweiterungen)."""
        try:
            backend = create_backend("soundcard")
            return [item for item in backend.list_devices() if item.is_loopback]
        except Exception:  # noqa: BLE001 - Diagnose ist optional
            return []

    @staticmethod
    def _easy_signature(defaults: EasyDefaults) -> tuple[Any, ...]:
        microphone = defaults.microphone.name if defaults.microphone else ""
        outputs = tuple((item.role, item.name, item.id) for item in defaults.outputs)
        return (microphone, outputs)

    def _apply_easy_defaults(self, defaults: EasyDefaults) -> bool:
        """Geräteabfrage übernehmen; meldet, ob sich die Systemvorgabe geändert hat."""
        previous = self._easy_defaults
        changed = previous is not None and self._easy_signature(
            previous
        ) != self._easy_signature(defaults)
        self._easy_defaults = defaults
        self._set_easy_defaults(defaults)
        if changed:
            self._log(
                tr("Einfach-Modus: Windows-Standard geändert – neue Geräte übernommen.")
            )
        return changed

    def _refresh_easy_defaults(self) -> bool:
        """Systemvorgaben **jetzt** neu prüfen (z. B. vor dem Start einer Aufnahme).

        Windows kann die Standardgeräte jederzeit wechseln (Headset anstecken,
        Ausgabe umstellen). Deshalb wird vor jedem Start und bei „Geräte prüfen"
        erneut gelesen – nicht nur beim Öffnen des Fensters.
        """
        try:
            fresh = resolve_defaults()
        except Exception as exc:  # noqa: BLE001 - Anzeige bleibt bestehen
            self._log(
                tr("Einfach-Modus: Geräteprüfung fehlgeschlagen ({error})").format(
                    error=exc
                )
            )
            return False
        return self._apply_easy_defaults(fresh)

    def _apply_easy_levels(self, levels: dict[str, float]) -> None:
        """Pegel der Einfach-Zeilen – Balken **und** dB-Wert wie in der Normalansicht."""
        for row in self._easy_rows.values():
            rms = levels.get(str(row.get("key") or ""), 0.0)
            row["meter"].set_level(rms)
            self._set_level_text(row["level"], rms)

    def _set_level_text(self, label: tk.Label, rms: float) -> None:
        """dB-Anzeige einer Pegelzeile („—" = kein Signal)."""
        if rms_to_percent(rms) <= 0.0:
            label.configure(text="—", foreground=self.colors["muted"])
        else:
            label.configure(text=f"{rms_to_db(rms):5.1f} dB", foreground=self.colors["fg"])

    def _preview_sources(self) -> list[MeterSource]:
        """Quellen für die Pegel-Vorschau.

        Im Einfach-Modus werden **immer** Mikrofon und Systemton angezeigt – auch
        wenn eine Quelle „stumm“ gestellt ist: so sieht man weiterhin, ob überhaupt
        Ton ankommt (stumm = nicht aufnehmen, nicht = nicht anzeigen).
        """
        if self.easy_var.get():
            defaults = self._easy_defaults or EasyDefaults()
            mic_id = defaults.microphone.id if defaults.microphone else None
            system_id = defaults.system.id if defaults.system else None
            return [
                MeterSource("mic", mic_id, tr("Mikrofon")),
                MeterSource("system", system_id, tr("Systemton")),
            ]
        return [
            MeterSource(item.kind, item.device_id, tr(item.name))
            for item in self._entries.values()
            if item.available and item.meter_key
        ]

    def _build_options(self, parent: tk.Widget) -> None:
        card = self._card(parent)
        card.pack(fill="x", pady=(12, 0))
        inner = tk.Frame(card, background=self.colors["card"])
        inner.pack(fill="x", padx=16, pady=(10, 12))
        tk.Label(
            inner,
            text=tr("OPTIONEN"),
            background=self.colors["card"],
            foreground=self.colors["muted"],
            font=("Segoe UI Semibold", 9),
        ).pack(anchor="w")

        row = tk.Frame(inner, background=self.colors["card"])
        row.pack(fill="x", pady=(8, 0))

        def field_label(text: str) -> None:
            tk.Label(
                row,
                text=text,
                background=self.colors["card"],
                foreground=self.colors["fg"],
                font=("Segoe UI", 10),
            ).pack(side="left", padx=(0, 4))

        field_label(tr("Titel"))
        self.title_var = tk.StringVar(
            value=tr("Aufnahme") + " " + time.strftime("%Y-%m-%d %H:%M")
        )
        self.title_entry = ttk.Entry(row, textvariable=self.title_var, width=24)
        self.title_entry.pack(side="left", padx=(0, 12))

        field_label(tr("Sprache"))
        self.language_var = tk.StringVar(value=LANGUAGE_LABELS[0])
        self.language_combo = ttk.Combobox(
            row,
            textvariable=self.language_var,
            values=LANGUAGE_LABELS,
            state="readonly",
            width=24,
        )
        self.language_combo.pack(side="left", padx=(0, 12))

        field_label(tr("Sprecher"))
        self.speakers_var = tk.IntVar(value=0)
        self.speakers_spin = ttk.Spinbox(
            row, from_=0, to=20, textvariable=self.speakers_var, width=4
        )
        self.speakers_spin.pack(side="left", padx=(0, 4))
        tk.Label(
            row,
            text=tr("(0 = automatisch)"),
            background=self.colors["card"],
            foreground=self.colors["muted"],
            font=("Segoe UI", 9),
        ).pack(side="left", padx=(0, 14))

        self.live_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            row,
            text=tr("Live-Vorschau"),
            variable=self.live_var,
            style="Card.TCheckbutton",
        ).pack(side="left", padx=(0, 10))
        self.preview_var = tk.BooleanVar(value=self._preview_enabled)
        ttk.Checkbutton(
            row,
            text=tr("Pegel-Vorschau"),
            variable=self.preview_var,
            style="Card.TCheckbutton",
            command=self._schedule_preview,
        ).pack(side="left")
        # Titel, Sprache und Sprecher sind während einer Aufnahme gesperrt.
        self._recording_fields = [self.title_entry, self.language_combo, self.speakers_spin]

    def _build_controls(self, parent: tk.Widget) -> None:
        row = tk.Frame(parent, background=self.colors["bg"])
        row.pack(fill="x", pady=(14, 0))
        self.start_button = ttk.Button(
            row,
            text=tr("● Aufnahme starten"),
            style="Accent.TButton",
            command=self._start_recording,
        )
        self.start_button.pack(side="left")
        self.pause_button = ttk.Button(
            row, text="Ⅱ Pause", command=self._toggle_pause, state="disabled"
        )
        self.pause_button.pack(side="left", padx=8)
        self.stop_button = ttk.Button(
            row, text=tr("■ Stoppen"), command=self._stop_recording, state="disabled"
        )
        self.stop_button.pack(side="left")
        self.timer_label = tk.Label(
            row,
            text="00:00:00",
            background=self.colors["bg"],
            foreground=self.colors["fg"],
            font=("Consolas", 22, "bold"),
        )
        self.timer_label.pack(side="left", padx=20)
        self.state_label = tk.Label(
            row,
            text=tr("bereit"),
            background=self.colors["bg"],
            foreground=self.colors["muted"],
            font=("Segoe UI", 10),
        )
        self.state_label.pack(side="left")

    def _build_log(self, parent: tk.Widget) -> None:
        """Protokoll – standardmäßig eingeklappt, per Knopf aufklappbar."""
        card = self._card(parent)
        card.pack(fill="both", expand=True, pady=(12, 0))
        self._log_card = card
        header = tk.Frame(card, background=self.colors["card"])
        header.pack(fill="x", padx=10, pady=(8, 0))
        tk.Label(
            header,
            text=tr("PROTOKOLL"),
            background=self.colors["card"],
            foreground=self.colors["muted"],
            font=("Segoe UI Semibold", 9),
        ).pack(side="left")
        self.log_toggle = ttk.Button(header, width=18, command=self._toggle_log)
        self.log_toggle.pack(side="right")
        self._log_body = tk.Frame(card, background=self.colors["card"])
        inner = tk.Frame(self._log_body, background=self.colors["card"])
        inner.pack(fill="both", expand=True, padx=10, pady=(6, 10))
        self.log_widget = tk.Text(
            inner,
            height=8,
            wrap="word",
            relief="flat",
            bd=0,
            highlightthickness=0,
            background=self.colors["card"],
            foreground=self.colors["fg"],
            insertbackground=self.colors["fg"],
            font=("Consolas", 9),
        )
        scrollbar = ttk.Scrollbar(inner, orient="vertical", command=self.log_widget.yview)
        self.log_widget.configure(yscrollcommand=scrollbar.set, state="disabled")
        scrollbar.pack(side="right", fill="y")
        self.log_widget.pack(side="left", fill="both", expand=True)
        self._apply_log_state()

    def _toggle_log(self) -> None:
        self._log_collapsed = not self._log_collapsed
        self._apply_log_state()
        self._save_preferences()

    def _apply_log_state(self) -> None:
        if self._log_collapsed:
            self._log_body.pack_forget()
            self._log_card.pack_configure(fill="x", expand=False)
            self.log_toggle.configure(text=tr("Protokoll anzeigen"))
        else:
            self._log_body.pack(fill="both", expand=True)
            self._log_card.pack_configure(fill="both", expand=True)
            self.log_toggle.configure(text=tr("Protokoll ausblenden"))

    # -- Geräte, Apps und Quellen --------------------------------------------
    def _refresh_devices(self) -> None:
        self._log(tr("Frage Audio-Geräte ab …"))
        self._start_thread(self._devices_worker)

    def _devices_worker(self) -> None:
        try:
            info = describe_backends()
        except Exception as exc:  # noqa: BLE001 - Diagnose darf die GUI nicht beenden
            self._post(
                "log", tr("Geräteabfrage fehlgeschlagen: {error}").format(error=exc)
            )
            return
        soundcard = info.get("soundcard") or {}
        devices = list(soundcard.get("devices") or [])
        groups = {
            "microphones": [item for item in devices if not item.get("loopback")],
            "loopback": [item for item in devices if item.get("loopback")],
        }
        self._post("devices", (groups, str(soundcard.get("detail") or "")))
        # Einfach-Modus: Standard-Mikrofon und Standardausgang neu lesen.
        try:
            defaults = resolve_defaults()
        except Exception as exc:  # noqa: BLE001 - Einfach-Modus bleibt nutzbar
            defaults = EasyDefaults(
                notes=(
                    f"Standardgeräte nicht ermittelbar ({exc}) – Systemvorgabe wird genutzt.",
                )
            )
        self._post("easy-defaults", defaults)

    def _apply_devices(self, groups: dict[str, Any], detail: str) -> None:
        self._mic_options = [(None, MIC_DEFAULT_LABEL)] + [
            (str(item["id"]), str(item["name"])) for item in groups.get("microphones") or []
        ]
        self._system_options = [(None, SYSTEM_DEFAULT_LABEL)] + [
            (str(item["id"]), str(item["name"])) for item in groups.get("loopback") or []
        ]
        mic_combo = self._combos["mic"]
        system_combo = self._combos["system"]
        mic_combo.configure(values=[tr(label) for _id, label in self._mic_options])
        system_combo.configure(values=[tr(label) for _id, label in self._system_options])
        if not mic_combo.get():
            mic_combo.current(0)
        if not system_combo.get():
            system_combo.current(0)
        self._log(
            tr("Geräte: {mic} Mikrofone, {system} Ausgänge/Loopback").format(
                mic=len(self._mic_options) - 1,
                system=len(self._system_options) - 1,
            )
            + (f" ({detail})" if detail else "")
        )
        self._reconcile_sources()

    def _refresh_apps(self) -> None:
        self._log(tr("Suche Anwendungen für Prozess-Audio …"))
        self._start_thread(self._apps_worker)

    def _apps_worker(self) -> None:
        available, detail = app_capture_available()
        if not available:
            self._post("apps", (False, detail, []))
            return
        try:
            processes = list_apps()
        except Exception as exc:  # noqa: BLE001 - Fehler in der Oberfläche zeigen
            self._post(
                "apps",
                (
                    False,
                    tr("Anwendungen konnten nicht gelesen werden: {error}").format(
                        error=exc
                    ),
                    [],
                ),
            )
            return
        entries = [(str(item.pid), item.label, item.name) for item in processes]
        self._post("apps", (True, detail, entries))

    def _apply_apps(self, available: bool, detail: str, entries: list[Any]) -> None:
        combo = self._combos["app"]
        button = self._add_buttons["app"]
        if not available:
            self._app_options = []
            self._app_exe = {}
            combo.configure(state="disabled", values=[])
            button.configure(state="disabled")
            self.hint_label.configure(
                text=tr(
                    "Programm-Audio ist nicht verfügbar: {detail} "
                    "Ausgänge und Mikrofon funktionieren normal."
                ).format(detail=detail)
            )
            self._log(
                tr("Programm-Audio nicht verfügbar: {detail}").format(detail=detail)
            )
            self._reconcile_sources()
            return
        options: list[tuple[str, str]] = []
        self._app_exe = {}
        for item in entries:
            pid, label = str(item[0]), str(item[1])
            exe = str(item[2]) if len(item) > 2 else ""
            options.append((pid, label))
            if exe:
                self._app_exe[pid] = exe
        self._app_options = options
        combo.configure(state="readonly", values=[label for _pid, label in self._app_options])
        button.configure(state="normal")
        self.hint_label.configure(text=self._default_hint)
        if self._app_options and not combo.get():
            combo.current(0)
        self._log(
            tr("Programme: {count} Anwendungen ({detail})").format(
                count=len(self._app_options), detail=detail
            )
        )
        self._reconcile_sources()

    def _reconcile_sources(self) -> None:
        """Verfügbarkeit aller Zeilen prüfen und Programme neu zuordnen.

        Gemerkt wird eine Anwendung über ihren Programmnamen (EXE): so findet die
        Zeile die laufende Anwendung nach einem Neustart wieder – und meldet
        andernfalls „nicht verfügbar“.
        """
        mic_ids = {device for device, _label in self._mic_options if device}
        system_ids = {device for device, _label in self._system_options if device}
        app_by_exe = {exe.lower(): pid for pid, exe in self._app_exe.items()}
        app_label = {pid: label for pid, label in self._app_options}
        for entry in self._entries.values():
            if entry.kind == "mic":
                entry.available = entry.device_id is None or entry.device_id in mic_ids
            elif entry.kind == "system":
                entry.available = (
                    entry.device_id is None or entry.device_id in system_ids
                )
            else:
                pid = app_by_exe.get((entry.app_name or "").lower())
                if pid:
                    entry.device_id = pid
                    entry.available = True
                    if app_label.get(pid):
                        entry.name = app_label[pid]
                else:
                    entry.device_id = None
                    entry.available = False
            row = self._rows.get(entry.key)
            if row is not None:
                row.refresh()
        self._rebuild_meter_rows()
        self._refresh_sources_ui()

    def _add_source(self, kind: str) -> None:
        combo = self._combos[kind]
        if kind == "mic":
            options: list[tuple[str | None, str]] = self._mic_options
        elif kind == "system":
            options = self._system_options
        else:
            options = self._app_options
        index = combo.current()
        if index < 0 or index >= len(options):
            self._log(tr("Bitte zuerst einen Eintrag auswählen (ggf. Liste aktualisieren)."))
            return
        device_id, label = options[index]
        entry = SourceEntry(kind=kind, device_id=device_id, name=label)
        if kind == "app":
            entry.app_name = self._app_exe.get(str(device_id), "")
        if entry.key in self._entries:
            self._log(tr("„{name}“ ist bereits hinzugefügt.").format(name=tr(label)))
            return
        self._entries[entry.key] = entry
        self._rows[entry.key] = SourceRow(
            self.source_list, entry, self.colors, self._remove_source
        )
        self._rebuild_meter_rows()
        self._refresh_sources_ui()
        self._schedule_preview()

    def _remove_source(self, key: str) -> None:
        row = self._rows.pop(key, None)
        if row is not None:
            row.destroy()
        self._entries.pop(key, None)
        self._rebuild_meter_rows()
        self._refresh_sources_ui()
        self._schedule_preview()

    def _refresh_sources_ui(self) -> None:
        if self._entries:
            self.empty_hint.pack_forget()
        else:
            self.empty_hint.pack(anchor="w", pady=4)
        self._save_preferences()
        self._sync_buttons()

    def _selected_sources(
        self,
    ) -> tuple[str, tuple[str | None, ...], tuple[str | None, ...], tuple[int, ...]]:
        mic_devices = tuple(
            item.device_id
            for item in self._entries.values()
            if item.kind == "mic" and item.available
        )
        system_devices = tuple(
            item.device_id
            for item in self._entries.values()
            if item.kind == "system" and item.available
        )
        app_pids = tuple(
            int(item.device_id)
            for item in self._entries.values()
            if item.kind == "app" and item.available and item.device_id
        )
        if mic_devices and (system_devices or app_pids):
            source = "split"
        elif mic_devices:
            source = "mic"
        elif system_devices or app_pids:
            source = "system"
        else:
            source = ""
        return source, mic_devices, system_devices, app_pids

    def _sync_buttons(self) -> None:
        if self._recording:
            self.start_button.configure(state="disabled")
            self.stop_button.configure(state="normal")
            self.pause_button.configure(state="normal")
            return
        if self._finishing:
            self.start_button.configure(state="disabled")
            self.stop_button.configure(state="disabled")
            self.pause_button.configure(state="disabled")
            return
        if self.easy_var.get():
            enabled = self._connected and not self._easy_selection().empty
        else:
            enabled = self._connected and any(
                item.available for item in self._entries.values()
            )
        self.start_button.configure(state="normal" if enabled else "disabled")
        self.stop_button.configure(state="disabled")
        self.pause_button.configure(state="disabled")

    # -- Pegel-Vorschau -------------------------------------------------------
    def _schedule_preview(self, *_args: object) -> None:
        if self._preview_job is not None:
            try:
                self.root.after_cancel(self._preview_job)
            except tk.TclError:
                pass
            self._preview_job = None
        if self._closing:
            return
        self._preview_job = self.root.after(PREVIEW_DELAY_MS, self._restart_preview)

    def _restart_preview(self) -> None:
        self._preview_job = None
        self._stop_preview()
        self._reset_levels()
        if self._recording or self._finishing or self._closing:
            return
        if not self.preview_var.get():
            return
        sources = self._preview_sources()
        if not sources:
            return
        monitor = LevelMonitor(sources)
        monitor.start(
            lambda levels: self._post("levels", levels),
            lambda message: self._post("log", f"Pegel: {message}"),
        )
        self._monitor = monitor

    def _stop_preview(self) -> None:
        monitor, self._monitor = self._monitor, None
        if monitor is not None:
            monitor.stop()

    def _reset_levels(self) -> None:
        for row in self._rows.values():
            row.set_level(0.0)
        for row in self._easy_rows.values():
            row["meter"].set_level(0.0)
            self._set_level_text(row["level"], 0.0)

    # -- Aufnahme -------------------------------------------------------------
    def _start_recording(self) -> None:
        if self._recording or self._finishing:
            return
        if not self._connected:
            messagebox.showwarning(
                tr("Nicht verbunden"),
                tr("Das Backend ist nicht erreichbar. Bitte „Neu verbinden“ wählen."),
            )
            return
        if self.easy_var.get():
            # Windows-Vorgabe kann sich seit dem Öffnen geändert haben (Headset, Ausgabe).
            self._refresh_easy_defaults()
            selection = self._easy_selection()
            source = selection.source
            mic_devices = selection.mic_devices
            system_devices = selection.system_devices
            app_pids: tuple[int, ...] = ()
            if not source:
                messagebox.showinfo(
                    tr("Alles stumm"),
                    tr(
                        "Mikrofon und Systemton stehen auf „nicht aufnehmen“. "
                        "Bitte mindestens eines aktivieren."
                    ),
                )
                return
            self._log(
                tr("Aufnahme-Quellen: {sources}").format(
                    sources=" + ".join(
                        label
                        for label, active in (
                            (tr("Mikrofon"), bool(mic_devices)),
                            (tr("Systemton"), bool(system_devices)),
                        )
                        if active
                    )
                )
            )
        else:
            self._reconcile_sources()
            source, mic_devices, system_devices, app_pids = self._selected_sources()
            if not source:
                messagebox.showinfo(
                    tr("Keine Quelle"),
                    tr(
                        "Bitte zuerst ein Mikrofon, einen Ausgang oder ein Programm "
                        "hinzufügen."
                    ),
                )
                return
            missing = [
                tr(item.name)
                for item in self._entries.values()
                if not item.available
            ]
            if missing:
                self._log(
                    tr("Nicht verfügbare Quellen werden übersprungen: {names}").format(
                        names=", ".join(missing)
                    )
                )

        self._stop_preview()
        self._reset_levels()
        language = LANGUAGE_CODES.get(self.language_var.get().strip(), "")
        try:
            speakers = max(0, int(self.speakers_var.get() or 0))
        except (tk.TclError, ValueError):
            speakers = 0
        title = self.title_var.get().strip() or tr("Aufnahme") + " " + time.strftime(
            "%Y-%m-%d %H:%M"
        )
        # Projektordner (Launcher/Entwicklung) oder Benutzerprofil (installierte App).
        out_dir = (
            recordings_dir() if self.project_root is None else self.project_root / "recordings"
        )
        options = RecordOptions(
            source=source,
            title=title,
            language=language,
            live=bool(self.live_var.get()),
            speakers=speakers,
            mic_devices=mic_devices,
            system_devices=system_devices,
            apps=app_pids,
            out_dir=out_dir,
            encrypt_recordings=bool(self.config.encrypt_recordings),
        )
        api = self._client()
        recorder = Recorder(
            options,
            api,
            on_status=lambda message: self._post("log", message),
            on_level=lambda levels: self._post("levels", levels),
        )
        self._recorder = recorder
        self._recording = True
        self._record_started = time.monotonic()
        self._paused_total = 0.0
        self._paused_at = None
        self.timer_label.configure(text="00:00:00")
        self.pause_button.configure(text="Ⅱ Pause")
        self._set_recording_fields(locked=True)
        self._set_state(tr("Aufnahme läuft"), self.colors["bad"])
        self._sync_buttons()
        self._log(
            tr("Aufnahme startet ({source}) – Titel: {title}").format(
                source=source, title=title
            )
        )
        self._worker = self._start_thread(self._record_worker, recorder, api)

    def _set_recording_fields(self, *, locked: bool) -> None:
        """Titel/Sprache/Sprecher während der Aufnahme sperren (nicht änderbar)."""
        for widget in getattr(self, "_recording_fields", []):
            try:
                if locked:
                    widget.configure(state="readonly")
                elif isinstance(widget, ttk.Combobox):
                    widget.configure(state="readonly")
                else:
                    widget.configure(state="normal")
            except tk.TclError:
                pass

    def _record_worker(self, recorder: Recorder, api: SmemoApiClient) -> None:
        try:
            summary = recorder.run()
        except Exception as exc:  # noqa: BLE001 - Fehler in der Oberfläche anzeigen
            self._post("record-error", str(exc))
        else:
            self._post("record-done", summary)
        finally:
            try:
                api.close()
            except Exception:  # noqa: BLE001 - Aufräumen darf nicht werfen
                pass

    def _stop_recording(self) -> None:
        recorder = self._recorder
        if recorder is None or self._finishing:
            return
        self._finishing = True
        self._set_state(tr("Aufnahme wird beendet …"), self.colors["warn"])
        self._sync_buttons()
        recorder.request_resume()
        recorder.request_stop()
        self._log(
            tr("Stopp: Chunks werden hochgeladen, danach startet die Verarbeitung.")
        )

    def _toggle_pause(self) -> None:
        recorder = self._recorder
        if recorder is None or self._finishing:
            return
        if recorder.paused:
            recorder.request_resume()
            if self._paused_at is not None:
                self._paused_total += time.monotonic() - self._paused_at
                self._paused_at = None
            self.pause_button.configure(text="Ⅱ Pause")
            self._set_state(tr("Aufnahme läuft"), self.colors["bad"])
            self._log(tr("Aufnahme fortgesetzt."))
            return
        recorder.request_pause()
        self._paused_at = time.monotonic()
        self.pause_button.configure(text=tr("▶ Weiter"))
        self._set_state(tr("Pausiert – es wird nichts aufgenommen"), self.colors["warn"])
        self._log(tr("Aufnahme pausiert."))
        self._reset_levels()

    def _update_timer(self) -> None:
        if not self._recording or self._finishing:
            return
        now = time.monotonic()
        paused = self._paused_total
        if self._paused_at is not None:
            paused += now - self._paused_at
        self.timer_label.configure(text=format_duration(now - self._record_started - paused))

    def _finish_recording(self, summary: dict[str, Any]) -> None:
        self._recording = False
        self._finishing = False
        self._recorder = None
        self._paused_at = None
        self._paused_total = 0.0
        self.pause_button.configure(text="Ⅱ Pause")
        self._set_recording_fields(locked=False)
        for track in summary.get("tracks") or []:
            self._log(
                tr("Spur {role}: {seconds} s, {chunks} Chunks, WAV: {wav}").format(
                    role=track.get("role"),
                    seconds=track.get("seconds"),
                    chunks=track.get("chunks"),
                    wav=track.get("wav"),
                )
            )
        if summary.get("encrypted"):
            self._log(
                tr(
                    "Lokale Aufnahmen verschlüsselt – Wiedergabe: "
                    "smemo-client recordings open <datei>"
                )
            )
        if summary.get("paused_seconds"):
            self._log(
                tr("Pausiert: {seconds} s (nicht aufgenommen)").format(
                    seconds=summary["paused_seconds"]
                )
            )
        session_id = str(summary.get("session_id") or "")
        if session_id:
            self._last_session_id = session_id
            self.browser_button.configure(state="normal")
            self._log(
                tr("Ergebnisse: {url}").format(
                    url=f"{self.api_url}/sessions/{session_id}"
                )
            )
        errors = [str(item) for item in (summary.get("errors") or [])]
        total_seconds = sum(
            float(track.get("seconds") or 0) for track in (summary.get("tracks") or [])
        )
        if not errors and total_seconds <= 0.5:
            self._set_state(tr("Kein Audio aufgenommen"), self.colors["warn"])
            self._log(
                tr(
                    "Hinweis: Die Aufnahme enthält keinen Ton – Geräte in Windows prüfen "
                    "(stumm geschaltet, falsches Gerät oder keine Wiedergabe)."
                )
            )
            messagebox.showwarning(
                tr("Kein Audio aufgenommen"),
                tr(
                    "Es wurde kein Ton aufgezeichnet.\n\n"
                    "Bitte prüfen: Ist das Mikrofon/der Ausgang in Windows stumm "
                    "geschaltet, ist das richtige Gerät als Standard gesetzt – und "
                    "läuft beim Systemton überhaupt eine Wiedergabe?"
                ),
            )
        if errors:
            self._set_state(tr("Aufnahme mit Fehlern beendet"), self.colors["bad"])
            for message in errors:
                self._log(tr("Fehler: {message}").format(message=message))
        elif summary.get("pipeline_started"):
            self._set_state(
                tr("Fertig – Verarbeitung läuft im Backend"), self.colors["ok"]
            )
            self._log(
                tr("Verarbeitung (Transkription, Sprecher, Auswertung) gestartet.")
            )
        else:
            self._set_state(tr("Aufnahme beendet"), self.colors["ok"])
            if summary.get("pipeline_error"):
                self._log(
                    tr("Verarbeitung nicht gestartet: {error}").format(
                        error=summary["pipeline_error"]
                    )
                )
        self._reset_levels()
        self._sync_buttons()
        self._schedule_preview()
        self._apply_pending_appearance()

    def _fail_recording(self, message: str) -> None:
        self._recording = False
        self._finishing = False
        self._recorder = None
        self._paused_at = None
        self._paused_total = 0.0
        self.pause_button.configure(text="Ⅱ Pause")
        self._set_recording_fields(locked=False)
        self._set_state(tr("Aufnahme fehlgeschlagen"), self.colors["bad"])
        self._log(tr("FEHLER: {message}").format(message=message))
        messagebox.showerror(tr("Aufnahme fehlgeschlagen"), message)
        self._sync_buttons()
        self._schedule_preview()
        self._apply_pending_appearance()

    # -- Verbindung -----------------------------------------------------------
    def _client(self, timeout: float = 60.0) -> SmemoApiClient:
        """API-Client mit der aktuellen Benutzer-Sitzung."""
        return SmemoApiClient(
            self.api_url,
            session_token=self.session_token,
            timeout=timeout,
            ca_bundle=self.ca_bundle,
        )

    def _open_settings(self) -> None:
        """Adresse/Zugang, Sprache und Design ändern."""
        old_prefs = dict(self._preferences)
        dialog = RecorderSetupDialog(
            self.root,
            config=self.config,
            config_file=self.config_file,
            preferences_path=self._prefs_path,
            recordings_path=self._recordings_path(),
        )
        saved = dialog.show()
        # Der Dialog schreibt Sprache/Design selbst; hier nur neu einlesen.
        self._preferences = load_preferences(self._prefs_path)
        self._apply_appearance_if_changed(old_prefs)
        if saved is not None:
            self._apply_config(saved)

    def _recordings_path(self) -> Path:
        """Ordner der lokalen Aufnahmen (Projekt bzw. Benutzerprofil)."""
        return (
            recordings_dir()
            if self.project_root is None
            else self.project_root / "recordings"
        )

    def _apply_appearance_if_changed(self, old_prefs: dict[str, Any]) -> None:
        new_language = str(self._preferences.get("language", "de"))
        new_theme = normalize_theme(self._preferences.get("theme", "system"))
        if (
            new_language == str(old_prefs.get("language", "de"))
            and new_theme == normalize_theme(old_prefs.get("theme", "system"))
        ):
            return
        set_language(new_language)
        self._language_pref = get_language()
        self._theme_pref = new_theme
        self._request_appearance_rebuild()

    def _request_appearance_rebuild(self) -> None:
        """Sprache/Design anwenden – während einer Aufnahme erst danach."""
        if self._recording or self._finishing:
            self._appearance_pending = True
            self._log(
                tr("Sprache/Design wird nach der Aufnahme übernommen.")
            )
            return
        self._rebuild_ui()

    def _apply_pending_appearance(self) -> None:
        if getattr(self, "_appearance_pending", False):
            self._appearance_pending = False
            self._rebuild_ui()

    def _rebuild_ui(self) -> None:
        """Oberfläche mit neuer Sprache/dem neuen Design neu aufbauen.

        Widgets werden mit festen Farben erzeugt – ein Wechsel braucht deshalb
        einen Neuaufbau. Quellen, Optionen und Protokoll bleiben erhalten.
        """
        title = self.title_var.get()
        language = self.language_var.get()
        try:
            speakers = int(self.speakers_var.get())
        except (tk.TclError, ValueError):
            speakers = 0
        live = bool(self.live_var.get())
        preview = bool(self.preview_var.get())
        try:
            log_text = self.log_widget.get("1.0", "end")
        except tk.TclError:
            log_text = ""
        try:
            state_text = self.state_label.cget("text")
            state_color = self.state_label.cget("foreground")
            timer_text = self.timer_label.cget("text")
        except tk.TclError:
            state_text, state_color, timer_text = tr("bereit"), self.colors["muted"], "00:00:00"
        entries = list(self._entries.values())

        self._stop_preview()
        self.colors = configure_theme(self.root, mode=self._theme_pref)
        try:
            self.root.configure(background=self.colors["bg"])
        except tk.TclError:
            pass
        self._wrap.destroy()
        self._entries = {}
        self._rows = {}
        self._meter_rows = {}
        self._combos = {}
        self._add_buttons = {}
        self._easy_rows = {}
        self._build_ui()

        self.title_var.set(title)
        self.language_var.set(language)
        self.speakers_var.set(speakers)
        self.live_var.set(live)
        self.preview_var.set(preview)
        self.timer_label.configure(text=timer_text)
        self._set_state(state_text, state_color)
        for entry in entries:
            self._entries[entry.key] = entry
            self._rows[entry.key] = SourceRow(
                self.source_list, entry, self.colors, self._remove_source
            )
        self._rebuild_meter_rows()
        self._refresh_sources_ui()
        self._repopulate_pickers()
        if log_text.strip():
            self.log_widget.configure(state="normal")
            self.log_widget.insert("1.0", log_text.rstrip("\n") + "\n")
            self.log_widget.see("end")
            self.log_widget.configure(state="disabled")
        self._update_lock_button()
        self._sync_buttons()
        self._schedule_preview()

    def _repopulate_pickers(self) -> None:
        """Comboboxen nach einem Neuaufbau mit den bekannten Geräten füllen."""
        mic = self._combos.get("mic")
        system = self._combos.get("system")
        app = self._combos.get("app")
        if mic is not None:
            mic.configure(values=[tr(label) for _id, label in self._mic_options])
            if self._mic_options and not mic.get():
                mic.current(0)
        if system is not None:
            system.configure(values=[tr(label) for _id, label in self._system_options])
            if self._system_options and not system.get():
                system.current(0)
        if app is not None and self._app_options:
            app.configure(
                state="readonly",
                values=[label for _pid, label in self._app_options],
            )
            self._add_buttons["app"].configure(state="normal")
            if not app.get():
                app.current(0)

    def _apply_config(self, saved: RecorderConfig, *, reason: str = "") -> None:
        """Neue Konfiguration übernehmen, protokollieren und neu verbinden."""
        self.config = saved
        self.api_url = saved.url
        self.session_token = saved.session_token
        self.ca_bundle = saved.ca_bundle
        self._log(
            tr("Einstellungen gespeichert: {path}").format(path=self.config_file)
        )
        if reason:
            self._log(reason)
        self._log(tr("Backend-Ziel: {url}").format(url=self.api_url))
        if self.session_token:
            self._log(
                tr("Anmeldung: Benutzerkonto {user}").format(
                    user=saved.username or ""
                ).rstrip()
            )
        else:
            self._log(
                tr("Anmeldung: keine Sitzung – bitte über „Einstellungen“ anmelden.")
            )
        if self.ca_bundle:
            self._log(tr("TLS: eigene CA aus {path}").format(path=self.ca_bundle))
        # Sperr-Einstellungen können sich im Einstellungen-Dialog geändert haben.
        self._lock = load_lock_settings(self.config_file)
        self._update_lock_button()
        self._reconnect()

    def _open_account_online(self) -> None:
        """Konto & Sicherheit gibt es nur noch online – im Browser öffnen."""
        url = f"{self.api_url.rstrip('/')}/users"
        self._log(tr("Öffne Konto-Verwaltung im Browser: {url}").format(url=url))
        try:
            webbrowser.open(url)
        except Exception as exc:  # noqa: BLE001 - Browser darf die App nicht beenden
            self._log(
                tr("Browser konnte nicht geöffnet werden: {error}").format(error=exc)
            )
            messagebox.showerror(
                tr("Browser"),
                tr(
                    "Der Browser konnte nicht geöffnet werden.\n\n"
                    "Bitte die Seite manuell öffnen:\n{url}"
                ).format(url=url),
            )

    def _update_lock_button(self) -> None:
        """Sperren-Knopf nur anbieten, wenn die App-Sperre aktiv ist."""
        button = getattr(self, "lock_button", None)
        if button is None:
            return
        button.configure(state="normal" if self._lock.enabled else "disabled")

    def _note_activity(self, _event: object = None) -> None:
        """Aktivität festhalten (Tastatur, Maus) – verschiebt die Auto-Sperre."""
        self._last_activity = time.monotonic()

    def _check_idle_lock(self) -> None:
        """Nach der eingestellten Zeit ohne Aktivität die Oberfläche sperren."""
        if self._closing or self._locked or not self._lock.enabled:
            return
        if self._lock.idle_seconds <= 0:
            return
        if time.monotonic() - self._last_activity >= self._lock.idle_seconds:
            self._lock_now(
                reason=tr("Automatisch gesperrt – bitte neu anmelden.")
            )

    def _lock_now(self, *, reason: str = "") -> None:
        """Oberfläche sperren; eine laufende Aufnahme läuft im Hintergrund weiter."""
        if self._closing or self._locked:
            return
        if not self._lock.enabled:
            messagebox.showinfo(
                tr("App-Sperre"),
                tr(
                    "Die App-Sperre ist ausgeschaltet.\n\n"
                    "Einschalten unter „Einstellungen“ → „App-Sperre“."
                ),
            )
            return
        self._locked = True
        self._log(tr("App gesperrt – Anmeldung erforderlich."))
        try:
            dialog = UnlockDialog(
                self.root,
                config=self.config,
                config_file=self.config_file,
                lock=self._lock,
                reason=reason or tr("Bitte anmelden, um fortzufahren."),
            )
            result = dialog.show()
        finally:
            self._locked = False
        if result is None:
            self._on_close()
            return
        self._note_activity()
        if result is not self.config:
            self._apply_config(result, reason=tr("Entsperrt"))
        else:
            self._log(tr("Entsperrt."))
            self._schedule_preview()

    def _reconnect(self) -> None:
        self._connected = False
        self.connect_label.configure(
            text=tr("● verbinde …"), foreground=self.colors["warn"]
        )
        self._sync_buttons()
        self._start_thread(self._connect_worker)

    def _connect_worker(self) -> None:
        api = self._client(timeout=8.0)
        try:
            try:
                health = api.health()
            except Exception as exc:  # noqa: BLE001 - Backend evtl. noch nicht gestartet
                self._post(
                    "log", tr("Backend nicht erreichbar ({error})").format(error=exc)
                )
                self._post("conn-state", (tr("starte Backend …"), "warn"))
                reason = self._start_backend()
                if reason is not None:
                    self._post("connect-failed", reason)
                    return
                health = self._wait_for_health()
                if health is None:
                    self._post("connect-failed", tr("Backend antwortet nicht"))
                    return
            self._post(
                "log",
                tr("Backend verbunden: {status} ({url})").format(
                    status=health.get("status"), url=self.api_url
                ),
            )
            self._post("connect-ok", self.api_url)
        finally:
            api.close()

    def _run_streaming(
        self, command: list[str], *, timeout: float = BACKEND_START_TIMEOUT
    ) -> tuple[int, list[str]]:
        """Befehl ausführen und jede Zeile **sofort** ins Protokoll schreiben.

        Vorher wurde die Ausgabe erst nach dem Ende angezeigt – beim ersten
        Image-Build (mehrere Minuten) sah das wie ein Hänger aus.
        """
        self._post("log", "$ " + " ".join(command))
        try:
            process = subprocess.Popen(
                command,
                cwd=str(self.project_root) if self.project_root else None,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
            )
        except OSError as exc:
            raise RuntimeError(
                tr("Befehl nicht ausführbar: {command} ({error})").format(
                    command=command[0], error=exc
                )
            ) from exc
        lines: list[str] = []
        started = time.monotonic()
        stream = process.stdout
        try:
            if stream is not None:
                for raw in stream:
                    line = raw.rstrip("\r\n")
                    if line.strip():
                        lines.append(line)
                        self._post("log", "  " + line)
                    if time.monotonic() - started > timeout:
                        self._post(
                            "log",
                            tr("Zeitlimit von {seconds} s erreicht – breche Start ab.").format(
                                seconds=int(timeout)
                            ),
                        )
                        process.kill()
                        break
            process.wait(timeout=30)
        finally:
            if stream is not None:
                stream.close()
        return int(process.returncode or 0), lines

    def _start_backend(self) -> str | None:
        """Lokales Backend starten: ``None`` = ok, sonst der Grund für die Anzeige.

        Der Grund landet im roten Status oben („nicht verbunden – …“) und im
        Protokoll, damit man ohne Rätselraten sieht, was fehlt.
        """
        command = backend_start_command(self.project_root)
        if command is None:
            reason = tr(
                "Backend nicht erreichbar und kein lokaler Projektordner – bitte auf "
                "dem Server starten ({url})"
            ).format(url=self.api_url)
            self._post("log", reason)
            return reason
        try:
            code, lines = self._run_streaming(command)
        except RuntimeError as exc:
            self._post("log", str(exc))
            return str(exc)
        if code != 0:
            hint = backend_failure_hint("\n".join(lines))
            reason = tr("Backend-Start fehlgeschlagen (Code {code})").format(code=code)
            if hint:
                reason += f" – {hint}"
            self._post("log", reason)
            diagnostics.log("Backend-Start fehlgeschlagen:\n" + "\n".join(lines[-40:]))
            return reason
        self._post("log", tr("Backend-Start abgeschlossen – warte auf Antwort …"))
        return None

    def _wait_for_health(self) -> dict[str, Any] | None:
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline and not self._closing:
            api = self._client(timeout=5.0)
            try:
                return api.health()
            except Exception:  # noqa: BLE001 - warten und erneut versuchen
                time.sleep(1.5)
            finally:
                api.close()
        return None

    def _set_connected(self, connected: bool, detail: str) -> None:
        self._connected = connected
        if connected:
            self.connect_label.configure(
                text=tr("● verbunden – {detail}").format(detail=detail),
                foreground=self.colors["ok"],
            )
        else:
            self.connect_label.configure(
                text=tr("● nicht verbunden – {detail}").format(detail=detail),
                foreground=self.colors["bad"],
            )
            if self._recording:
                self._log(
                    tr("Hinweis: Aufnahme läuft weiter, Uploads werden erneut versucht.")
                )
        self._sync_buttons()

    def _open_session(self) -> None:
        if not self._last_session_id:
            return
        webbrowser.open(f"{self.api_url}/sessions/{self._last_session_id}")

    # -- Ereignisse und Hilfen ------------------------------------------------
    def _post(self, kind: str, payload: Any) -> None:
        self._events.put((kind, payload))

    def _start_thread(self, target: Callable[..., None], *args: Any) -> threading.Thread:
        thread = threading.Thread(target=target, args=args, daemon=True)
        thread.start()
        return thread

    def _poll(self) -> None:
        try:
            while True:
                kind, payload = self._events.get_nowait()
                try:
                    self._handle_event(kind, payload)
                except Exception:  # noqa: BLE001 - ein Fehler darf die UI nicht einfrieren
                    self._log(
                        tr("Interner Fehler bei '{kind}': {error}").format(
                            kind=kind,
                            error=traceback.format_exc(limit=3).strip().splitlines()[-1],
                        )
                    )
        except queue.Empty:
            pass
        try:
            self._update_timer()
        except Exception:  # noqa: BLE001 - Timer darf die Schleife nicht stoppen
            pass
        finally:
            # Immer neu planen: sonst steht die Oberfläche komplett (Timer, Pegel, Log).
            if not self._closing:
                # Nach langer Untätigkeit sperren (Aufnahme läuft weiter).
                self._check_idle_lock()
            if not self._closing:
                self._poll_job = self.root.after(POLL_MS, self._poll)

    def _handle_event(self, kind: str, payload: Any) -> None:
        if kind == "log":
            self._log(str(payload))
        elif kind == "levels":
            levels = {str(key): float(value) for key, value in dict(payload).items()}
            for key, rms in levels.items():
                identity = self._meter_rows.get(key, key)
                row = self._rows.get(identity)
                if row is not None:
                    row.set_level(rms)
            self._apply_easy_levels(levels)
        elif kind == "easy-defaults":
            self._apply_easy_defaults(payload)
        elif kind == "devices":
            groups, detail = payload
            self._apply_devices(dict(groups), str(detail))
        elif kind == "apps":
            available, detail, entries = payload
            self._apply_apps(bool(available), str(detail), list(entries))
        elif kind == "record-done":
            self._finish_recording(dict(payload))
        elif kind == "record-error":
            self._fail_recording(str(payload))
        elif kind == "connect-ok":
            self._set_connected(True, str(payload))
        elif kind == "connect-failed":
            self._log(str(payload))
            self._set_connected(False, str(payload))
        elif kind == "conn-state":
            text, color_name = payload
            self.connect_label.configure(
                text=text, foreground=self.colors.get(str(color_name), self.colors["warn"])
            )

    def _set_state(self, text: str, color: str) -> None:
        self.state_label.configure(text=text, foreground=color)

    def _log(self, message: str) -> None:
        if self._closing:
            return
        self.log_widget.configure(state="normal")
        self.log_widget.insert("end", f"[{time.strftime('%H:%M:%S')}] {message}\n")
        self.log_widget.see("end")
        self.log_widget.configure(state="disabled")

    def _report_callback_error(
        self, exc_type: type, exc_value: BaseException, exc_tb: object
    ) -> None:
        """Tkinter-Fehler sichtbar machen (Log + Datei + stderr).

        Ohne diese Behandlung landen Fehler in Callbacks nur auf stderr – unter
        ``pythonw`` unsichtbar, und die Oberfläche wirkt „eingefroren".
        """
        text = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
        try:
            self._log(
                tr("FEHLER (intern): {error}").format(
                    error=text.strip().splitlines()[-1]
                )
            )
        except Exception:  # noqa: BLE001 - Log darf nicht erneut scheitern
            pass
        try:
            (self.data_root / "gui-error.log").write_text(text, encoding="utf-8")
        except OSError:
            pass
        diagnostics.log("Fehler im Callback: " + text.strip().replace("\n", " | "))

    def _on_close(self) -> None:
        if self._recording or self._finishing:
            if not messagebox.askyesno(
                tr("Aufnahme läuft"),
                tr("Aufnahme beenden und Verarbeitung starten?"),
            ):
                return
            self._closing = True
            recorder, self._recorder = self._recorder, None
            if recorder is not None:
                recorder.request_resume()
                recorder.request_stop()
            if self._worker is not None:
                self._worker.join(timeout=10.0)
        self._closing = True
        for job in (self._poll_job, self._preview_job):
            if job is not None:
                try:
                    self.root.after_cancel(job)
                except tk.TclError:
                    pass
        self._poll_job = None
        self._preview_job = None
        self._stop_preview()
        self.root.destroy()


def _set_window_icon(root: tk.Tk) -> None:
    """Fenster- und Taskleisten-Symbol aus dem mitgelieferten Logo setzen."""
    asset = Path(__file__).resolve().parent / "assets" / "logo.png"
    if not asset.is_file():
        diagnostics.log(f"Logo fehlt: {asset}")
        return
    try:
        # Referenz am Fenster halten – Tk gibt das Bild sonst wieder frei.
        image = tk.PhotoImage(file=str(asset))
        root.iconphoto(True, image)
        root._smemo_icon = image  # type: ignore[attr-defined]
        diagnostics.log(f"Fenster-Symbol: {asset}")
    except Exception as exc:  # noqa: BLE001 - fehlendes Logo darf nichts verhindern
        diagnostics.log(f"Fenster-Symbol nicht gesetzt: {exc}")


def main(argv: list[str] | None = None) -> int:
    """Startet die Tkinter-Oberfläche (Rückgabecode für die Kommandozeile).

    Beim **ersten Start** (keine Server-Adresse bekannt) erscheint die Einrichtung;
    ``--settings`` öffnet sie erneut. Vom Launcher gestartet kommt die Adresse über
    die Umgebung (``SMEMO_API``) – dann entfällt der Dialog.

    Jeder Start wird protokolliert (``client.log`` im Benutzerprofil): unter
    ``pythonw`` (Startmenü) gibt es keine Konsole, ein stiller Abbruch wäre sonst
    nicht nachvollziehbar.
    """
    diagnostics.install_stream_redirect()
    diagnostics.install_excepthooks()
    try:
        return _start(list(argv or []))
    except BaseException as exc:  # noqa: BLE001 - Startfehler sichtbar machen
        details = diagnostics.log_exception("Startfehler", exc)
        lines = [line.strip() for line in details.strip().splitlines() if line.strip()]
        summary = "\n".join(lines[-4:]) if lines else str(exc)
        diagnostics.show_error("Smemo Aufnahme startet nicht", summary)
        return 1


def _start(options: list[str]) -> int:
    diagnostics.log(
        "Start: Python {} ({}), argv={}, cwd={}".format(
            sys.version.split()[0], sys.executable, options, Path.cwd()
        )
    )
    preview = "--no-preview" not in options
    force_settings = "--settings" in options

    config_file = config_path()
    for index, value in enumerate(options):
        if value == "--config" and index + 1 < len(options):
            config_file = Path(options[index + 1]).expanduser()
        elif value.startswith("--config="):
            config_file = Path(value.split("=", 1)[1]).expanduser()

    config = resolve_config(config_file)
    project_root = find_project_root()
    if not config.url and project_root is not None:
        # Entwicklung im Projektordner: .env liefert den Port.
        env_settings = read_env_file(project_root / ".env")
        port = env_settings.get("SMEMO_PORT", "").strip() or "8080"
        config = replace(config, url=f"http://127.0.0.1:{port}")
    # Sprache/Design vor allen Dialogen anwenden (Einstellungen im Profil).
    data_root = project_root or default_config_dir()
    prefs_path = preferences_path(data_root)
    preferences = load_preferences(prefs_path)
    set_language(preferences.get("language", "de"))
    theme_pref = normalize_theme(preferences.get("theme", "system"))
    diagnostics.log(
        f"Konfiguration: {config_file} (Quelle {config.source}, "
        f"Adresse {config.url or '—'}, Anmeldung "
        f"{'Benutzerkonto ' + config.username if config.username else 'offen'})"
    )

    try:
        root = tk.Tk()
    except tk.TclError as exc:
        diagnostics.log(f"Tkinter nicht verfügbar: {exc}")
        diagnostics.show_error(
            tr("Smemo Aufnahme startet nicht"),
            tr("Tkinter nicht verfügbar: {error}").format(error=exc),
        )
        return 1
    diagnostics.log("Tkinter gestartet")
    _set_window_icon(root)
    try:
        configure_theme(root, mode=theme_pref)
    except Exception:  # noqa: BLE001 - Theme darf den Start nicht verhindern
        pass

    first_run = needs_setup(config)
    just_configured = False
    if first_run or force_settings:
        root.withdraw()
        saved = RecorderSetupDialog(
            root,
            config=config,
            config_file=config_file,
            first_run=first_run,
            preferences_path=prefs_path,
            recordings_path=(
                recordings_dir() if project_root is None else project_root / "recordings"
            ),
        ).show()
        if saved is None and first_run:
            root.destroy()
            diagnostics.log("Einrichtung abgebrochen – kein Start ohne Server-Adresse.")
            diagnostics.stderr_write(
                "Einrichtung abgebrochen – ohne Server-Adresse kann das Programm "
                "nicht aufnehmen."
            )
            return 1
        just_configured = saved is not None
        config = saved or config
        root.deiconify()
        diagnostics.log(f"Einrichtung gespeichert: {config_file}")

    # App-Sperre: Beim Start anmelden (schützt die gespeicherte Sitzung).
    # Direkt nach der Einrichtung wurde gerade angemeldet – dann nicht erneut.
    lock = load_lock_settings(config_file)
    if not just_configured and lock.enabled and config.url:
        root.withdraw()
        diagnostics.log("App-Sperre aktiv – Anmeldung erforderlich.")
        unlocked = UnlockDialog(
            root,
            config=config,
            config_file=config_file,
            lock=lock,
            reason=tr("Bitte anmelden, um Smemo zu entsperren."),
        ).show()
        if unlocked is None:
            root.destroy()
            diagnostics.log("Entsperren abgebrochen – kein Start.")
            return 1
        config = unlocked
        root.deiconify()
        diagnostics.log("Start entsperrt.")

    SmemoGui(root, preview=preview, config=config, config_file=config_file)
    diagnostics.log("Fenster aufgebaut – Ereignisschleife läuft")
    root.mainloop()
    diagnostics.log("Fenster geschlossen")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
