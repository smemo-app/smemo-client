"""Sperr-Bildschirm des Aufnahme-Clients (Tkinter).

Erscheint beim Start (wenn eine Anmelde-Sitzung gespeichert ist) und nach
längerer Inaktivität. Der Inhalt des Aufnahmefensters wird dabei **unscharf**
abgedeckt (siehe :mod:`smemo_client.lockview`), damit er nicht mehr lesbar ist.

Entsperrt wird entweder mit der lokalen **PIN** (falls eingerichtet) oder über
das **Benutzerkonto** (Benutzername + Passwort, optional 2FA). Beide Wege sind
bewusst getrennt: Zuerst wird gewählt, womit entsperrt werden soll; erst danach
erscheint das passende Eingabefeld. So ist nie sowohl das PIN- als auch das
Passwortfeld gleichzeitig sichtbar.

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
from .lockview import BlurOverlay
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
        self._overlay: BlurOverlay | None = None
        self._primary: Callable[[], None] | None = None
        # Ohne PIN gibt es nichts zu wählen – dann direkt das Passwort zeigen.
        self._initial_page = "choice" if lock.pin_set else "password"
        self._build(root)

    # -- Aufbau --------------------------------------------------------------
    def _build(self, root: tk.Tk) -> None:
        self._root = root
        dialog = tk.Toplevel(root)
        self._dialog = dialog
        # Erst in ``show()`` anzeigen: So liegt der Dialog beim Aufnehmen des
        # Fensterinhalts für die Unschärfe-Abdeckung noch nicht im Weg.
        dialog.withdraw()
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
        ).pack(anchor="w")
        ttk.Label(
            body,
            text=self.reason or tr("Bitte anmelden, um fortzufahren."),
            wraplength=440,
            justify="left",
        ).pack(anchor="w", pady=(2, 12))

        # Die Seiten werden umgeschaltet, damit PIN und Passwort nie zusammen
        # sichtbar sind: erst wählen, dann das jeweilige Eingabefeld zeigen.
        self._page_holder = ttk.Frame(body)
        self._page_holder.pack(fill="both", expand=True)
        self._pages: dict[str, ttk.Frame] = {
            "choice": self._build_choice_page(self._page_holder),
            "pin": self._build_pin_page(self._page_holder),
            "password": self._build_password_page(self._page_holder),
        }

        self.status = ttk.Label(body, text="", wraplength=440, justify="left")
        self.status.pack(anchor="w", pady=(8, 0))

        dialog.protocol("WM_DELETE_WINDOW", self._quit)
        dialog.bind("<Return>", lambda _event: self._run_primary())
        dialog.bind("<Escape>", lambda _event: self._quit())
        self._show_page(self._initial_page, focus=False)

    def _build_choice_page(self, parent: tk.Widget) -> ttk.Frame:
        """Seite 1: Auswahl des Entsperr-Wegs (PIN oder Passwort)."""
        page = ttk.Frame(parent)
        ttk.Label(
            page, text=tr("Wie möchtest du entsperren?"), font=("Segoe UI Semibold", 11)
        ).pack(anchor="w", pady=(0, 10))
        if self.lock.pin_set:
            ttk.Button(
                page,
                text=tr("Mit PIN entsperren"),
                width=32,
                command=lambda: self._show_page("pin"),
            ).pack(anchor="w", pady=3)
        ttk.Button(
            page,
            text=tr("Mit Passwort anmelden"),
            width=32,
            command=lambda: self._show_page("password"),
        ).pack(anchor="w", pady=3)
        ttk.Button(page, text=tr("Beenden"), width=32, command=self._quit).pack(
            anchor="w", pady=(12, 0)
        )
        return page

    def _build_pin_page(self, parent: tk.Widget) -> ttk.Frame:
        """Seite 2a: nur die PIN-Eingabe (verdeckt)."""
        page = ttk.Frame(parent)
        ttk.Label(page, text=tr("PIN"), font=("Segoe UI Semibold", 11)).pack(anchor="w")
        self.pin_var = tk.StringVar()
        self.pin_entry = ttk.Entry(page, textvariable=self.pin_var, show="•", width=26)
        self.pin_entry.pack(anchor="w", pady=(4, 0))
        buttons = ttk.Frame(page)
        buttons.pack(anchor="w", pady=(10, 0))
        ttk.Button(buttons, text=tr("Entsperren"), command=self._unlock_pin).pack(
            side="left"
        )
        ttk.Button(
            buttons, text=tr("Zurück"), command=lambda: self._show_page("choice")
        ).pack(side="left", padx=(8, 0))
        return page

    def _build_password_page(self, parent: tk.Widget) -> ttk.Frame:
        """Seite 2b: nur die Konto-Anmeldung (Passwort, optional 2FA)."""
        page = ttk.Frame(parent)
        ttk.Label(
            page, text=tr("Mit Passwort anmelden"), font=("Segoe UI Semibold", 11)
        ).pack(anchor="w")
        grid = ttk.Frame(page)
        grid.pack(anchor="w", pady=(6, 0))
        ttk.Label(grid, text=tr("Benutzername")).grid(
            row=0, column=0, sticky="w", pady=3, padx=(0, 8)
        )
        self.user_var = tk.StringVar(value=self.config.username)
        ttk.Entry(grid, textvariable=self.user_var, width=32).grid(
            row=0, column=1, sticky="we", pady=3
        )
        ttk.Label(grid, text=tr("Passwort")).grid(
            row=1, column=0, sticky="w", pady=3, padx=(0, 8)
        )
        self.password_var = tk.StringVar()
        self.password_entry = ttk.Entry(
            grid, textvariable=self.password_var, show="•", width=32
        )
        self.password_entry.grid(row=1, column=1, sticky="we", pady=3)
        ttk.Label(grid, text=tr("2FA-Code (falls aktiviert)")).grid(
            row=2, column=0, sticky="w", pady=3, padx=(0, 8)
        )
        self.totp_var = tk.StringVar()
        ttk.Entry(grid, textvariable=self.totp_var, width=32).grid(
            row=2, column=1, sticky="we", pady=3
        )
        buttons = ttk.Frame(page)
        buttons.pack(anchor="w", pady=(10, 0))
        self.login_button = ttk.Button(
            buttons, text=tr("Anmelden"), command=self._unlock_password
        )
        self.login_button.pack(side="left")
        self.device_button = ttk.Button(
            buttons,
            text=tr("Im Browser anmelden (Geräte-Code)"),
            command=self._device_login,
        )
        self.device_button.pack(side="left", padx=(8, 0))
        if self.lock.pin_set:
            ttk.Button(
                buttons, text=tr("Zurück"), command=lambda: self._show_page("choice")
            ).pack(side="left", padx=(8, 0))
        return page

    # -- Seitenwechsel -------------------------------------------------------
    def _show_page(self, name: str, *, focus: bool = True) -> None:
        """Eine der Seiten anzeigen („choice“, „pin“ oder „password“)."""
        if self._busy:
            return
        for page in self._pages.values():
            page.pack_forget()
        self._pages[name].pack(fill="both", expand=True)
        self._set_status("")
        if name == "pin":
            self._primary = self._unlock_pin
            target: tk.Widget | None = self.pin_entry
        elif name == "password":
            self._primary = self._unlock_password
            target = self.password_entry
        else:
            self._primary = None
            target = None
        if focus and target is not None:
            try:
                target.focus_set()
            except tk.TclError:
                pass
        self._center()

    def _run_primary(self) -> None:
        """Enter löst die Hauptaktion der aktuellen Seite aus."""
        if self._primary is not None:
            self._primary()

    def _center(self) -> None:
        """Dialog mittig (leicht oberhalb der Mitte) setzen – Größe bleibt."""
        dialog = self._dialog
        try:
            dialog.update_idletasks()
            width = dialog.winfo_reqwidth()
            height = dialog.winfo_reqheight()
            x = max(0, (dialog.winfo_screenwidth() - width) // 2)
            y = max(0, (dialog.winfo_screenheight() - height) // 3)
            dialog.geometry(f"+{x}+{y}")
        except tk.TclError:
            pass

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

    # -- Sperr-Hintergrund ---------------------------------------------------
    def _start_overlay(self) -> BlurOverlay | None:
        """Aufnahmefenster hinter dem Sperr-Bildschirm unscharf abdecken.

        Beim Start ist das Fenster **ausgeblendet** (``withdrawn``) – dann gibt es
        nichts zu verdecken und es wird auch keine Abdeckung nachgeholt (sie würde
        sonst nach dem Entsperren das frische Fenster überdecken). Ist das Fenster
        nur minimiert, legt die Abdeckung sich an, sobald es wieder erscheint.
        """
        try:
            if str(self._root.state()) == "withdrawn":
                return None
        except Exception:  # noqa: BLE001 - ohne Fensterzustand überspringen
            return None
        try:
            overlay = BlurOverlay(self._root, keep_above=self._dialog)
            overlay.show()
        except Exception:  # noqa: BLE001 - Sperren darf nie daran scheitern
            return None
        if overlay.active:
            return overlay
        overlay.close()
        return None

    def _close_overlay(self) -> None:
        overlay = self._overlay
        self._overlay = None
        if overlay is None:
            return
        try:
            overlay.close()
        except Exception:  # noqa: BLE001 - Aufräumen darf nicht werfen
            pass

    # -- Anzeige -------------------------------------------------------------
    def show(self) -> RecorderConfig | None:
        # Fensterinhalt hinter dem Sperr-Bildschirm verdecken (unscharf).
        self._overlay = self._start_overlay()
        try:
            # Erst sichtbar werden, dann greifen (``grab_set`` scheitert sonst auf
            # einem noch nicht abgebildeten Fenster – unter ``pythonw`` ein
            # stiller Abbruch). Der Sperr-Bildschirm liegt über der Abdeckung.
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
            self._show_page(self._initial_page)
            self._dialog.wait_window()
        finally:
            self._close_overlay()
        return self._result


__all__ = ["UnlockDialog"]
