"""Geräte-Anmeldung des Aufnahme-Clients (RFC 8628).

Der native Client kann **keine Passkeys/WebAuthn** verwenden. Für Konten mit
passwortloser Anmeldung (oder wahlweise auch für Passwort-Konten) gibt es
deshalb den Geräte-Code:

1. Die App holt einen kurzen Code (:meth:`DeviceLoginRunner.start`).
2. Der Browser öffnet die Bestätigungsseite; dort meldet man sich an (Passkey
   **oder** Passwort) und bestätigt den Code.
3. Die App fragt im Hintergrund den Status ab und erhält bei Bestätigung die
   Sitzung – wie bei einer normalen Anmeldung.

Die Netzwerkaufrufe laufen in einem Hintergrund-Thread; Tk wird nur im
Hauptthread angefasst (Ergebnisse kommen über eine Queue).
"""

from __future__ import annotations

import queue
import threading
import time
import tkinter as tk
import webbrowser
from dataclasses import dataclass, replace
from pathlib import Path
from tkinter import ttk
from typing import Any, Callable

from .api import SmemoApiClient
from .i18n import tr
from .settings import RecorderConfig, save_config

ApiFactory = Callable[..., SmemoApiClient]
#: Abfrage-Intervall, falls der Server keines mitteilt.
DEFAULT_POLL_SECONDS = 5


@dataclass(frozen=True, slots=True)
class DeviceLogin:
    """Vom Server ausgestellte Geräte-Anmeldung."""

    device_code: str
    user_code: str
    verification_uri: str
    verification_uri_complete: str
    expires_in: int
    interval: int


class DeviceLoginRunner:
    """Startet die Geräte-Anmeldung und fragt den Status im Hintergrund ab.

    Ereignisse landen in :attr:`events` (thread-sicher):
    ``("started", DeviceLogin)``, ``("approved", (user, token))``,
    ``("denied", None)``, ``("expired", None)``, ``("error", "<text>")``.
    """

    def __init__(
        self,
        config: RecorderConfig,
        *,
        api_factory: ApiFactory | None = None,
        client_name: str = "Smemo Aufnahme",
    ) -> None:
        self.config = config
        self.api_factory = api_factory
        self.client_name = client_name
        self.events: queue.Queue[tuple[str, Any]] = queue.Queue()
        self.info: DeviceLogin | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _client(self, timeout: float = 12.0) -> SmemoApiClient:
        make = self.api_factory or SmemoApiClient
        return make(self.config.url, timeout=timeout, ca_bundle=self.config.ca_bundle)

    def _run(self) -> None:
        api = self._client()
        try:
            started = api.device_start(self.client_name)
        except Exception as exc:  # noqa: BLE001 - Meldung statt Absturz
            self.events.put(("error", str(exc)))
            return
        finally:
            api.close()
        self.info = DeviceLogin(
            device_code=str(started.get("device_code") or ""),
            user_code=str(started.get("user_code") or ""),
            verification_uri=str(started.get("verification_uri") or ""),
            verification_uri_complete=str(started.get("verification_uri_complete") or ""),
            expires_in=max(30, int(started.get("expires_in") or 600)),
            interval=max(1, int(started.get("interval") or DEFAULT_POLL_SECONDS)),
        )
        self.events.put(("started", self.info))
        deadline = time.monotonic() + self.info.expires_in
        while not self._stop.is_set() and time.monotonic() < deadline:
            api = self._client()
            try:
                result = api.device_poll(self.info.device_code)
            except Exception as exc:  # noqa: BLE001 - Meldung statt Absturz
                self.events.put(("error", str(exc)))
                return
            finally:
                api.close()
            status = str(result.get("status") or "")
            if status == "approved":
                token = str(result.get("token") or "")
                if not token:
                    self.events.put(
                        ("error", tr("Anmeldung lieferte keine Sitzung."))
                    )
                    return
                self.events.put(("approved", (result.get("user") or {}, token)))
                return
            if status == "denied":
                self.events.put(("denied", None))
                return
            if status == "expired":
                self.events.put(("expired", None))
                return
            wait = self.info.interval
            if status == "slow_down":
                wait = max(1, int(result.get("interval") or wait))
            self._stop.wait(wait)
        if not self._stop.is_set():
            self.events.put(("expired", None))


