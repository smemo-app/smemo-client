"""Erst-Einrichtung des eigenständigen Aufnahme-Clients.

Beim ersten Start (oder über „Einstellungen") werden **Server-Adresse** und
**Zugang** abgefragt:

* **Zugangs-Token** – der gemeinsame Token aus der ``.env`` des Servers
  (``SMEMO_API_TOKEN``). Einfachster Weg, funktioniert auch bei aktivem Gate.
* **Benutzerkonto** – Benutzername + Passwort. Gespeichert wird nur die
  Anmelde-Sitzung (Bearer), **nie** das Passwort. Bei aktivierter 2FA wird
  zusätzlich der 6-stellige TOTP-Code abgefragt (ebenfalls nicht gespeichert).

Die Dialogführung ist von der Logik getrennt (``build_config`` /
``probe_connection``), damit beides ohne Fenster testbar ist.
"""

from __future__ import annotations

import queue
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, ttk
from typing import Any, Callable

from .api import SmemoApiClient, SmemoApiError
from .settings import (
    RecorderConfig,
    config_path,
    normalize_server_url,
    save_config,
)

ApiFactory = Callable[..., SmemoApiClient]


def _client(
    factory: ApiFactory | None,
    url: str,
    token: str,
    session_token: str = "",
    ca_bundle: str = "",
) -> SmemoApiClient:
    make = factory or SmemoApiClient
    return make(
        url, token=token, session_token=session_token, timeout=8.0, ca_bundle=ca_bundle
    )


def _checked_ca_bundle(value: str) -> str:
    """CA-Datei prüfen (Pfad) – leer bedeutet: System-/Standardzertifikate."""
    text = (value or "").strip()
    if not text:
        return ""
    path = Path(text).expanduser()
    if not path.is_file():
        raise ValueError(f"CA-Datei nicht gefunden: {path}")
    return str(path)


def build_config(
    *,
    url: str,
    token: str = "",
    username: str = "",
    password: str = "",
    totp: str = "",
    ca_bundle: str = "",
    encrypt_recordings: bool = False,
    session_token: str = "",
    api_factory: ApiFactory | None = None,
) -> RecorderConfig:
    """Eingaben prüfen und in eine speicherbare Konfiguration überführen.

    Der **Zugangs-Token ist immer Pflicht** (Gate + Zugang). Benutzername und
    Passwort sind optional: sind sie gefüllt, wird zusätzlich angemeldet – dann
    wird die Sitzung gespeichert, **nie** das Passwort. ``session_token`` wird
    genutzt, wenn die Sitzung bereits vorliegt (z. B. direkt nach einer
    Registrierung im Dialog) – dann entfällt die erneute Anmeldung.
    ``ca_bundle`` ist ein optionaler Pfad zu einer PEM-Datei (nur bei eigenem
    Server-Zertifikat nötig). ``encrypt_recordings`` verschlüsselt künftige
    lokale Aufnahmen. ``totp`` ist der optionale 6-stellige 2FA-Code (nur bei
    aktivierter Zwei-Faktor-Authentifizierung des Benutzerkontos).
    """
    address = normalize_server_url(url)
    token = (token or "").strip()
    username = (username or "").strip()
    password = password or ""
    totp = (totp or "").strip()
    existing_session = (session_token or "").strip()
    ca_bundle = _checked_ca_bundle(ca_bundle)
    if not token:
        raise ValueError(
            "Bitte den Zugangs-Token eingeben (steht auf dem Server in der .env "
            "als SMEMO_API_TOKEN)."
        )
    if username and not password and not existing_session:
        raise ValueError(
            "Bitte das Passwort zum Benutzernamen eingeben – oder das Feld "
            "Benutzername leer lassen."
        )
    if password and not username:
        raise ValueError("Bitte den Benutzernamen zum Passwort eingeben.")
    if not username:
        return RecorderConfig(
            url=address,
            token=token,
            ca_bundle=ca_bundle,
            encrypt_recordings=bool(encrypt_recordings),
            source="file",
        )
    if existing_session:
        return RecorderConfig(
            url=address,
            token=token,
            username=username,
            session_token=existing_session,
            ca_bundle=ca_bundle,
            encrypt_recordings=bool(encrypt_recordings),
            source="file",
        )
    api = _client(api_factory, address, token, ca_bundle=ca_bundle)
    try:
        api.login(username, password, totp=totp or None)
        session_token = api.session_token
    except SmemoApiError as exc:
        raise ValueError(f"Anmeldung fehlgeschlagen: {exc}") from exc
    finally:
        api.close()
    return RecorderConfig(
        url=address,
        token=token,
        username=username,
        session_token=session_token,
        ca_bundle=ca_bundle,
        encrypt_recordings=bool(encrypt_recordings),
        source="file",
    )


