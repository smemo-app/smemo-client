"""Erst-Einrichtung des eigenständigen Aufnahme-Clients.

Beim ersten Start (oder über „Einstellungen") werden **Server-Adresse** und
**Benutzerkonto** abgefragt:

* **Benutzerkonto** – Benutzername + Passwort. Gespeichert wird nur die
  Anmelde-Sitzung (Bearer), **nie** das Passwort. Bei aktivierter 2FA wird
  zusätzlich der 6-stellige TOTP-Code abgefragt (ebenfalls nicht gespeichert).
  Ein gemeinsamer Zugangs-/API-Token existiert nicht mehr.

Die Dialogführung ist von der Logik getrennt (``build_config`` /
``probe_connection``), damit beides ohne Fenster testbar ist.
"""

from __future__ import annotations

import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any, Callable

from .api import SmemoApiClient, SmemoApiError
from .applock import (
    LockSettings,
    build_lock_settings,
    load_lock_settings,
    lock_settings_changed,
    save_lock_settings,
)
from .devicelogin import DeviceLoginDialog
from .easymode import load_preferences, save_preferences
from .i18n import (
    LANGUAGE_CODES as UI_LANGUAGE_CODES,
    LANGUAGE_LABELS as UI_LANGUAGE_LABELS,
    LANGUAGE_NAMES as UI_LANGUAGE_NAMES,
    get_language,
    tr,
)
from .recordings_crypto import (
    RecordingCryptoError,
    is_sealed,
    recording_files,
    seal_file,
    unseal_file,
)
from .settings import (
    RecorderConfig,
    config_path,
    normalize_server_url,
    save_config,
)
from .theme import THEME_CODES, normalize_theme, theme_labels
from typing import Any

ApiFactory = Callable[..., SmemoApiClient]


def _client(
    factory: ApiFactory | None,
    url: str,
    session_token: str = "",
    ca_bundle: str = "",
) -> SmemoApiClient:
    make = factory or SmemoApiClient
    return make(
        url, session_token=session_token, timeout=8.0, ca_bundle=ca_bundle
    )


def _checked_ca_bundle(value: str) -> str:
    """CA-Datei prüfen (Pfad) – leer bedeutet: System-/Standardzertifikate."""
    text = (value or "").strip()
    if not text:
        return ""
    path = Path(text).expanduser()
    if not path.is_file():
        raise ValueError(tr("CA-Datei nicht gefunden: {path}").format(path=path))
    return str(path)


def build_config(
    *,
    url: str,
    username: str = "",
    password: str = "",
    totp: str = "",
    ca_bundle: str = "",
    encrypt_recordings: bool = False,
    session_token: str = "",
    api_factory: ApiFactory | None = None,
) -> RecorderConfig:
    """Eingaben prüfen und in eine speicherbare Konfiguration überführen.

    Der Client arbeitet ausschließlich mit einem **Benutzerkonto**: Benutzername
    und Passwort sind Pflicht. Angemeldet wird sofort; gespeichert wird die
    Sitzung, **nie** das Passwort. ``session_token`` wird genutzt, wenn die
    Sitzung bereits vorliegt (z. B. beim erneuten Speichern der Einstellungen) –
    dann entfällt die erneute Anmeldung. ``ca_bundle`` ist ein optionaler Pfad zu
    einer PEM-Datei (nur bei eigenem Server-Zertifikat nötig).
    ``encrypt_recordings`` verschlüsselt künftige lokale Aufnahmen. ``totp`` ist
    der optionale 6-stellige 2FA-Code (nur bei aktivierter
    Zwei-Faktor-Authentifizierung des Benutzerkontos).
    """
    address = normalize_server_url(url)
    username = (username or "").strip()
    password = password or ""
    totp = (totp or "").strip()
    existing_session = (session_token or "").strip()
    ca_bundle = _checked_ca_bundle(ca_bundle)
    if not username:
        raise ValueError(
            tr(
                "Bitte den Benutzernamen eingeben – der Client meldet sich mit einem "
                "Benutzerkonto an."
            )
        )
    if existing_session:
        return RecorderConfig(
            url=address,
            username=username,
            session_token=existing_session,
            ca_bundle=ca_bundle,
            encrypt_recordings=bool(encrypt_recordings),
            source="file",
        )
    if not password:
        raise ValueError(
            tr(
                "Bitte das Passwort zum Benutzernamen eingeben (wird nicht gespeichert)."
            )
        )
    api = _client(api_factory, address, ca_bundle=ca_bundle)
    try:
        api.login(username, password, totp=totp or None)
        session_token = api.session_token
    except SmemoApiError as exc:
        raise ValueError(
            tr("Anmeldung fehlgeschlagen: {error}").format(error=exc)
        ) from exc
    finally:
        api.close()
    return RecorderConfig(
        url=address,
        username=username,
        session_token=session_token,
        ca_bundle=ca_bundle,
        encrypt_recordings=bool(encrypt_recordings),
        source="file",
    )