class DeviceLoginDialog:
    """Modaler Dialog für die Geräte-Anmeldung.

    ``show()`` liefert die neue Konfiguration (mit Sitzung) oder ``None``
    (abgebrochen/abgelehnt/abgelaufen).
    """

    def __init__(
        self,
        root: tk.Tk,
        *,
        config: RecorderConfig,
        config_file: Path,
        api_factory: ApiFactory | None = None,
    ) -> None:
        self.config = config
        self.config_file = Path(config_file)
        self.api_factory = api_factory
        self._result: RecorderConfig | None = None
        self._runner: DeviceLoginRunner | None = None
        self._job: str | None = None
        self._build(root)

    def _build(self, root: tk.Tk) -> None:
        dialog = tk.Toplevel(root)
        self._dialog = dialog
        dialog.title(tr("Smemo Aufnahme – mit Geräte-Code anmelden"))
        dialog.resizable(False, False)
        if root.winfo_viewable():
            try:
                dialog.transient(root)
            except tk.TclError:
                pass

        body = ttk.Frame(dialog, padding=20)
        body.pack(fill="both", expand=True)
        ttk.Label(
            body,
            text=tr("Mit Geräte-Code anmelden"),
            font=("Segoe UI Semibold", 14),
        ).pack(anchor="w")
        ttk.Label(
            body,
            text=tr(
                "Im Browser anmelden (Passkey oder Passwort) und den Code dort "
                "bestätigen. Die App erhält danach automatisch die Sitzung."
            ),
            wraplength=420,
            justify="left",
        ).pack(anchor="w", pady=(2, 12))

        self.code_label = ttk.Label(
            body, text="…", font=("Consolas", 22, "bold"), anchor="center"
        )
        self.code_label.pack(fill="x", pady=(0, 8))

        self.url_label = ttk.Label(body, text="", wraplength=420, justify="left")
        self.url_label.pack(anchor="w")

        self.status = ttk.Label(
            body, text=tr("Code wird erzeugt …"), wraplength=420, justify="left"
        )
        self.status.pack(anchor="w", pady=(10, 0))

        buttons = ttk.Frame(body)
        buttons.pack(fill="x", pady=(14, 0))
        self.open_button = ttk.Button(
            buttons, text=tr("Browser öffnen"), command=self._open_browser, state="disabled"
        )
        self.open_button.pack(side="left")
        self.retry_button = ttk.Button(
            buttons, text=tr("Neu starten"), command=self._restart, state="disabled"
        )
        self.retry_button.pack(side="left", padx=(8, 0))
        ttk.Button(buttons, text=tr("Abbrechen"), command=self._cancel).pack(side="right")

        dialog.protocol("WM_DELETE_WINDOW", self._cancel)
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

    # -- Ablauf --------------------------------------------------------------
    def _set_status(self, text: str, *, bad: bool = False) -> None:
        self.status.configure(text=text, foreground="#b91c1c" if bad else "#334155")

    def _start(self) -> None:
        self.code_label.configure(text="…")
        self.url_label.configure(text="")
        self.open_button.configure(state="disabled")
        self.retry_button.configure(state="disabled")
        self._set_status(tr("Code wird erzeugt …"))
        self._runner = DeviceLoginRunner(
            self.config, api_factory=self.api_factory, client_name=tr("Smemo Aufnahme")
        )
        self._runner.start()
        self._job = self._dialog.after(200, self._poll)

    def _restart(self) -> None:
        if self._runner is not None:
            self._runner.stop()
        self._start()

    def _open_browser(self) -> None:
        info = self._runner.info if self._runner else None
        if info is None:
            return
        target = info.verification_uri_complete or info.verification_uri
        try:
            webbrowser.open(target)
        except Exception:  # noqa: BLE001 - Browser ist optional
            self._set_status(
                tr("Bitte manuell öffnen: {target}").format(target=target), bad=True
            )

    def _poll(self) -> None:
        self._job = None
        runner = self._runner
        if runner is None or not self._dialog.winfo_exists():
            return
        try:
            kind, payload = runner.events.get_nowait()
        except queue.Empty:
            self._job = self._dialog.after(200, self._poll)
            return
        if kind == "started":
            info: DeviceLogin = payload
            self.code_label.configure(text=info.user_code)
            target = info.verification_uri_complete or info.verification_uri
            self.url_label.configure(text=target)
            self.open_button.configure(state="normal")
            self._set_status(tr("Warte auf Bestätigung im Browser …"))
            self._open_browser()
            self._job = self._dialog.after(200, self._poll)
            return
        if kind == "approved":
            user, token = payload
            username = str((user or {}).get("username") or self.config.username or "")
            updated = replace(self.config, username=username, session_token=str(token))
            try:
                save_config(updated, self.config_file)
            except OSError as exc:
                self._set_status(
                    tr("Angemeldet, aber nicht gespeichert: {error}").format(error=exc),
                    bad=True,
                )
            self._result = updated
            self._dialog.destroy()
            return
        messages = {
            "denied": tr("Im Browser abgelehnt – bitte erneut versuchen."),
            "expired": tr("Der Code ist abgelaufen – bitte neu starten."),
        }
        self.retry_button.configure(state="normal")
        self.open_button.configure(state="disabled")
        self._set_status(messages.get(kind, str(payload)), bad=True)

    def _cancel(self) -> None:
        if self._runner is not None:
            self._runner.stop()
        self._result = None
        self._dialog.destroy()

    def show(self) -> RecorderConfig | None:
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
            self._dialog.after(300, lambda: self._dialog.attributes("-topmost", False))
        except tk.TclError:
            pass
        try:
            self._dialog.grab_set()
        except tk.TclError:
            pass
        self._start()
        self._dialog.wait_window()
        if self._runner is not None:
            self._runner.stop()
        return self._result


__all__ = ["DeviceLogin", "DeviceLoginDialog", "DeviceLoginRunner"]
