"""Konto- und Sicherheitsdialog des Aufnahme-Clients (Tkinter).

Deckt die Konto-Funktionen der Web-App ab:

* Status des Benutzerkontos (Rolle, Server, 2FA)
* Abmelden bzw. zur Anmeldung/Einrichtung wechseln
* Passwort ändern
* 2FA einrichten/aktivieren/deaktivieren (Secret + ``otpauth://``-URI)
* Anmeldeverlauf (Zeit, Ergebnis, Methode, Client, IP)

Die Netzwerkaufrufe laufen im Hintergrund-Thread; Tk wird nur im Hauptthread
angefasst.
"""

from __future__ import annotations

import queue
import tempfile
import threading
import tkinter as tk
import webbrowser
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from tkinter import ttk
from typing import Any

from .api import SmemoApiClient, SmemoApiError
from .settings import RecorderConfig, save_config

ApiFactory = Callable[..., SmemoApiClient]


class AccountDialog:
    """Modaler Dialog für Konto, Passwort, 2FA und Anmeldeverlauf."""

    def __init__(
        self,
        root: tk.Tk,
        *,
        config: RecorderConfig,
        config_file: Path,
        on_saved: Callable[[RecorderConfig], None] | None = None,
        on_open_settings: Callable[[], None] | None = None,
        api_factory: ApiFactory | None = None,
    ) -> None:
        self.config = config
        self.config_file = Path(config_file)
        self.on_saved = on_saved
        self.on_open_settings = on_open_settings
        self.api_factory = api_factory
        self._busy = False
        self._queue: queue.Queue[tuple[Callable[[Any], None], Any]] = queue.Queue()
        self._qr_path: Path | None = None
        self._totp_secret = ""
        self._build(root)
        self._refresh_all()

    # -- Aufbau --------------------------------------------------------------
    def _build(self, root: tk.Tk) -> None:
        dialog = tk.Toplevel(root)
        self._dialog = dialog
        dialog.title("Smemo – Konto & Sicherheit")
        dialog.geometry("720x560")
        dialog.minsize(640, 480)
        if root.winfo_viewable():
            try:
                dialog.transient(root)
            except tk.TclError:
                pass

        body = ttk.Frame(dialog, padding=14)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text="Konto & Sicherheit", font=("Segoe UI Semibold", 14)).pack(
            anchor="w"
        )
        self.info_label = ttk.Label(body, text="", wraplength=680, justify="left")
        self.info_label.pack(anchor="w", pady=(2, 10))

        notebook = ttk.Notebook(body)
        notebook.pack(fill="both", expand=True)
        self._build_account_tab(ttk.Frame(notebook, padding=12))
        self._build_totp_tab(ttk.Frame(notebook, padding=12))
        self._build_history_tab(ttk.Frame(notebook, padding=12))

        footer = ttk.Frame(body)
        footer.pack(fill="x", pady=(10, 0))
        self.status = ttk.Label(footer, text="", wraplength=520, justify="left")
        self.status.pack(side="left", fill="x", expand=True)
        ttk.Button(footer, text="Schließen", command=self._close).pack(side="right")

        dialog.protocol("WM_DELETE_WINDOW", self._close)
        dialog.bind("<Escape>", lambda _event: self._close())

    def _build_account_tab(self, tab: ttk.Frame) -> None:
        self._dialog_notebook = tab.master
        self._dialog_notebook.add(tab, text="Konto")

        ttk.Label(tab, text="Angemeldet als").grid(row=0, column=0, sticky="w")
        self.user_label = ttk.Label(tab, text="—")
        self.user_label.grid(row=0, column=1, sticky="w", padx=(10, 0))

        ttk.Label(tab, text="Zugangsart").grid(row=1, column=0, sticky="w", pady=(4, 0))
        self.mode_label = ttk.Label(tab, text="—")
        self.mode_label.grid(row=1, column=1, sticky="w", padx=(10, 0), pady=(4, 0))

        ttk.Label(tab, text="2FA").grid(row=2, column=0, sticky="w", pady=(4, 0))
        self.totp_state_label = ttk.Label(tab, text="—")
        self.totp_state_label.grid(
            row=2, column=1, sticky="w", padx=(10, 0), pady=(4, 0)
        )

        buttons = ttk.Frame(tab)
        buttons.grid(row=3, column=0, columnspan=2, sticky="w", pady=(12, 6))
        ttk.Button(
            buttons, text="Anmelden/Einrichtung …", command=self._open_settings
        ).pack(side="left", padx=(0, 8))
        self.logout_button = ttk.Button(buttons, text="Abmelden", command=self._logout)
        self.logout_button.pack(side="left")

        ttk.Separator(tab, orient="horizontal").grid(
            row=4, column=0, columnspan=2, sticky="we", pady=(10, 4)
        )
        ttk.Label(tab, text="Passwort ändern", font=("Segoe UI Semibold", 11)).grid(
            row=5, column=0, columnspan=2, sticky="w", pady=(6, 6)
        )
        ttk.Label(tab, text="Aktuelles Passwort").grid(
            row=6, column=0, sticky="w", pady=2
        )
        self.current_password = tk.StringVar()
        ttk.Entry(tab, textvariable=self.current_password, show="•", width=34).grid(
            row=6, column=1, sticky="we", padx=(10, 0), pady=2
        )
        ttk.Label(tab, text="Neues Passwort").grid(row=7, column=0, sticky="w", pady=2)
        self.new_password = tk.StringVar()
        ttk.Entry(tab, textvariable=self.new_password, show="•", width=34).grid(
            row=7, column=1, sticky="we", padx=(10, 0), pady=2
        )
        ttk.Label(tab, text="Neues Passwort wiederholen").grid(
            row=8, column=0, sticky="w", pady=2
        )
        self.new_password2 = tk.StringVar()
        ttk.Entry(tab, textvariable=self.new_password2, show="•", width=34).grid(
            row=8, column=1, sticky="we", padx=(10, 0), pady=2
        )
        ttk.Label(tab, text="Mindestens 10 Zeichen.", foreground="#64748b").grid(
            row=9, column=0, columnspan=2, sticky="w", pady=(2, 6)
        )
        ttk.Button(tab, text="Passwort speichern", command=self._change_password).grid(
            row=10, column=0, columnspan=2, sticky="w"
        )

    def _build_totp_tab(self, tab: ttk.Frame) -> None:
        self._dialog_notebook.add(tab, text="2FA")
        ttk.Label(tab, text="Zwei-Faktor-Authentifizierung (TOTP)").grid(
            row=0, column=0, columnspan=2, sticky="w"
        )
        self.totp_detail_label = ttk.Label(tab, text="", wraplength=640, justify="left")
        self.totp_detail_label.grid(
            row=1, column=0, columnspan=2, sticky="w", pady=(4, 8)
        )

        ttk.Button(tab, text="Status aktualisieren", command=self._refresh_totp).grid(
            row=2, column=0, sticky="w"
        )

        ttk.Separator(tab, orient="horizontal").grid(
            row=3, column=0, columnspan=2, sticky="we", pady=(10, 6)
        )
        ttk.Label(
            tab,
            text="Einrichten (nur wenn 2FA noch aus ist)",
            font=("Segoe UI Semibold", 11),
        ).grid(row=4, column=0, columnspan=2, sticky="w")
        ttk.Button(tab, text="2FA einrichten", command=self._start_totp).grid(
            row=5, column=0, sticky="w", pady=(4, 6)
        )
        self.secret_label = ttk.Label(tab, text="", wraplength=640, justify="left")
        self.secret_label.grid(row=6, column=0, columnspan=2, sticky="w")
        self.uri_label = ttk.Label(tab, text="", wraplength=640, justify="left")
        self.uri_label.grid(row=7, column=0, columnspan=2, sticky="w", pady=(2, 4))
        self.qr_button = ttk.Button(
            tab,
            text="QR-Code im Browser öffnen",
            command=self._open_qr,
            state="disabled",
        )
        self.qr_button.grid(row=8, column=0, sticky="w", pady=(0, 8))

        ttk.Label(tab, text="Code aus der App (6 Stellen)").grid(
            row=9, column=0, sticky="w", pady=2
        )
        self.enable_code = tk.StringVar()
        ttk.Entry(tab, textvariable=self.enable_code, width=12).grid(
            row=9, column=1, sticky="w", padx=(10, 0), pady=2
        )
        ttk.Button(tab, text="2FA aktivieren", command=self._enable_totp).grid(
            row=10, column=0, sticky="w", pady=(2, 8)
        )

        ttk.Separator(tab, orient="horizontal").grid(
            row=11, column=0, columnspan=2, sticky="we", pady=(10, 6)
        )
        ttk.Label(tab, text="Deaktivieren (Passwort + aktueller Code)").grid(
            row=12, column=0, columnspan=2, sticky="w"
        )
        ttk.Label(tab, text="Passwort").grid(row=13, column=0, sticky="w", pady=2)
        self.disable_password = tk.StringVar()
        ttk.Entry(tab, textvariable=self.disable_password, show="•", width=34).grid(
            row=13, column=1, sticky="we", padx=(10, 0), pady=2
        )
        ttk.Label(tab, text="2FA-Code").grid(row=14, column=0, sticky="w", pady=2)
        self.disable_code = tk.StringVar()
        ttk.Entry(tab, textvariable=self.disable_code, width=12).grid(
            row=14, column=1, sticky="w", padx=(10, 0), pady=2
        )
        ttk.Button(tab, text="2FA deaktivieren", command=self._disable_totp).grid(
            row=15, column=0, sticky="w", pady=(4, 0)
        )

    # -- Hintergrundarbeit ----------------------------------------------------
    def _api(self) -> SmemoApiClient:
        make = self.api_factory or SmemoApiClient
        return make(
            self.config.url,
            self.config.token,
            session_token=self.config.session_token,
            timeout=20.0,
            ca_bundle=self.config.ca_bundle,
        )

    def _has_session(self) -> bool:
        return bool(self.config.session_token)

    def _run(
        self,
        work: Callable[[], Any],
        done: Callable[[Any], None],
        *,
        busy: str,
    ) -> None:
        if self._busy:
            return
        self._busy = True
        self.status.configure(text=busy, foreground="#334155")

        def runner() -> None:
            try:
                result = work()
            except Exception as exc:  # noqa: BLE001 - Meldung statt Absturz
                self._queue.put((None, exc))
            else:
                self._queue.put((done, result))

        threading.Thread(target=runner, daemon=True).start()
        self._dialog.after(100, self._poll)

    def _poll(self) -> None:
        if not self._dialog.winfo_exists():
            return
        try:
            handler, payload = self._queue.get_nowait()
        except queue.Empty:
            self._dialog.after(100, self._poll)
            return
        self._busy = False
        if handler is None:
            self._show_error(payload)
            return
        handler(payload)

    def _show_error(self, exc: object) -> None:
        text = str(exc)
        if "401" in text or "Anmeldung erforderlich" in text:
            text = (
                "Anmeldung erforderlich oder abgelaufen – bitte "
                "„Anmelden/Einrichtung …“ öffnen und neu anmelden."
            )
        self.status.configure(text=text, foreground="#b91c1c")

    def _done_status(self, text: str) -> None:
        self.status.configure(text=text, foreground="#15803d")

    def _set_logged_out(self) -> None:
        self.info_label.configure(text=f"Server: {self.config.url}")
        self.user_label.configure(text="nicht angemeldet")
        self.mode_label.configure(text="Zugangs-Token (Break-Glass)")
        self.totp_state_label.configure(text="—")
        self.totp_detail_label.configure(
            text="2FA ist nur mit Benutzerkonto verfügbar."
        )
        self.logout_button.configure(state="disabled")
        self._fill_history([])

    # -- Status / Anmeldung ---------------------------------------------------
    def _refresh_all(self) -> None:
        self._refresh_status()
        if self._has_session():
            self._refresh_history()

    def _refresh_status(self) -> None:
        if not self._has_session():
            self._set_logged_out()
            return

        def work() -> tuple[dict[str, Any], dict[str, Any]]:
            api = self._api()
            try:
                return api.me(), api.totp_status()
            finally:
                api.close()

        self._run(work, self._status_done, busy="Lade Kontostatus …")

    def _status_done(self, payload: tuple[dict[str, Any], dict[str, Any]]) -> None:
        me, totp = payload
        user = me.get("user") or {}
        if not me.get("authenticated"):
            self._set_logged_out()
            return
        name = str(user.get("username") or self.config.username or "")
        role = str(user.get("role") or "")
        self.info_label.configure(
            text=f"Server: {self.config.url} · Benutzer: {name}"
            + (f" ({role})" if role else "")
        )
        self.user_label.configure(text=name or "—")
        self.mode_label.configure(
            text="Benutzerkonto" if user.get("id") else "Zugangs-Token (Break-Glass)"
        )
        if bool(totp.get("enabled")):
            self.totp_state_label.configure(text="aktiv")
            detail = "2FA ist aktiv."
            if totp.get("confirmed_at"):
                detail += (
                    f" Aktiviert am {self._format_at(str(totp.get('confirmed_at')))}."
                )
            detail += " Zum Ändern zuerst deaktivieren."
            self.totp_detail_label.configure(text=detail)
        else:
            self.totp_state_label.configure(text="aus")
            self.totp_detail_label.configure(
                text="2FA ist aus. Einrichten: unten „2FA einrichten“."
            )
        self.logout_button.configure(state="normal")

    def _open_settings(self) -> None:
        try:
            self._dialog.grab_release()
        except tk.TclError:
            pass
        self._close()
        if self.on_open_settings is not None:
            self.on_open_settings()

    def _logout(self) -> None:
        if not self._has_session():
            self._set_logged_out()
            return

        def work() -> bool:
            api = self._api()
            try:
                api.logout()
            except SmemoApiError:
                pass
            finally:
                api.close()
            return True

        self._run(work, self._logout_done, busy="Melde ab …")

    def _logout_done(self, _result: bool) -> None:
        self._save_config(replace(self.config, session_token=""))
        self._set_logged_out()
        self._done_status("Abgemeldet. Zum Weiterarbeiten bitte neu anmelden.")

    # -- Passwort -------------------------------------------------------------
    def _change_password(self) -> None:
        current = self.current_password.get()
        new = self.new_password.get()
        confirm = self.new_password2.get()
        if not current:
            self.status.configure(
                text="Bitte das aktuelle Passwort eingeben.", foreground="#b91c1c"
            )
            return
        if len(new) < 10:
            self.status.configure(
                text="Das neue Passwort muss mindestens 10 Zeichen haben.",
                foreground="#b91c1c",
            )
            return
        if new != confirm:
            self.status.configure(
                text="Die beiden neuen Passwörter stimmen nicht überein.",
                foreground="#b91c1c",
            )
            return

        def work() -> bool:
            api = self._api()
            try:
                api.change_password(current, new)
            finally:
                api.close()
            return True

        self._run(work, self._password_done, busy="Ändere Passwort …")

    def _password_done(self, _result: bool) -> None:
        for variable in (self.current_password, self.new_password, self.new_password2):
            variable.set("")
        # Das Backend beendet nach dem Wechsel alle Sitzungen.
        self._save_config(replace(self.config, session_token=""))
        self._set_logged_out()
        self._done_status(
            "Passwort geändert. Die Sitzung wurde beendet – bitte neu anmelden."
        )

    # -- 2FA ------------------------------------------------------------------
    def _refresh_totp(self) -> None:
        if not self._has_session():
            self._set_logged_out()
            return
        self._refresh_status()

    def _start_totp(self) -> None:
        if not self._has_session():
            self.status.configure(
                text="2FA benötigt ein Benutzerkonto – bitte zuerst anmelden.",
                foreground="#b91c1c",
            )
            return

        def work() -> dict[str, Any]:
            api = self._api()
            try:
                return api.start_totp_setup()
            finally:
                api.close()

        self._run(work, self._totp_setup_done, busy="Erzeuge 2FA-Secret …")

    def _totp_setup_done(self, payload: dict[str, Any]) -> None:
        self._totp_secret = str(payload.get("secret") or "")
        self._qr_svg = str(payload.get("qr_svg") or "")
        self.secret_label.configure(
            text=f"Secret (manuelle Eingabe): {self._totp_secret}"
        )
        self.uri_label.configure(text=f"URI: {payload.get('uri') or ''}")
        self.qr_button.configure(state="normal" if self._qr_svg else "disabled")
        self._done_status(
            "Secret erzeugt – in der Authenticator-App hinterlegen, dann den "
            "6-stelligen Code eingeben und „2FA aktivieren“ drücken."
        )

    def _open_qr(self) -> None:
        if not getattr(self, "_qr_svg", ""):
            return
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                suffix=".svg",
                prefix="smemo-2fa-",
                dir=str(self.config_file.parent),
                delete=False,
                encoding="utf-8",
            ) as handle:
                handle.write(self._qr_svg)
                self._qr_path = Path(handle.name)
            webbrowser.open(self._qr_path.as_uri())
            self._done_status(f"QR-Code geöffnet: {self._qr_path}")
        except OSError as exc:
            self.status.configure(
                text=f"QR-Code nicht geöffnet: {exc}", foreground="#b91c1c"
            )

    def _enable_totp(self) -> None:
        code = self.enable_code.get().strip()
        if not code.isdigit() or len(code) != 6:
            self.status.configure(
                text="Bitte den 6-stelligen Code aus der Authenticator-App eingeben.",
                foreground="#b91c1c",
            )
            return

        def work() -> bool:
            api = self._api()
            try:
                api.enable_totp(code)
            finally:
                api.close()
            return True

        self._run(work, self._totp_enabled, busy="Aktiviere 2FA …")

    def _totp_enabled(self, _result: bool) -> None:
        self.enable_code.set("")
        self.secret_label.configure(text="")
        self.uri_label.configure(text="")
        self.qr_button.configure(state="disabled")
        self._totp_secret = ""
        self._refresh_status()
        self._done_status("2FA ist jetzt aktiv.")

    def _disable_totp(self) -> None:
        password = self.disable_password.get()
        code = self.disable_code.get().strip()
        if not password:
            self.status.configure(
                text="Bitte das Passwort zum Deaktivieren eingeben.",
                foreground="#b91c1c",
            )
            return
        if code and (not code.isdigit() or len(code) != 6):
            self.status.configure(
                text="Der 2FA-Code muss 6 Ziffern haben (oder leer bleiben).",
                foreground="#b91c1c",
            )
            return

        def work() -> bool:
            api = self._api()
            try:
                api.disable_totp(password, code or None)
            finally:
                api.close()
            return True

        self._run(work, self._totp_disabled, busy="Deaktiviere 2FA …")

    def _totp_disabled(self, _result: bool) -> None:
        self.disable_password.set("")
        self.disable_code.set("")
        self._refresh_status()
        self._done_status("2FA ist deaktiviert.")

    def _build_history_tab(self, tab: ttk.Frame) -> None:
        self._dialog_notebook.add(tab, text="Anmeldeverlauf")
        top = ttk.Frame(tab)
        top.pack(fill="x")
        ttk.Label(top, text="Letzte Anmeldungen (neueste zuerst)").pack(side="left")
        ttk.Button(top, text="Aktualisieren", command=self._refresh_history).pack(
            side="right"
        )
        frame = ttk.Frame(tab)
        frame.pack(fill="both", expand=True, pady=(8, 0))
        columns = ("at", "ok", "method", "client", "ip")
        self.history = ttk.Treeview(frame, columns=columns, show="headings", height=12)
        headings = {
            "at": ("Zeit", 150),
            "ok": ("Ergebnis", 80),
            "method": ("Methode", 110),
            "client": ("Client", 150),
            "ip": ("IP", 120),
        }
        for key, (label, width) in headings.items():
            self.history.heading(key, text=label)
            self.history.column(key, width=width, anchor="w")
        self.history.tag_configure("fail", foreground="#b91c1c")
        self.history.tag_configure("ok", foreground="#15803d")
        scroll = ttk.Scrollbar(frame, orient="vertical", command=self.history.yview)
        self.history.configure(yscrollcommand=scroll.set)
        self.history.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")

    # -- Anmeldeverlauf --------------------------------------------------------
    def _refresh_history(self) -> None:
        if not self._has_session():
            self._fill_history([])
            return

        def work() -> list[dict[str, Any]]:
            api = self._api()
            try:
                return api.login_history(25)
            finally:
                api.close()

        self._run(work, self._fill_history, busy="Lade Anmeldeverlauf …")

    def _fill_history(self, events: list[dict[str, Any]]) -> None:
        self.history.delete(*self.history.get_children())
        for event in events or []:
            success = bool(event.get("success"))
            self.history.insert(
                "",
                "end",
                values=(
                    self._format_at(str(event.get("at") or "")),
                    "ok" if success else "Fehler",
                    str(event.get("method") or ""),
                    str(event.get("client") or ""),
                    str(event.get("ip") or ""),
                ),
                tags=("ok" if success else "fail",),
            )

    @staticmethod
    def _format_at(value: str) -> str:
        text = (value or "").strip().replace("T", " ")
        return text[:19] if len(text) >= 19 else text

    # -- Speichern / Schließen --------------------------------------------------
    def _save_config(self, config: RecorderConfig) -> None:
        self.config = config
        try:
            save_config(config, self.config_file)
        except OSError as exc:
            self.status.configure(
                text=f"Nicht gespeichert: {exc}", foreground="#b91c1c"
            )
            return
        if self.on_saved is not None:
            self.on_saved(config)

    def _close(self) -> None:
        if self._qr_path is not None:
            try:
                self._qr_path.unlink()
            except OSError:
                pass
            self._qr_path = None
        try:
            self._dialog.grab_release()
        except tk.TclError:
            pass
        self._dialog.destroy()

    def show(self) -> RecorderConfig:
        try:
            self._dialog.deiconify()
            self._dialog.lift()
            self._dialog.update_idletasks()
            self._dialog.grab_set()
        except tk.TclError:
            pass
        self._dialog.wait_window()
        return self.config


__all__ = ["AccountDialog"]