def register_account(
    *,
    url: str,
    token: str,
    username: str,
    password: str,
    password_confirm: str | None = None,
    ca_bundle: str = "",
    api_factory: ApiFactory | None = None,
) -> tuple[str, str]:
    """Konto per Selbst-Registrierung anlegen und die Sitzung zurückgeben.

    Benötigt den **Zugangs-Token** des Servers (``SMEMO_API_TOKEN``) sowie
    Benutzername (min. 3 Zeichen) und Passwort (min. 10 Zeichen). Rückgabe ist
    ``(benutzername, sitzungstoken)`` – das Passwort wird nie gespeichert.
    """
    address = normalize_server_url(url)
    token = (token or "").strip()
    username = (username or "").strip()
    password = password or ""
    ca_bundle = _checked_ca_bundle(ca_bundle)
    if not token:
        raise ValueError(
            "Bitte den Zugangs-Token eingeben (steht auf dem Server in der .env "
            "als SMEMO_API_TOKEN)."
        )
    if len(username) < 3:
        raise ValueError("Bitte einen Benutzernamen mit mindestens 3 Zeichen eingeben.")
    if len(password) < 10:
        raise ValueError("Das Passwort muss mindestens 10 Zeichen haben.")
    if password_confirm is not None and password != password_confirm:
        raise ValueError("Die beiden Passwörter stimmen nicht überein.")
    api = _client(api_factory, address, token, ca_bundle=ca_bundle)
    try:
        try:
            api.register(username, password)
        except SmemoApiError as exc:
            raise ValueError(f"Registrierung fehlgeschlagen: {exc}") from exc
        session_token = str(api.session_token or "")
    finally:
        api.close()
    if not session_token:
        raise ValueError("Registrierung lieferte keine Sitzung – bitte erneut anmelden.")
    return username, session_token



def probe_connection(
    config: RecorderConfig,
    *,
    password: str = "",
    api_factory: ApiFactory | None = None,
) -> tuple[bool, str]:
    """Server prüfen: erreichbar? Zugang gültig? Wer ist angemeldet?"""
    if not config.url:
        return False, "Keine Server-Adresse angegeben."
    api = _client(
        api_factory, config.url, config.token, config.session_token, config.ca_bundle
    )
    try:
        health = api.health()
        if password and config.username:
            api.login(config.username, password)
        me = api.me()
        user = me.get("user") or {}
        if not me.get("authenticated"):
            # Break-Glass-Token: ``/api/auth/me`` meldet keine Anmeldung, der
            # Zugang wird deshalb über einen echten Datenaufruf geprüft.
            api.list_sessions()
        detail = f"Status {health.get('status') or 'ok'}"
        who = str(user.get("username") or config.username or "")
        if who:
            role = str(user.get("role") or "")
            detail += f" – angemeldet als {who}" + (f" ({role})" if role else "")
        elif me.get("authenticated"):
            detail += " – Zugang gültig"
        else:
            detail += " – Zugang gültig (Zugangs-Token)"
        return True, detail
    except SmemoApiError as exc:
        return False, str(exc)
    finally:
        api.close()