def probe_connection(
    config: RecorderConfig,
    *,
    password: str = "",
    api_factory: ApiFactory | None = None,
) -> tuple[bool, str]:
    """Server prüfen: erreichbar? Zugang gültig? Wer ist angemeldet?"""
    if not config.url:
        return False, tr("Keine Server-Adresse angegeben.")
    api = _client(api_factory, config.url, config.session_token, config.ca_bundle)
    try:
        health = api.health()
        if password and config.username:
            api.login(config.username, password)
        me = api.me()
        user = me.get("user") or {}
        detail = tr("Status {status}").format(status=health.get("status") or "ok")
        who = str(user.get("username") or config.username or "")
        if me.get("authenticated") and who:
            role = str(user.get("role") or "")
            detail += tr(" – angemeldet als {user}").format(user=who) + (
                f" ({role})" if role else ""
            )
            return True, detail
        if me.get("authenticated"):
            return True, detail + tr(" – Zugang gültig")
        return False, detail + tr(" – nicht angemeldet, bitte neu anmelden.")
    except SmemoApiError as exc:
        return False, str(exc)
    finally:
        api.close()


def persist_lock_and_config(
    config: RecorderConfig,
    *,
    lock: LockSettings | None = None,
    lock_changed: bool = False,
    config_file: Any = None,
) -> Path:
    """Konfiguration (Sitzung) speichern und – falls geändert – die Sperr-Einstellungen.

    Wird sowohl nach dem Passwort-Login (``_save``) als auch nach der
    Geräte-Code-Anmeldung (``_device_login``) genutzt: Die Browser-Bestätigung
    gilt damit ebenfalls als Bestätigung für Sperr-Änderungen – so können auch
    **passwortlose** Konten die Sperre ändern. Beide Schreibvorgänge ergänzen
    sich in der geschützten Ablage, nichts überschreibt sich.
    """
    target = save_config(config, config_file)
    if lock_changed and lock is not None:
        save_lock_settings(lock, config_file)
    return target


