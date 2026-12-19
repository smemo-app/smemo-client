"""Sperr-Bildschirm des Aufnahme-Clients (Tkinter).

Erscheint beim Start (wenn eine Anmelde-Sitzung gespeichert ist) und nach
längerer Inaktivität. Entsperrt wird mit dem **Benutzerkonto** (Benutzername +
Passwort, optional 2FA) oder – falls eingerichtet – mit der lokalen **PIN**. Die
PIN-Eingabe ist wie die Passworteingabe verdeckt.

Eine laufende Aufnahme ist davon nicht betroffen: Der Aufnahme-Thread läuft im
Hintergrund weiter, gesperrt wird nur die Oberfläche.
"""

from __future__ import annotations

import threading
import tkinter as tk
from dataclasses import replace
from pathlib import Path
from tkinter import ttk
from typing import Any, Callable

from .api import SmemoApiClient
from .applock import MIN_PIN_LENGTH, LockSettings, verify_pin
from .devicelogin import DeviceLoginDialog
from .i18n import tr
from .settings import RecorderConfig, save_config

ApiFactory = Callable[..., SmemoApiClient]


class UnlockDialog:
    """Modaler Dialog zum Entsperren der Oberfläche.

    ``show()`` liefert die (ggf. um die neue Sitzung ergänzte) Konfiguration
    oder ``None``, wenn der Anwender das Programm beenden möchte.
    """

    def __init__(
        self,
        root: tk.Tk,
        *,
        config: RecorderConfig,
        config_file: Path,
        lock: LockSettings,
        api_factory: ApiFactory | None = None,
        reason: str = "",
    ) -> None:
        self.config = config
        self.config_file = Path(config_file)
        self.lock = lock
        self.api_factory = api_factory
        self.reason = reason
        self._result: RecorderConfig | None = None
        self._busy = False
        self._queue: list[tuple[str, Any]] = []
        self._job: str | None = None
        self._build(root)

    # -- Aufbau --------------------------------------------------------------
    def _build(self, root: tk.Tk) -> None:
        dialog = tk.Toplevel(root)
        self._dialog = dialog
        dialog.title(tr("Smemo Aufnahme – gesperrt"))
        dialog.resizable(False, False)
        if root.winfo_viewable():
            try:
                dialog.transient(root)
            except tk.TclError:
                pass

        body = ttk.Frame(dialog, padding=20)
        body.pack(fill="both", expand=True)
        ttk.Label(
            body, text=tr("🔒 Smemo ist gesperrt"), font=("Segoe UI Semibold", 15)
        ).grid(row=0, column=0, columnspan=2, sticky="w")
        ttk.Label(
            body,
            text=self.reason or tr("Bitte anmelden, um fortzufahren."),
            wraplength=440,
            justify="left",
        ).grid(row=1, column=0, columnspan=2, sticky="w", pady=(2, 12))

        row = 2
        self.pin_entry: ttk.Entry | None = None
        if self.lock.pin_set:
            ttk.Label(body, text=tr("PIN")).grid(row=row, column=0, sticky="w", pady=3)
            self.pin_var = tk.StringVar()
            self.pin_entry = ttk.Entry(
                body, textvariable=self.pin_var, show="•", width=26
            )
            self.pin_entry.grid(row=row, column=1, sticky="we", pady=3)
            row += 1
            ttk.Button(
                body, text=tr("Mit PIN entsperren"), command=self._unlock_pin
            ).grid(row=row, column=0, columnspan=2, sticky="w", pady=(2, 8))
            row += 1
            ttk.Separator(body, orient="horizontal").grid(
                row=row, column=0, columnspan=2, sticky="we", pady=(4, 8)
            )
            row += 1
        else:
            self.pin_var = tk.StringVar()

        ttk.Label(
            body, text=tr("Mit Passwort anmelden"), font=("Segoe UI Semibold", 11)
        ).grid(row=row, column=0, columnspan=2, sticky="w")
        row += 1

        ttk.Label(body, text=tr("Benutzername")).grid(row=row, column=0, sticky="w", pady=3)
        self.user_var = tk.StringVar(value=self.config.username)
        ttk.Entry(body, textvariable=self.user_var, width=32).grid(
            row=row, column=1, sticky="we", pady=3
        )
        row += 1

        ttk.Label(body, text=tr("Passwort")).grid(row=row, column=0, sticky="w", pady=3)
        self.password_var = tk.StringVar()
        self.password_entry = ttk.Entry(
            body, textvariable=self.password_var, show="•", width=32
        )
        self.password_entry.grid(row=row, column=1, sticky="we", pady=3)
        row += 1

        ttk.Label(body, text=tr("2FA-Code (falls aktiviert)")).grid(
            row=row, column=0, sticky="w", pady=3
        )
        self.totp_var = tk.StringVar()
        ttk.Entry(body, textvariable=self.totp_var, width=32).grid(
            row=row, column=1, sticky="we", pady=3
        )
        row += 1

        self.status = ttk.Label(body, text="", wraplength=440, justify="left")
        self.status.grid(row=row, column=0, columnspan=2, sticky="w", pady=(8, 0))
        row += 1

        buttons = ttk.Frame(body)
        buttons.grid(row=row, column=0, columnspan=2, sticky="e", pady=(14, 0))
        self.login_button = ttk.Button(
            buttons, text=tr("Anmelden"), command=self._unlock_password
        )
        self.login_button.pack(side="left", padx=(0, 8))
        self.device_button = ttk.Button(
            buttons, text=tr("Im Browser anmelden (Geräte-Code)"), command=self._device_login
        )
        self.device_button.pack(side="left", padx=(0, 8))
        ttk.Button(buttons, text=tr("Beenden"), command=self._quit).pack(side="left")

        dialog.protocol("WM_DELETE_WINDOW", self._quit)
        dialog.bind("<Return>", lambda _event: self._unlock_password())
        dialog.bind("<Escape>", lambda _event: self._quit())
        dialog.update_idletasks()
        try:
            width = dialog.winfo_reqwidth()
            height = dialog.winfo_reqheight()
            x = max(0, (dialog.winfo_screenwidth() - width) // 2)
            y = max(0, (dialog.winfo_screenheight() - height) // 3)
            dialog.geometry(f"+{x}+{y}")
        except tk.TclError:
            pass
        if self.pin_entry is not None:
            self.pin_entry.focus_set()
        else:
            self.password_entry.focus_set()

    # -- Verhalten -----------------------------------------------------------
    def _set_status(self, text: str, *, bad: bool = False) -> None:
        self.status.configure(
            text=text, foreground="#b91c1c" if bad else "#334155"
        )

    def _unlock_pin(self) -> None:
        if self._busy:
            return
        if not self.config.session_token:
            self._set_status(
                tr("Es ist keine Sitzung gespeichert – bitte mit Passwort anmelden."),
                bad=True,
            )
            return
        pin = self.pin_var.get().strip()
        if not pin.isdigit() or len(pin) < MIN_PIN_LENGTH:
            self._set_status(
                tr("Bitte die PIN eingeben (mindestens {length} Ziffern).").format(
                    length=MIN_PIN_LENGTH
                ),
                bad=True,
            )
            return
        if not verify_pin(pin, self.lock.pin_hash):
            self.pin_var.set("")
            self._set_status(tr("PIN stimmt nicht."), bad=True)
            return
        self._result = self.config
        self._dialog.destroy()

    def _unlock_password(self) -> None:
        if self._busy:
            return
        username = self.user_var.get().strip()
        password = self.password_var.get()
        totp = self.totp_var.get().strip()
        if not username:
            self._set_status(tr("Bitte den Benutzernamen eingeben."), bad=True)
            return
        if not password:
            self._set_status(tr("Bitte das Passwort eingeben."), bad=True)
            return
        self._busy = True
        self._set_status(tr("Melde an …"))
        self._queue.clear()
        threading.Thread(
            target=lambda: self._queue.append(self._login(username, password, totp)),
            daemon=True,
        ).start()
        self._job = self._dialog.after(120, self._poll)

    def _login(
        self, username: str, password: str, totp: str
    ) -> tuple[str, Any]:
        make = self.api_factory or SmemoApiClient
        api = make(
            self.config.url,
            timeout=12.0,
            ca_bundle=self.config.ca_bundle,
        )
        try:
            api.login(username, password, totp=totp or None)
            token = api.session_token
        except Exception as exc:  # noqa: BLE001 - Meldung statt Absturz
            return "error", str(exc)
        finally:
            try:
                api.close()
            except Exception:  # noqa: BLE001 - Aufräumen darf nicht werfen
                pass
        if not token:
            return "error", tr("Anmeldung lieferte keine Sitzung.")
        return "ok", (username, token)

    def _poll(self) -> None:
        self._job = None
        if not self._queue:
            self._job = self._dialog.after(120, self._poll)
            return
        kind, payload = self._queue.pop(0)
        self._busy = False
        if kind == "error":
            self._set_status(str(payload), bad=True)
            return
        username, token = payload
        updated = replace(self.config, username=username, session_token=token)
        try:
            save_config(updated, self.config_file)
        except OSError as exc:
            self._set_status(
                tr("Angemeldet, aber die Sitzung wurde nicht gespeichert: {error}").format(
                    error=exc
                ),
                bad=True,
            )
        self._result = updated
        self._dialog.destroy()

    def _device_login(self) -> None:
        """Passwortlose Anmeldung über den Browser (Geräte-Code)."""
        if self._busy:
            return
        try:
            self._dialog.grab_release()
        except tk.TclError:
            pass
        result = DeviceLoginDialog(
            self._dialog,
            config=self.config,
            config_file=self.config_file,
            api_factory=self.api_factory,
        ).show()
        try:
            self._dialog.grab_set()
        except tk.TclError:
            pass
        if result is None:
            return
        self._result = result
        self._dialog.destroy()

    def _quit(self) -> None:
        self._result = None
        self._dialog.destroy()

    def show(self) -> RecorderConfig | None:
        # Erst sichtbar werden, dann greifen (``grab_set`` scheitert sonst auf
        # einem noch nicht abgebildeten Fenster – unter ``pythonw`` ein stiller
        # Abbruch).
        try:
            self._dialog.deiconify()
            self._dialog.lift()
            self._dialog.attributes("-topmost", True)
            self._dialog.update_idletasks()
            self._dialog.wait_visibility()
            self._dialog.focus_force()
        except tk.TclError:
            pass
        try:
            self._dialog.after(
                300, lambda: self._dialog.attributes("-topmost", False)
            )
        except tk.TclError:
            pass
        try:
            self._dialog.grab_set()
        except tk.TclError:
            pass
        self._dialog.wait_window()
        return self._result


__all__ = ["UnlockDialog"]