class RegisterDialog:
    """Modaler Dialog: neues Konto per Selbst-Registrierung anlegen.

    Nutzt Adresse, Zugangs-Token und CA-Datei aus dem Einrichtungsdialog.
    Rückgabe von :meth:`show` ist ``(benutzername, sitzungstoken)`` oder ``None``.
    """

    def __init__(
        self,
        root: tk.Tk,
        *,
        url: str,
        token: str,
        ca_bundle: str = "",
        username: str = "",
        api_factory: ApiFactory | None = None,
    ) -> None:
        self.url = url
        self.token = token
        self.ca_bundle = ca_bundle
        self.api_factory = api_factory
        self.result: tuple[str, str] | None = None
        self._busy = False
        self._queue: queue.Queue[tuple[str, Any]] = queue.Queue()

        self.username_var = tk.StringVar(value=(username or "").strip())
        self.password_var = tk.StringVar()
        self.confirm_var = tk.StringVar()
        self._build(root)

    def _build(self, root: tk.Tk) -> None:
        dialog = tk.Toplevel(root)
        self._dialog = dialog
        dialog.title("Smemo – Konto erstellen")
        dialog.resizable(False, False)
        if root.winfo_viewable():
            try:
                dialog.transient(root)
            except tk.TclError:
                pass

        body = ttk.Frame(dialog, padding=18)
        body.pack(fill="both", expand=True)
        ttk.Label(
            body,
            text="Konto erstellen",
            font=("Segoe UI Semibold", 13),
        ).grid(row=0, column=0, columnspan=2, sticky="w")
        ttk.Label(
            body,
            text=(
                "Mit dem Zugangs-Token dieser Installation ein eigenes Konto "
                "anlegen. Neue Konten sehen nur ihre eigenen Aufnahmen."
            ),
            wraplength=480,
            justify="left",
        ).grid(row=1, column=0, columnspan=2, sticky="w", pady=(4, 12))

        ttk.Label(body, text="Benutzername").grid(row=2, column=0, sticky="w", pady=3)
        self.username_entry = ttk.Entry(
            body, textvariable=self.username_var, width=38
        )
        self.username_entry.grid(row=2, column=1, sticky="we", pady=3)

        ttk.Label(body, text="Passwort (min. 10 Zeichen)").grid(
            row=3, column=0, sticky="w", pady=3
        )
        self.password_entry = ttk.Entry(
            body, textvariable=self.password_var, width=38, show="•"
        )
        self.password_entry.grid(row=3, column=1, sticky="we", pady=3)

        ttk.Label(body, text="Passwort wiederholen").grid(
            row=4, column=0, sticky="w", pady=3
        )
        self.confirm_entry = ttk.Entry(
            body, textvariable=self.confirm_var, width=38, show="•"
        )
        self.confirm_entry.grid(row=4, column=1, sticky="we", pady=3)

        ttk.Label(
            body,
            text="Das Passwort wird nicht gespeichert – nur die Anmelde-Sitzung.",
            wraplength=480,
            justify="left",
        ).grid(row=5, column=0, columnspan=2, sticky="w", pady=(6, 0))

        self.status = ttk.Label(body, text="", wraplength=480, justify="left")
        self.status.grid(row=6, column=0, columnspan=2, sticky="w", pady=(10, 0))

        buttons = ttk.Frame(body)
        buttons.grid(row=7, column=0, columnspan=2, sticky="e", pady=(14, 0))
        self.create_button = ttk.Button(
            buttons, text="Konto erstellen", command=self._submit
        )
        self.create_button.pack(side="left", padx=(0, 8))
        self.cancel_button = ttk.Button(
            buttons, text="Abbrechen", command=self._cancel
        )
        self.cancel_button.pack(side="left")

        dialog.protocol("WM_DELETE_WINDOW", self._cancel)
        dialog.bind("<Return>", lambda _event: self._submit())
        dialog.bind("<Escape>", lambda _event: self._cancel())
        dialog.update_idletasks()
        try:
            width = dialog.winfo_reqwidth()
            height = dialog.winfo_reqheight()
            x = max(0, (dialog.winfo_screenwidth() - width) // 2)
            y = max(0, (dialog.winfo_screenheight() - height) // 3)
            dialog.geometry(f"+{x}+{y}")
        except tk.TclError:
            pass
        self.username_entry.focus_set()

    def _values(self) -> dict[str, str]:
        return {
            "username": self.username_var.get(),
            "password": self.password_var.get(),
            "password_confirm": self.confirm_var.get(),
        }

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        state = "disabled" if busy else "normal"
        for button in (self.create_button, self.cancel_button):
            button.configure(state=state)

    def _submit(self) -> None:
        if self._busy:
            return
        values = self._values()  # Tk-Variablen nur im Hauptthread lesen
        self._set_busy(True)
        self.status.configure(text="Konto wird angelegt …", foreground="#334155")

        def work() -> tuple[str, Any]:
            try:
                result = register_account(
                    url=self.url,
                    token=self.token,
                    ca_bundle=self.ca_bundle,
                    api_factory=self.api_factory,
                    **values,
                )
            except ValueError as exc:
                return "error", str(exc)
            except Exception as exc:  # noqa: BLE001 - Meldung statt Absturz
                return "error", str(exc)
            return "ok", result

        threading.Thread(target=lambda: self._queue.put(work()), daemon=True).start()
        self._dialog.after(120, self._poll)

    def _poll(self) -> None:
        try:
            kind, payload = self._queue.get_nowait()
        except queue.Empty:
            self._dialog.after(120, self._poll)
            return
        self._set_busy(False)
        if kind == "ok":
            self.result = payload
            self._dialog.destroy()
            return
        self.status.configure(text=str(payload), foreground="#b91c1c")

    def _cancel(self) -> None:
        self.result = None
        self._dialog.destroy()

    def show(self) -> tuple[str, str] | None:
        try:
            self._dialog.deiconify()
            self._dialog.lift()
            self._dialog.attributes("-topmost", True)
            self._dialog.update_idletasks()
            self._dialog.grab_set()
        except tk.TclError:
            pass
        self._dialog.wait_window()
        return self.result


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
    ) -> None:
        self.root = root
        self.config_file = config_file or config_path()
        self.api_factory = api_factory
        self.first_run = first_run
        self.result: RecorderConfig | None = None
        self._busy = False
        self._queue: list[tuple[str, Any]] = []
        self._job: str | None = None

        current = config or RecorderConfig()
        self.url_var = tk.StringVar(value=current.url or "http://127.0.0.1:8080")
        self.token_var = tk.StringVar(value=current.token)
        self.user_var = tk.StringVar(value=current.username)
        self.password_var = tk.StringVar()
        self.totp_var = tk.StringVar()
        self.ca_var = tk.StringVar(value=current.ca_bundle)
        self.encrypt_var = tk.BooleanVar(value=bool(current.encrypt_recordings))
        # Nach einer Registrierung liegt bereits eine gültige Sitzung vor.
        self._registered_user = ""
        self._registered_session = ""

        self._build(first_run=first_run, source=current.source)

    # -- Aufbau --------------------------------------------------------------
    def _build(self, *, first_run: bool, source: str) -> None:
        dialog = tk.Toplevel(self.root)
        self._dialog = dialog
        dialog.title(
            "Smemo Aufnahme – Einrichtung" if first_run else "Smemo Aufnahme – Einstellungen"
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
        ttk.Label(
            body,
            text="Willkommen bei Smemo" if first_run else "Verbindung des Aufnahme-Clients",
            font=("Segoe UI Semibold", 13),
        ).grid(row=0, column=0, columnspan=2, sticky="w")
        ttk.Label(
            body,
            text=(
                "Einmalig eintragen: Adresse des Servers und Zugang. "
                "Danach startet das Programm direkt."
                if first_run
                else "Diese Angaben gelten für dieses Benutzerkonto auf diesem Rechner."
            ),
            wraplength=520,
            justify="left",
        ).grid(row=1, column=0, columnspan=2, sticky="w", pady=(4, 14))

        ttk.Label(body, text="Server-Adresse").grid(row=2, column=0, sticky="w")
        url_entry = ttk.Entry(body, textvariable=self.url_var, width=42)
        url_entry.grid(row=2, column=1, sticky="we", pady=3)
        ttk.Label(
            body,
            text="z. B. http://192.168.1.20:8080 (oder https://… hinter Caddy)",
        ).grid(row=3, column=1, sticky="w")

        ttk.Label(body, text="Zugangs-Token *").grid(row=4, column=0, sticky="w", pady=(10, 3))
        self.token_entry = ttk.Entry(body, textvariable=self.token_var, width=42, show="•")
        self.token_entry.grid(row=4, column=1, sticky="we", pady=(10, 3))
        ttk.Label(
            body,
            text="Pflichtfeld – steht auf dem Server in der .env als SMEMO_API_TOKEN.",
            wraplength=420,
            justify="left",
        ).grid(row=5, column=1, sticky="w")

        # TLS: nur bei eigenem Server-Zertifikat nötig (öffentliche Zertifikate
        # vertraut der Client über den System-Speicher).
        ttk.Label(body, text="CA-Datei").grid(row=6, column=0, sticky="w", pady=(10, 3))
        ca_row = ttk.Frame(body)
        ca_row.grid(row=6, column=1, sticky="we", pady=(10, 3))
        self.ca_entry = ttk.Entry(ca_row, textvariable=self.ca_var)
        self.ca_entry.pack(side="left", fill="x", expand=True)
        self.ca_button = ttk.Button(
            ca_row, text="Datei wählen …", width=14, command=self._choose_ca
        )
        self.ca_button.pack(side="left", padx=(6, 0))
        ttk.Label(
            body,
            text=(
                "Optional: leer = öffentliche Zertifikate (System-Speicher). Nur bei "
                "eigener CA eintragen (smemo-ca.crt oder Kombi-Bundle)."
            ),
            wraplength=420,
            justify="left",
        ).grid(row=7, column=1, sticky="w")

        ttk.Separator(body, orient="horizontal").grid(
            row=8, column=0, columnspan=2, sticky="we", pady=(12, 8)
        )
        ttk.Label(body, text="Benutzername").grid(row=9, column=0, sticky="w", pady=3)
        self.user_entry = ttk.Entry(body, textvariable=self.user_var, width=42)
        self.user_entry.grid(row=9, column=1, sticky="we", pady=3)

        ttk.Label(body, text="Passwort").grid(row=10, column=0, sticky="w", pady=3)
        self.password_entry = ttk.Entry(
            body, textvariable=self.password_var, width=42, show="•"
        )
        self.password_entry.grid(row=10, column=1, sticky="we", pady=3)

        ttk.Label(body, text="2FA-Code").grid(row=11, column=0, sticky="w", pady=3)
        self.totp_entry = ttk.Entry(
            body, textvariable=self.totp_var, width=42
        )
        self.totp_entry.grid(row=11, column=1, sticky="we", pady=3)
        ttk.Label(
            body,
            text=(
                "Optional: nur bei aktivierter 2FA nötig (6-stelliger Code aus der "
                "Authenticator-App). Passwort und Code werden nicht gespeichert."
            ),
            wraplength=520,
            justify="left",
        ).grid(row=12, column=0, columnspan=2, sticky="w")

        self.encrypt_check = ttk.Checkbutton(
            body,
            text="Lokale Aufnahmen verschlüsseln (AES-256-GCM)",
            variable=self.encrypt_var,
        )
        self.encrypt_check.grid(row=13, column=0, columnspan=2, sticky="w", pady=(10, 0))
        ttk.Label(
            body,
            text=(
                "Empfohlen auf geteilten Geräten. Die Wiedergabe ist dann nur über "
                "„smemo-client recordings open <datei>“ möglich."
            ),
            wraplength=520,
            justify="left",
        ).grid(row=14, column=0, columnspan=2, sticky="w")

        self.status = ttk.Label(body, text="", wraplength=520, justify="left")
        self.status.grid(row=15, column=0, columnspan=2, sticky="w", pady=(10, 0))

        hint = {
            "env": "Hinweis: Diese Instanz wurde vom Launcher gestartet – dort gesetzte "
            "Werte (SMEMO_API/SMEMO_TOKEN) haben Vorrang.",
            "file": f"Gespeichert in {self.config_file}",
        }.get(source, "")
        if hint:
            ttk.Label(body, text=hint, wraplength=520, justify="left").grid(
                row=16, column=0, columnspan=2, sticky="w", pady=(6, 0)
            )

        buttons = ttk.Frame(body)
        buttons.grid(row=17, column=0, columnspan=2, sticky="e", pady=(16, 0))
        self.register_button = ttk.Button(
            buttons, text="Konto erstellen …", command=self._register
        )
        self.register_button.pack(side="left", padx=(0, 8))
        self.test_button = ttk.Button(buttons, text="Verbindung testen", command=self._test)
        self.test_button.pack(side="left", padx=(0, 8))
        self.save_button = ttk.Button(buttons, text="Speichern", command=self._save)
        self.save_button.pack(side="left", padx=(0, 8))
        ttk.Button(buttons, text="Abbrechen", command=self._cancel).pack(side="left")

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
        for button in (self.register_button, self.test_button, self.save_button):
            button.configure(state=state)

    def _values(self) -> dict[str, str]:
        """Eingabefelder **im Hauptthread** lesen.

        Tk-Variablen dürfen nur aus dem Thread gelesen werden, der Tk erzeugt hat –
        sonst: ``RuntimeError: main thread is not in main loop``.
        """
        username = self.user_var.get().strip()
        session = (
            self._registered_session
            if username and username == self._registered_user
            else ""
        )
        return {
            "url": self.url_var.get(),
            "token": self.token_var.get(),
            "username": username,
            "password": self.password_var.get(),
            "totp": self.totp_var.get(),
            "ca_bundle": self.ca_var.get(),
            "encrypt_recordings": bool(self.encrypt_var.get()),
            "session_token": session,
        }

    def _register(self) -> None:
        """Konto mit dem eingegebenen Zugangs-Token anlegen (Selbst-Registrierung)."""
        dialog = RegisterDialog(
            self._dialog,
            url=self.url_var.get(),
            token=self.token_var.get(),
            ca_bundle=self.ca_var.get(),
            username=self.user_var.get(),
            api_factory=self.api_factory,
        )
        result = dialog.show()
        if result is None:
            return
        username, session_token = result
        self._registered_user = username
        self._registered_session = session_token
        self.user_var.set(username)
        self.password_var.set("")
        self.totp_var.set("")
        self._set_status(
            "Konto erstellt und angemeldet – jetzt „Speichern“ drücken.", "ok"
        )

    def _choose_ca(self) -> None:
        """CA-Datei auswählen – nur bei eigenem Server-Zertifikat nötig."""
        current = self.ca_var.get().strip()
        start = Path(current).expanduser().parent if current else None
        try:
            chosen = filedialog.askopenfilename(
                parent=self._dialog,
                title="CA-Datei wählen (smemo-ca.crt oder Kombi-Bundle)",
                initialdir=str(start) if start and start.is_dir() else None,
                filetypes=[
                    ("Zertifikat/Bundle", "*.crt *.pem *.cer"),
                    ("Alle Dateien", "*.*"),
                ],
            )
        except tk.TclError:  # pragma: no cover - ohne Display
            return
        if chosen:
            self.ca_var.set(chosen)

    def _collect(self) -> RecorderConfig:
        """Eingaben prüfen (bei Benutzerkonto inklusive Anmeldung)."""
        return build_config(**self._values(), api_factory=self.api_factory)

    def _run(self, work: Callable[[], tuple[str, Any]]) -> None:
        """Arbeit im Hintergrund – Netzwerk darf die Oberfläche nicht blockieren."""
        if self._busy:
            return
        self._set_busy(True)
        self._set_status("prüfe …")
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

    def _save(self) -> None:
        # Wichtig: Felder hier (Hauptthread) lesen, nicht im Worker.
        values = self._values()

        def work() -> tuple[str, Any]:
            try:
                config = build_config(**values, api_factory=self.api_factory)
            except ValueError as exc:
                return "save", (None, str(exc))
            except Exception as exc:  # noqa: BLE001 - Meldung statt Absturz
                return "error", str(exc)
            try:
                save_config(config, self.config_file)
            except OSError as exc:
                return "save", (None, f"Nicht gespeichert: {exc}")
            return "save", (config, "")

        self._run(work)

    def _clear_topmost(self) -> None:
        """``-topmost`` nach dem ersten Zeichnen zurücknehmen (Fenster weg?)."""
        try:
            if self._dialog.winfo_exists():
                self._dialog.attributes("-topmost", False)
        except tk.TclError:
            pass

    def _cancel(self) -> None:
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
    "RegisterDialog",
    "build_config",
    "probe_connection",
    "register_account",
]