class RecorderSetupDialog:
    """Modaler Einrichtungsdialog für Adresse und Zugang.

    ``show()`` liefert die gespeicherte Konfiguration oder ``None`` (abgebrochen).
    """

    def __init__(
        self,
        root: tk.Tk,
        *,
        config: RecorderConfig | None = None,
        config_file: Any = None,
        api_factory: ApiFactory | None = None,
        first_run: bool = False,
        preferences_path: Path | None = None,
        recordings_path: Path | None = None,
    ) -> None:
        self.root = root
        self.config_file = config_file or config_path()
        self.api_factory = api_factory
        self.first_run = first_run
        self.preferences_path = (
            Path(preferences_path) if preferences_path else None
        )
        self.recordings_path = Path(recordings_path) if recordings_path else None
        self.result: RecorderConfig | None = None
        self._busy = False
        self._queue: list[tuple[str, Any]] = []
        self._job: str | None = None
        self._batch_cancel = False

        current = config or RecorderConfig()
        self.url_var = tk.StringVar(value=current.url or "http://127.0.0.1:8080")
        self.user_var = tk.StringVar(value=current.username)
        self.password_var = tk.StringVar()
        self.totp_var = tk.StringVar()
        self.ca_var = tk.StringVar(value=current.ca_bundle)
        self.encrypt_var = tk.BooleanVar(value=bool(current.encrypt_recordings))
        #: Ausgangszustand – entscheidet, ob alle Aufnahmen umgestellt werden.
        self._encrypt_current = bool(current.encrypt_recordings)
        # Sprache/Design (Darstellung) – in den GUI-Einstellungen gespeichert.
        self._preferences = (
            load_preferences(self.preferences_path) if self.preferences_path else {}
        )
        language = str(self._preferences.get("language") or get_language())
        self.language_var = tk.StringVar(
            value=UI_LANGUAGE_NAMES.get(language, UI_LANGUAGE_LABELS[0])
        )
        theme = normalize_theme(self._preferences.get("theme", "system"))
        self._theme_label_by_code = dict(zip(THEME_CODES, theme_labels()))
        self.theme_var = tk.StringVar(
            value=self._theme_label_by_code.get(theme, self._theme_label_by_code["system"])
        )
        # Beim erneuten Speichern die bestehende Sitzung behalten, wenn weder
        # Benutzername noch Passwort geändert wurden (kein erneutes Anmelden).
        self._current_user = current.username
        self._current_session = current.session_token
        # App-Sperre (liegt in der geschützten Ablage, nicht in recorder.json).
        self._lock_current = load_lock_settings(self.config_file)
        self.lock_var = tk.BooleanVar(value=self._lock_current.enabled)
        self.pin_var = tk.StringVar()
        self.pin_confirm_var = tk.StringVar()
        self.clear_pin_var = tk.BooleanVar(value=False)

        # STT-Einstellungen (können per API on-the-fly geändert werden)
        self._stt_settings_dirty = False
        self.stt_vad_min_silence_ms = tk.IntVar(
            value=self._preferences.get("whisper_vad_min_silence_ms", 500)
        )
        self.stt_vad_speech_pad_ms = tk.IntVar(
            value=self._preferences.get("whisper_vad_speech_pad_ms", 200)
        )
        self.stt_refine = tk.BooleanVar(
            value=self._preferences.get("stt_refine", False)
        )
        self.stt_postprocess = tk.BooleanVar(
            value=self._preferences.get("stt_postprocess", False)
        )
        self.stt_language = tk.StringVar(
            value=self._preferences.get("whisper_language", "")
        )

        self._build(first_run=first_run, source=current.source)

    # -- Aufbau --------------------------------------------------------------
    def _build(self, *, first_run: bool, source: str) -> None:
        dialog = tk.Toplevel(self.root)
        self._dialog = dialog
        dialog.title(
            tr("Smemo Aufnahme – Einrichtung")
            if first_run
            else tr("Smemo Aufnahme – Einstellungen")
        )
        dialog.resizable(False, False)
        # Nur an das Hauptfenster hängen, wenn es sichtbar ist: ein ``transient``
        # auf ein zurückgezogenes Fenster kann den Dialog hinter andere Fenster
        # schieben ("es passiert nichts").
        if self.root.winfo_viewable():
            try:
                dialog.transient(self.root)
            except tk.TclError:
                pass

        body = ttk.Frame(dialog, padding=18)
        body.pack(fill="both", expand=True)
        row = 0
        ttk.Label(
            body,
            text=tr("Willkommen bei Smemo") if first_run else tr("Verbindung des Aufnahme-Clients"),
            font=("Segoe UI Semibold", 13),
        ).grid(row=row, column=0, columnspan=2, sticky="w")
        row += 1
        ttk.Label(
            body,
            text=(
                tr(
                    "Einmalig eintragen: Adresse des Servers und Zugang. "
                    "Danach startet das Programm direkt."
                )
                if first_run
                else tr("Diese Angaben gelten für dieses Benutzerkonto auf diesem Rechner.")
            ),
            wraplength=520,
            justify="left",
        ).grid(row=row, column=0, columnspan=2, sticky="w", pady=(4, 14))
        row += 1

        ttk.Label(body, text=tr("Server-Adresse")).grid(row=row, column=0, sticky="w")
        url_entry = ttk.Entry(body, textvariable=self.url_var, width=42)
        url_entry.grid(row=row, column=1, sticky="we", pady=3)
        row += 1
        ttk.Label(
            body,
            text=tr("z. B. http://192.168.1.20:8080 (oder https://… hinter Caddy)"),
        ).grid(row=row, column=1, sticky="w")
        row += 1

        ttk.Separator(body, orient="horizontal").grid(
            row=row, column=0, columnspan=2, sticky="we", pady=(12, 8)
        )
        row += 1
        ttk.Label(body, text=tr("Benutzername")).grid(row=row, column=0, sticky="w", pady=3)
        self.user_entry = ttk.Entry(body, textvariable=self.user_var, width=42)
        self.user_entry.grid(row=row, column=1, sticky="we", pady=3)
        row += 1

        ttk.Label(body, text=tr("Passwort")).grid(row=row, column=0, sticky="w", pady=3)
        self.password_entry = ttk.Entry(
            body, textvariable=self.password_var, width=42, show="•"
        )
        self.password_entry.grid(row=row, column=1, sticky="we", pady=3)
        row += 1

        ttk.Label(body, text=tr("2FA-Code")).grid(row=row, column=0, sticky="w", pady=3)
        self.totp_entry = ttk.Entry(body, textvariable=self.totp_var, width=42)
        self.totp_entry.grid(row=row, column=1, sticky="we", pady=3)
        row += 1
        ttk.Label(
            body,
            text=tr(
                "Der Client meldet sich mit einem Benutzerkonto an. Optional: nur bei "
                "aktivierter 2FA nötig (6-stelliger Code aus der Authenticator-App). "
                "Passwort und Code werden nicht gespeichert – nur die Sitzung."
            ),
            wraplength=520,
            justify="left",
        ).grid(row=row, column=0, columnspan=2, sticky="w")
        row += 1

        # TLS: nur bei eigenem Server-Zertifikat nötig (öffentliche Zertifikate
        # vertraut der Client über den System-Speicher).
        ttk.Label(body, text=tr("CA-Datei")).grid(
            row=row, column=0, sticky="w", pady=(10, 3)
        )
        ca_row = ttk.Frame(body)
        ca_row.grid(row=row, column=1, sticky="we", pady=(10, 3))
        self.ca_entry = ttk.Entry(ca_row, textvariable=self.ca_var)
        self.ca_entry.pack(side="left", fill="x", expand=True)
        self.ca_button = ttk.Button(
            ca_row, text=tr("Datei wählen …"), width=14, command=self._choose_ca
        )
        self.ca_button.pack(side="left", padx=(6, 0))
        row += 1
        ttk.Label(
            body,
            text=tr(
                "Optional: leer = öffentliche Zertifikate (System-Speicher). Nur bei "
                "eigener CA eintragen (smemo-ca.crt oder Kombi-Bundle)."
            ),
            wraplength=420,
            justify="left",
        ).grid(row=row, column=1, sticky="w")
        row += 1

        # Darstellung: Sprache und Design der Oberfläche.
        ttk.Separator(body, orient="horizontal").grid(
            row=row, column=0, columnspan=2, sticky="we", pady=(12, 6)
        )
        row += 1
        ttk.Label(body, text=tr("Darstellung"), font=("Segoe UI Semibold", 11)).grid(
            row=row, column=0, columnspan=2, sticky="w"
        )
        row += 1
        ttk.Label(body, text=tr("Oberflächensprache")).grid(
            row=row, column=0, sticky="w", pady=3
        )
        appearance_row = ttk.Frame(body)
        appearance_row.grid(row=row, column=1, sticky="w", pady=3)
        ttk.Combobox(
            appearance_row,
            textvariable=self.language_var,
            values=UI_LANGUAGE_LABELS,
            state="readonly",
            width=14,
        ).pack(side="left")
        ttk.Label(appearance_row, text=tr("Design")).pack(side="left", padx=(12, 4))
        ttk.Combobox(
            appearance_row,
            textvariable=self.theme_var,
            values=theme_labels(),
            state="readonly",
            width=12,
        ).pack(side="left")
        row += 1

        self.encrypt_check = ttk.Checkbutton(
            body,
            text=tr("Lokale Aufnahmen verschlüsseln (AES-256-GCM)"),
            variable=self.encrypt_var,
        )
        self.encrypt_check.grid(row=row, column=0, columnspan=2, sticky="w", pady=(10, 0))
        row += 1
        ttk.Label(
            body,
            text=tr(
                "Empfohlen auf geteilten Geräten. Beim Aktivieren werden vorhandene "
                "Aufnahmen verschlüsselt, beim Deaktivieren entschlüsselt – jeweils nach "
                "Rückfrage. Die Wiedergabe verschlüsselter Aufnahmen ist dann nur über "
                "„smemo-client recordings open <datei>“ möglich."
            ),
            wraplength=520,
            justify="left",
        ).grid(row=row, column=0, columnspan=2, sticky="w")
        row += 1

        # App-Sperre: schützt die gespeicherte Sitzung beim Start und nach
        # Inaktivität. Änderungen hier werden mit dem Passwort bestätigt.
        ttk.Separator(body, orient="horizontal").grid(
            row=row, column=0, columnspan=2, sticky="we", pady=(12, 6)
        )
        row += 1
        ttk.Label(body, text=tr("App-Sperre"), font=("Segoe UI Semibold", 11)).grid(
            row=row, column=0, columnspan=2, sticky="w"
        )
        row += 1
        ttk.Checkbutton(
            body,
            text=tr("Beim Start und nach Inaktivität sperren (empfohlen)"),
            variable=self.lock_var,
        ).grid(row=row, column=0, columnspan=2, sticky="w", pady=(4, 0))
        row += 1
        ttk.Label(
            body,
            text=tr(
                "Nach 4 Stunden ohne Aktivität wird gesperrt; eine laufende Aufnahme "
                "läuft im Hintergrund weiter. Entsperrt wird mit dem Passwort oder – "
                "falls gesetzt – mit der PIN. Änderungen werden mit dem Passwort oder – "
                "bei passwortlosen Konten – über die Browser-Anmeldung (Geräte-Code) "
                "bestätigt; sie lassen sich nicht über eine Datei umgehen."
            ),
            wraplength=520,
            justify="left",
        ).grid(row=row, column=0, columnspan=2, sticky="w", pady=(2, 0))
        row += 1

        self.pin_state_label = ttk.Label(
            body,
            text=(
                tr("Aktuell: PIN gesetzt.")
                if self._lock_current.pin_set
                else tr("Aktuell: keine PIN gesetzt.")
            ),
            wraplength=520,
            justify="left",
        )
        self.pin_state_label.grid(row=row, column=0, columnspan=2, sticky="w", pady=(6, 0))
        row += 1

        ttk.Label(body, text=tr("PIN (optional, min. 6 Ziffern)")).grid(
            row=row, column=0, sticky="w", pady=(6, 2)
        )
        self.pin_entry = ttk.Entry(body, textvariable=self.pin_var, show="•", width=42)
        self.pin_entry.grid(row=row, column=1, sticky="we", pady=(6, 2))
        row += 1
        ttk.Label(body, text=tr("PIN wiederholen")).grid(
            row=row, column=0, sticky="w", pady=2
        )
        ttk.Entry(body, textvariable=self.pin_confirm_var, show="•", width=42).grid(
            row=row, column=1, sticky="we", pady=2
        )
        row += 1
        ttk.Checkbutton(
            body, text=tr("PIN entfernen"), variable=self.clear_pin_var
        ).grid(row=row, column=0, columnspan=2, sticky="w", pady=(2, 0))
        row += 1

        self.status = ttk.Label(body, text="", wraplength=520, justify="left")
        self.status.grid(row=row, column=0, columnspan=2, sticky="w", pady=(10, 0))
        row += 1
        # --- STT-Einstellungen (on-the-fly per API änderbar) ---
        ttk.Separator(body, orient="horizontal").grid(
            row=row, column=0, columnspan=2, sticky="we", pady=(6, 3)
        )
        row += 1
        ttk.Label(body, text=tr("Spracherkennung-Einstellungen")).grid(
            row=row, column=0, columnspan=2, sticky="w", pady=(3, 0)
        )
        row += 1
        ttk.Label(body, text=tr("VAD: Minimale Stille (ms)")).grid(
            row=row, column=0, sticky="w", pady=2
        )
        ttk.Entry(body, textvariable=self.stt_vad_min_silence_ms, width=8).grid(
            row=row, column=1, sticky="w", pady=2
        )
        row += 1
        ttk.Label(body, text=tr("VAD: Sprach-Padding (ms)")).grid(
            row=row, column=0, sticky="w", pady=2
        )
        ttk.Entry(body, textvariable=self.stt_vad_speech_pad_ms, width=8).grid(
            row=row, column=1, sticky="w", pady=2
        )
        row += 1
        ttk.Checkbutton(
            body, text=tr("Zweiten Transkriptions-Durchgang aktivieren (refine)"),
            variable=self.stt_refine,
        ).grid(row=row, column=0, columnspan=2, sticky="w", pady=2)
        row += 1
        ttk.Checkbutton(
            body, text=tr("LLM-Nachbearbeitung nach Transkription aktivieren"),
            variable=self.stt_postprocess,
        ).grid(row=row, column=0, columnspan=2, sticky="w", pady=2)
        row += 1
        ttk.Label(body, text=tr("Sprache")).grid(row=row, column=0, sticky="w", pady=2)
        ttk.Combobox(
            body,
            textvariable=self.stt_language,
            values=["", "de", "en"],
            state="readonly",
            width=6,
        ).grid(row=row, column=1, sticky="w", pady=2)
        row += 1
        # -----------------------------------------------------
        self.status.grid(row=row, column=0, columnspan=2, sticky="w", pady=(10, 0))
        row += 1
        # Fortschritt für das Verschlüsseln/Entschlüsseln vorhandener Aufnahmen.
        self.progress = ttk.Progressbar(
            body, mode="determinate", maximum=100, length=520
        )
        self.progress.grid(row=row, column=0, columnspan=2, sticky="we", pady=(6, 0))
        self.progress.grid_remove()
        row += 1
        self.batch_cancel_button = ttk.Button(
            body, text=tr("Abbrechen"), command=self._cancel_batch
        )
        self.batch_cancel_button.grid(
            row=row, column=0, columnspan=2, sticky="w", pady=(4, 0)
        )
        self.batch_cancel_button.grid_remove()
        row += 1

        hint = {
            "env": tr(
                "Hinweis: Diese Instanz wurde vom Launcher gestartet – dort gesetzte "
                "Werte (SMEMO_API/SMEMO_USER) haben Vorrang."
            ),
            "file": tr("Gespeichert in {path}").format(path=self.config_file),
        }.get(source, "")
        if hint:
            ttk.Label(body, text=hint, wraplength=520, justify="left").grid(
                row=row, column=0, columnspan=2, sticky="w", pady=(6, 0)
            )
            row += 1

        buttons = ttk.Frame(body)
        buttons.grid(row=row, column=0, columnspan=2, sticky="e", pady=(16, 0))
        self.test_button = ttk.Button(
            buttons, text=tr("Verbindung testen"), command=self._test
        )
        self.test_button.pack(side="left", padx=(0, 8))
        self.save_button = ttk.Button(buttons, text=tr("Speichern"), command=self._save)
        self.save_button.pack(side="left", padx=(0, 8))
        self.device_button = ttk.Button(
            buttons, text=tr("Mit Geräte-Code anmelden"), command=self._device_login
        )
        self.device_button.pack(side="left", padx=(0, 8))
        self.cancel_button = ttk.Button(
            buttons, text=tr("Abbrechen"), command=self._cancel
        )
        self.cancel_button.pack(side="left")

        dialog.protocol("WM_DELETE_WINDOW", self._cancel)
        dialog.bind("<Return>", lambda _event: self._save())
        dialog.bind("<Escape>", lambda _event: self._cancel())
        dialog.update_idletasks()
        # Mittig und im Vordergrund – der Dialog ist der einzige Weg zum Start.
        try:
            width = dialog.winfo_reqwidth()
            height = dialog.winfo_reqheight()
            x = max(0, (dialog.winfo_screenwidth() - width) // 2)
            y = max(0, (dialog.winfo_screenheight() - height) // 3)
            dialog.geometry(f"+{x}+{y}")
        except tk.TclError:
            pass
        url_entry.focus_set()

    # -- Verhalten -----------------------------------------------------------
    def _set_status(self, text: str, kind: str = "info") -> None:
        color = {"bad": "#b91c1c", "ok": "#15803d"}.get(kind, "#334155")
        self.status.configure(text=text, foreground=color)

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        state = "disabled" if busy else "normal"
        for button in (
            self.test_button,
            self.save_button,
            self.device_button,
            self.cancel_button,
        ):
            button.configure(state=state)

    def _values(self) -> dict[str, Any]:
        """Eingabefelder **im Hauptthread** lesen.

        Tk-Variablen dürfen nur aus dem Thread gelesen werden, der Tk erzeugt hat –
        sonst: ``RuntimeError: main thread is not in main loop``.
        """
        username = self.user_var.get().strip()
        # Bestehende Sitzung behalten, solange sich der Benutzer nicht ändert und
        # kein neues Passwort eingegeben wurde (kein erneutes Anmelden).
        session = (
            self._current_session
            if username and username == self._current_user and not self.password_var.get()
            else ""
        )
        # Sammle alle Einstellungen – STT-Einstellungen markieren als "dirty",
        # damit sie per API gesendet werden.
        values: dict[str, Any] = {
            "url": self.url_var.get(),
            "username": username,
            "password": self.password_var.get(),
            "totp": self.totp_var.get(),
            "ca_bundle": self.ca_var.get(),
            "encrypt_recordings": bool(self.encrypt_var.get()),
            "session_token": session,
            # STT-Einstellungen (per PATCH an den Server senden)
            "whisper_vad_min_silence_ms": self.stt_vad_min_silence_ms.get(),
            "whisper_vad_speech_pad_ms": self.stt_vad_speech_pad_ms.get(),
            "stt_refine": self.stt_refine.get(),
            "stt_postprocess": self.stt_postprocess.get(),
            "whisper_language": self.stt_language.get(),
        }
        self._stt_settings_dirty = any(
            values.get(k) != self._preferences.get(k) for k in
            ("whisper_vad_min_silence_ms", "whisper_vad_speech_pad_ms",
             "stt_refine", "stt_postprocess", "whisper_language")
        )
        return values

    def _choose_ca(self) -> None:
        """CA-Datei auswählen – nur bei eigenem Server-Zertifikat nötig."""
        current = self.ca_var.get().strip()
        start = Path(current).expanduser().parent if current else None
        try:
            chosen = filedialog.askopenfilename(
                parent=self._dialog,
                title=tr("CA-Datei wählen (smemo-ca.crt oder Kombi-Bundle)"),
                initialdir=str(start) if start and start.is_dir() else None,
                filetypes=[
                    (tr("Zertifikat/Bundle"), "*.crt *.pem *.cer"),
                    (tr("Alle Dateien"), "*.*"),
                ],
            )
        except tk.TclError:  # pragma: no cover - ohne Display
            return
        if chosen:
            self.ca_var.set(chosen)

    def _collect(self) -> RecorderConfig:
        """Eingaben prüfen (inklusive Anmeldung mit dem Benutzerkonto)."""
        return build_config(**self._values(), api_factory=self.api_factory)

    def _run(self, work: Callable[[], tuple[str, Any]]) -> None:
        """Arbeit im Hintergrund – Netzwerk darf die Oberfläche nicht blockieren."""
        if self._busy:
            return
        self._set_busy(True)
        self._set_status(tr("prüfe …"))
        self._queue.clear()
        threading.Thread(
            target=lambda: self._queue.append(work()), daemon=True
        ).start()
        self._job = self._dialog.after(120, self._poll)

    def _poll(self) -> None:
        self._job = None
        if not self._queue:
            self._job = self._dialog.after(120, self._poll)
            return
        kind, payload = self._queue.pop(0)
        self._set_busy(False)
        if kind == "test":
            ok, detail = payload
            self._set_status(str(detail), "ok" if ok else "bad")
        elif kind == "save":
            saved, detail = payload
            if saved is None:
                self._set_status(str(detail), "bad")
            else:
                self.result = saved
                self._dialog.destroy()
        else:
            self._set_status(str(payload), "bad")

    def _test(self) -> None:
        # Wichtig: Felder hier (Hauptthread) lesen, nicht im Worker.
        values = self._values()

        def work() -> tuple[str, Any]:
            try:
                config = build_config(**values, api_factory=self.api_factory)
            except ValueError as exc:
                return "test", (False, str(exc))
            except Exception as exc:  # noqa: BLE001 - Meldung statt Absturz
                return "error", str(exc)
            ok, detail = probe_connection(config, api_factory=self.api_factory)
            return "test", (ok, detail)

        self._run(work)

    def _device_login(self) -> None:
        """Passwortlose Anmeldung: Browser bestätigt den Code, App erhält die Sitzung.

        Die Browser-Bestätigung gilt zugleich als Bestätigung für Änderungen an
        der App-Sperre – so können auch passwortlose Konten sie ändern.
        """
        if self._busy:
            return
        try:
            url = normalize_server_url(self.url_var.get())
        except ValueError as exc:
            self._set_status(str(exc), "bad")
            return
        try:
            new_lock, lock_changed = self._lock_values()
        except ValueError as exc:
            self._set_status(str(exc), "bad")
            return
        config = RecorderConfig(
            url=url,
            username=self.user_var.get().strip(),
            ca_bundle=self.ca_var.get().strip(),
            encrypt_recordings=bool(self.encrypt_var.get()),
        )
        result = DeviceLoginDialog(
            self._dialog,
            config=config,
            config_file=self.config_file,
            api_factory=self.api_factory,
        ).show()
        if result is None:
            return
        try:
            persist_lock_and_config(
                result,
                lock=new_lock,
                lock_changed=lock_changed,
                config_file=self.config_file,
            )
        except OSError as exc:
            self._set_status(
                tr("Nicht gespeichert: {error}").format(error=exc), "bad"
            )
            return
        self.result = result
        self._dialog.destroy()

    def _lock_values(self) -> tuple[LockSettings, bool]:
        """Sperr-Einstellungen aus den Feldern lesen (nur im Hauptthread)."""
        new = build_lock_settings(
            enabled=bool(self.lock_var.get()),
            pin=self.pin_var.get(),
            pin_confirm=self.pin_confirm_var.get(),
            current=self._lock_current,
            clear_pin=bool(self.clear_pin_var.get()),
        )
        return new, lock_settings_changed(self._lock_current, new)

    def _save(self) -> None:
        # Wichtig: Felder hier (Hauptthread) lesen, nicht im Worker.
        values = self._values()
        try:
            new_lock, lock_changed = self._lock_values()
        except ValueError as exc:
            self._set_status(str(exc), "bad")
            return
        # Änderungen an der Sperre werden mit dem Passwort bestätigt: ohne
        # Passwort bleibt die Sperre unverändert – so lässt sie sich nicht über
        # eine Konfigurationsdatei umgehen. Passwortlose Konten bestätigen über
        # "Mit Geräte-Code anmelden" (Browser-Anmeldung).
        if lock_changed and not values["password"]:
            self._set_status(
                tr(
                    "Sperr-Einstellungen ändern: bitte das Passwort eingeben oder "
                    "„Mit Geräte-Code anmelden“ verwenden (passwortlose Konten)."
                ),
                "bad",
            )
            return

        # Verschlüsselung umgeschaltet? Dann erst alle vorhandenen Aufnahmen
        # umstellen (nach Rückfrage). Bei Abbruch bleibt die Einstellung wie sie
        # war – die übrigen Änderungen werden trotzdem gespeichert.
        if self._maybe_convert_recordings():
            values["encrypt_recordings"] = bool(self.encrypt_var.get())
        else:
            self.encrypt_var.set(self._encrypt_current)
            values["encrypt_recordings"] = self._encrypt_current
        # Darstellung (Sprache/Design) speichern – gilt auch ohne neue Verbindung.
        self._save_appearance()

        # STT-Einstellungen per API on-the-fly aktualisieren, wenn sie sich
        # geändert haben (vor dem eigentlichen Speichern, damit der Server die
        # neuen Werte bereits beim nächsten Einsatz bereithält).
        stt_patch_payload: dict[str, Any] = {}
        if self._stt_settings_dirty:
            stt_patch_payload = {
                "whisper_vad_min_silence_ms": self.stt_vad_min_silence_ms.get(),
                "whisper_vad_speech_pad_ms": self.stt_vad_speech_pad_ms.get(),
                "stt_refine": self.stt_refine.get(),
                "stt_postprocess": self.stt_postprocess.get(),
                "whisper_language": self.stt_language.get() or None,
            }
            # Filtere None-Werte und leere Strings heraus
            stt_patch_payload = {k: v for k, v in stt_patch_payload.items() if v is not None and v != ""}

        def work() -> tuple[str, Any]:
            try:
                config = build_config(**values, api_factory=self.api_factory)
            except ValueError as exc:
                return "save", (None, str(exc))
            except Exception as exc:  # noqa: BLE001 - Meldung statt Absturz
                return "error", str(exc)
            try:
                persist_lock_and_config(
                    config,
                    lock=new_lock,
                    lock_changed=lock_changed,
                    config_file=self.config_file,
                )
            except OSError as exc:
                return "save", (
                    None,
                    tr("Nicht gespeichert: {error}").format(error=exc),
                )
            # STT-Einstellungen per API nachschärfen (sollte nicht blockieren)
            if stt_patch_payload and self.api_factory is not None:
                try:
                    api: SmemoApiClient = self.api_factory()
                    api.patch_settings(stt_patch_payload)
                except Exception:
                    # API-Fehler dürfen das Speichern nicht verhindern.
                    pass
            return "save", (config, "")

        self._run(work)

    def _save_appearance(self) -> None:
        """Sprache/Design in die GUI-Einstellungen schreiben (Datei ergänzen)."""
        if self.preferences_path is None:
            return
        language = UI_LANGUAGE_CODES.get(
            self.language_var.get().strip(), get_language()
        )
        theme = next(
            (
                code
                for code, label in self._theme_label_by_code.items()
                if label == self.theme_var.get().strip()
            ),
            "system",
        )
        prefs = load_preferences(self.preferences_path)
        prefs["language"] = language
        prefs["theme"] = theme
        save_preferences(self.preferences_path, prefs)

    def _maybe_convert_recordings(self) -> bool:
        """Vorhandene Aufnahmen umstellen, wenn die Verschlüsselung wechselt.

        ``True`` = fortfahren (Einstellung übernehmen), ``False`` = Abbruch
        (Einstellung unverändert lassen).
        """
        enable = bool(self.encrypt_var.get())
        if enable == self._encrypt_current:
            return True
        if self.recordings_path is None:
            return True
        files = recording_files(self.recordings_path)
        pending = [item for item in files if is_sealed(item) != enable]
        if not pending:
            self._set_status(
                tr(
                    "Keine vorhandenen Aufnahmen gefunden – die Einstellung gilt ab "
                    "der nächsten Aufnahme."
                )
            )
            self._encrypt_current = enable
            return True
        if enable:
            template = tr(
                "Vorhandene Aufnahmen jetzt verschlüsseln?\n\n{count} Datei(en) in:\n"
                "{directory}\n\nDas kann einige Zeit dauern. Bei Abbruch wird die "
                "Einstellung nicht geändert."
            )
            title = tr("Aufnahmen verschlüsseln")
        else:
            template = tr(
                "Vorhandene Aufnahmen jetzt entschlüsseln?\n\n{count} Datei(en) in:\n"
                "{directory}\n\nDas kann einige Zeit dauern. Bei Abbruch wird die "
                "Einstellung nicht geändert."
            )
            title = tr("Aufnahmen entschlüsseln")
        if not messagebox.askyesno(
            title,
            template.format(count=len(pending), directory=self.recordings_path),
            parent=self._dialog,
        ):
            self._set_status(
                tr("Verschlüsselung abgebrochen – Einstellung nicht geändert.")
                if enable
                else tr("Entschlüsselung abgebrochen – Einstellung nicht geändert.")
            )
            return False
        ok = self._run_crypto_batch(pending, enable=enable)
        if ok:
            self._encrypt_current = enable
        return ok

    def _run_crypto_batch(self, paths: list[Path], *, enable: bool) -> bool:
        """Dateien einzeln versiegeln/öffnen – mit Fortschritt und Abbruch."""
        self._batch_cancel = False
        action = seal_file if enable else unseal_file
        total = len(paths)
        done = 0
        self.progress.configure(value=0)
        self.progress.grid()
        self.batch_cancel_button.grid()
        self._set_busy(True)
        try:
            for path in paths:
                if self._batch_cancel:
                    self._set_status(
                        tr("Verschlüsselung abgebrochen – Einstellung nicht geändert.")
                        if enable
                        else tr(
                            "Entschlüsselung abgebrochen – Einstellung nicht geändert."
                        ),
                        "bad",
                    )
                    return False
                try:
                    action(path, config_file=self.config_file)
                except (OSError, RecordingCryptoError) as exc:
                    template = (
                        tr("Verschlüsselung fehlgeschlagen: {error}")
                        if enable
                        else tr("Entschlüsselung fehlgeschlagen: {error}")
                    )
                    self._set_status(template.format(error=exc), "bad")
                    return False
                done += 1
                self.progress.configure(value=int(done / total * 100))
                template = (
                    tr("Verschlüssele {done}/{total} …")
                    if enable
                    else tr("Entschlüssele {done}/{total} …")
                )
                self._set_status(template.format(done=done, total=total))
                # Ereignisse abarbeiten: Fortschritt zeichnen, Abbrechen annehmen.
                self._dialog.update()
        finally:
            self.progress.grid_remove()
            self.batch_cancel_button.grid_remove()
            self._set_busy(False)
        template = (
            tr("{count} Datei(en) verschlüsselt.")
            if enable
            else tr("{count} Datei(en) entschlüsselt.")
        )
        self._set_status(template.format(count=done), "ok")
        return True

    def _cancel_batch(self) -> None:
        """Laufenden Massenlauf abbrechen (Einstellung bleibt unverändert)."""
        self._batch_cancel = True

    def _clear_topmost(self) -> None:
        """``-topmost`` nach dem ersten Zeichnen zurücknehmen (Fenster weg?)."""
        try:
            if self._dialog.winfo_exists():
                self._dialog.attributes("-topmost", False)
        except tk.TclError:
            pass

    def _cancel(self) -> None:
        # Läuft gerade ein Verschlüsselungs-Massenlauf, wird er abgebrochen –
        # der Dialog bleibt offen, bis der Lauf beendet ist.
        if self._busy:
            self._batch_cancel = True
            return
        if self._job is not None:
            try:
                self._dialog.after_cancel(self._job)
            except tk.TclError:
                pass
            self._job = None
        self.result = None
        self._dialog.destroy()

    def show(self) -> RecorderConfig | None:
        """Dialog modal anzeigen; ``None`` = abgebrochen."""
        # Erst sichtbar werden, dann greifen: unter Windows/GTK scheitert
        # ``grab_set`` auf einem noch nicht abgebildeten Fenster ("window not
        # viewable") – und unter pythonw wäre das ein stiller Abbruch.
        try:
            self._dialog.deiconify()
            self._dialog.lift()
            self._dialog.attributes("-topmost", True)
            self._dialog.update_idletasks()
            self._dialog.wait_visibility()
            self._dialog.focus_force()
        except tk.TclError:
            pass
        # Nach dem ersten Zeichnen wieder normal – aber sichtbar.
        try:
            self._dialog.after(300, self._clear_topmost)
        except tk.TclError:
            pass
        try:
            self._dialog.grab_set()
        except tk.TclError:
            pass
        self._dialog.wait_window()
        return self.result


__all__ = [
    "RecorderSetupDialog",
    "build_config",
    "probe_connection",
]
