"""Aufnahmen-Fenster des Clients (Tkinter): Tags & Favoriten verwalten.

Zeigt die eigenen Aufnahmen mit Stern (Favorit) und farbigen Tag-Chips, bietet
Filter (nur Favoriten, Tag) sowie einen Tag-Editor. Netzwerk im Hintergrund-
Thread (Muster ``_run``/``_poll``); Tk nur im Hauptthread.
"""

from __future__ import annotations

import queue
import threading
import tkinter as tk
import webbrowser
from collections.abc import Callable
from pathlib import Path
from tkinter import colorchooser, messagebox, ttk
from typing import Any

from .api import SmemoApiClient
from .settings import RecorderConfig

ApiFactory = Callable[..., SmemoApiClient]

TAG_COLORS = ["#5b9dff", "#7ee0b8", "#f2c14e", "#f2777a", "#b18cff", "#4dd4c4"]


class RecordingsDialog:
    """Aufnahmen mit Tags/Favoriten verwalten."""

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
        self._busy = False
        self._queue: queue.Queue[tuple[Callable[[Any], None] | None, Any]] = queue.Queue()
        self._sessions: list[dict[str, Any]] = []
        self._tags: list[dict[str, Any]] = []
        self._fav_only = False
        self._active_tag = ""
        self._build(root)
        self._reload()

    # -- Aufbau --------------------------------------------------------------
    def _build(self, root: tk.Tk) -> None:
        dialog = tk.Toplevel(root)
        self._dialog = dialog
        dialog.title("Smemo – Aufnahmen")
        dialog.geometry("820x560")
        dialog.minsize(680, 460)
        if root.winfo_viewable():
            try:
                dialog.transient(root)
            except tk.TclError:
                pass

        body = ttk.Frame(dialog, padding=12)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text="Aufnahmen", font=("Segoe UI Semibold", 14)).pack(anchor="w")

        filters = ttk.Frame(body)
        filters.pack(fill="x", pady=(6, 6))
        self._fav_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            filters, text="Nur Favoriten", variable=self._fav_var, command=self._apply_filters
        ).pack(side="left")
        ttk.Label(filters, text="Tag").pack(side="left", padx=(12, 4))
        self._tag_var = tk.StringVar(value="")
        self._tag_combo = ttk.Combobox(filters, textvariable=self._tag_var, state="readonly", width=18)
        self._tag_combo.pack(side="left")
        self._tag_combo.bind("<<ComboboxSelected>>", lambda _event: self._apply_filters())
        ttk.Button(filters, text="Aktualisieren", command=self._reload).pack(side="right")

        # Scrollbarer Bereich mit farbigen Chips
        container = ttk.Frame(body)
        container.pack(fill="both", expand=True)
        self._canvas = tk.Canvas(container, highlightthickness=0)
        scroll = ttk.Scrollbar(container, orient="vertical", command=self._canvas.yview)
        self._list = ttk.Frame(self._canvas)
        self._canvas.create_window((0, 0), window=self._list, anchor="nw")
        self._canvas.configure(yscrollcommand=scroll.set)
        self._canvas.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self._list.bind(
            "<Configure>", lambda _event: self._canvas.configure(scrollregion=self._canvas.bbox("all"))
        )

        footer = ttk.Frame(body)
        footer.pack(fill="x", pady=(8, 0))
        self.status = ttk.Label(footer, text="", foreground="#64748b")
        self.status.pack(side="left")
        ttk.Button(footer, text="Schließen", command=self._close).pack(side="right")

        dialog.protocol("WM_DELETE_WINDOW", self._close)

    # -- Helfer (Thread/Queue) -----------------------------------------------
    def _api(self) -> SmemoApiClient:
        make = self.api_factory or SmemoApiClient
        return make(
            self.config.url,
            self.config.token,
            session_token=self.config.session_token,
            timeout=30.0,
            ca_bundle=self.config.ca_bundle,
        )

    def _run(self, work: Callable[[], Any], done: Callable[[Any], None], *, busy: str) -> None:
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
        self._dialog.after(60, self._poll)

    def _poll(self) -> None:
        if not self._dialog.winfo_exists():
            return
        try:
            handler, payload = self._queue.get_nowait()
        except queue.Empty:
            self._dialog.after(60, self._poll)
            return
        self._busy = False
        if handler is None:
            self.status.configure(text=str(payload), foreground="#b91c1c")
            return
        handler(payload)

    # -- Daten ---------------------------------------------------------------
    def _reload(self) -> None:
        def work() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
            api = self._api()
            try:
                return api.list_sessions(), api.list_tags()
            finally:
                api.close()

        self._run(work, self._reload_done, busy="Lade Aufnahmen …")

    def _reload_done(self, result: tuple[list[dict[str, Any]], list[dict[str, Any]]]) -> None:
        self._sessions, self._tags = result
        labels = ["alle"] + [str(tag.get("label") or "") for tag in self._tags]
        self._tag_combo.configure(values=labels)
        if self._tag_var.get() not in labels:
            self._tag_var.set("alle")
        self._render()
        self.status.configure(text=f"{len(self._sessions)} Aufnahme(n).", foreground="#15803d")

    def _apply_filters(self) -> None:
        self._fav_only = bool(self._fav_var.get())
        active = self._tag_var.get()
        self._active_tag = "" if active in ("", "alle") else active
        self._render()

    def _render(self) -> None:
        for child in self._list.winfo_children():
            child.destroy()
        rows = [s for s in self._sessions if not self._fav_only or s.get("favorite")]
        if self._active_tag:
            rows = [
                s for s in rows
                if any(str(t.get("label")) == self._active_tag for t in (s.get("tags") or []))
            ]
        if not rows:
            ttk.Label(self._list, text="Keine Aufnahmen für diesen Filter.").pack(anchor="w", pady=6)
            return
        for session in rows:
            self._render_row(session)

    def _render_row(self, session: dict[str, Any]) -> None:
        row = ttk.Frame(self._list)
        row.pack(fill="x", pady=2)
        star = "★" if session.get("favorite") else "☆"
        ttk.Button(
            row, text=star, width=3,
            command=lambda s=session: self._toggle_fav(s),
        ).pack(side="left")
        info = ttk.Frame(row)
        info.pack(side="left", fill="x", expand=True, padx=(6, 0))
        ttk.Label(info, text=str(session.get("title") or "(ohne Titel)")).pack(anchor="w")
        chips = ttk.Frame(info)
        chips.pack(anchor="w")
        for tag in session.get("tags") or []:
            tk.Label(
                chips, text=str(tag.get("label") or ""), background=str(tag.get("color") or "#5b9dff"),
                foreground="#0b1220", padx=6,
            ).pack(side="left", padx=(0, 4))
        ttk.Button(row, text="Tags …", command=lambda s=session: self._edit_tags(s)).pack(side="right")
        ttk.Button(row, text="Öffnen", command=lambda s=session: self._open(s)).pack(side="right", padx=(0, 6))
        ttk.Button(row, text="Löschen", command=lambda s=session: self._delete(s)).pack(side="right", padx=(0, 6))

    # -- Aktionen ------------------------------------------------------------
    def _toggle_fav(self, session: dict[str, Any]) -> None:
        session_id = str(session["id"])
        value = not bool(session.get("favorite"))

        def work() -> None:
            api = self._api()
            try:
                api.set_session_favorite(session_id, value)
            finally:
                api.close()

        def done(_result: object) -> None:
            session["favorite"] = value
            self._render()

        self._run(work, done, busy="Speichere Favorit …")

    def _open(self, session: dict[str, Any]) -> None:
        webbrowser.open(f"{self.config.url}/sessions/{session['id']}")

    def _delete(self, session: dict[str, Any]) -> None:
        if not messagebox.askyesno("Löschen", "Aufnahme inkl. Audio löschen?"):
            return
        session_id = str(session["id"])

        def work() -> None:
            api = self._api()
            try:
                api.delete_session(session_id)
            finally:
                api.close()

        self._run(work, lambda _r: self._reload(), busy="Lösche …")

    def _edit_tags(self, session: dict[str, Any]) -> None:
        current = {str(t.get("label")): str(t.get("color") or "#5b9dff") for t in session.get("tags") or []}
        known = [str(t.get("label") or "") for t in self._tags]
        for label in current:
            if label not in known:
                known.append(label)

        dialog = tk.Toplevel(self._dialog)
        dialog.title("Tags")
        dialog.geometry("360x420")
        dialog.transient(self._dialog)
        body = ttk.Frame(dialog, padding=10)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text="Tags für diese Aufnahme:").pack(anchor="w")
        vars_map: dict[str, tk.BooleanVar] = {}
        for label in known:
            var = tk.BooleanVar(value=label in current)
            vars_map[label] = var
            ttk.Checkbutton(body, text=label, variable=var).pack(anchor="w")
        add_row = ttk.Frame(body)
        add_row.pack(fill="x", pady=(8, 0))
        entry = ttk.Entry(add_row)
        entry.pack(side="left", fill="x", expand=True)
        color = {"value": TAG_COLORS[0]}

        def pick_color() -> None:
            chosen = colorchooser.askcolor(color=color["value"], parent=dialog)
            if chosen and chosen[1]:
                color["value"] = chosen[1]
                color_btn.configure(background=chosen[1])

        color_btn = tk.Button(add_row, text="Farbe", command=pick_color, width=6)
        color_btn.pack(side="left", padx=(6, 0))

        def add() -> None:
            label = entry.get().strip()
            if not label:
                return
            if label not in vars_map:
                var = tk.BooleanVar(value=True)
                vars_map[label] = var
                ttk.Checkbutton(body, text=label, variable=var).pack(anchor="w")
            else:
                vars_map[label].set(True)
            entry.delete(0, tk.END)

        ttk.Button(add_row, text="+", width=3, command=add).pack(side="left", padx=(6, 0))

        def save() -> None:
            tags = [
                {"label": label, "color": current.get(label, color["value"])}
                for label, var in vars_map.items() if var.get()
            ]
            dialog.destroy()
            self._save_tags(session, tags)

        ttk.Button(body, text="Speichern", command=save).pack(anchor="e", pady=(10, 0))

    def _save_tags(self, session: dict[str, Any], tags: list[dict[str, str]]) -> None:
        session_id = str(session["id"])

        def work() -> list[dict[str, Any]]:
            api = self._api()
            try:
                return api.set_session_tags(session_id, tags)
            finally:
                api.close()

        def done(new_tags: list[dict[str, Any]]) -> None:
            session["tags"] = new_tags
            self._reload()

        self._run(work, done, busy="Speichere Tags …")

    # -- Fenster -------------------------------------------------------------
    def _close(self) -> None:
        try:
            self._dialog.grab_release()
        except tk.TclError:
            pass
        self._dialog.destroy()

    def show(self) -> None:
        try:
            self._dialog.deiconify()
            self._dialog.lift()
            self._dialog.update_idletasks()
        except tk.TclError:
            pass
        self._dialog.wait_window()


__all__ = ["RecordingsDialog"]
