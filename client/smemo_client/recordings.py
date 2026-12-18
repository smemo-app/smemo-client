"""Aufnahmen-Fenster des Clients (Tkinter): Ordner, Tags & Favoriten verwalten.

Zeigt die eigenen Aufnahmen mit Stern (Favorit) und **neutralen** Tag-Chips,
bietet einen Ordnerbaum (anlegen – auch verschachtelt –, umbenennen, löschen und
Aufnahmen verschieben), Filter (nur Favoriten, Tag, Ordner) sowie einen
Tag-Editor ohne Farbe. Netzwerk im Hintergrund-Thread (Muster ``_run``/``_poll``);
Tk nur im Hauptthread.
"""

from __future__ import annotations

import queue
import threading
import tkinter as tk
import webbrowser
from collections.abc import Callable
from pathlib import Path
from tkinter import messagebox, simpledialog, ttk
from typing import Any

from .api import SmemoApiClient
from .settings import RecorderConfig

ApiFactory = Callable[..., SmemoApiClient]

#: Eintrag im Verschieben-Feld für „in die Wurzel (kein Ordner)“.
ROOT_TARGET = "— Wurzel (kein Ordner) —"


class RecordingsDialog:
    """Aufnahmen mit Ordnern, Tags und Favoriten verwalten."""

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
        self._folders: list[dict[str, Any]] = []
        self._fav_only = False
        self._active_tag = ""
        #: Ordnerfilter: ``""`` = alle, ``"root"`` = Wurzel, sonst Ordner-ID.
        self._folder_filter = ""
        self._checked: dict[str, tk.BooleanVar] = {}
        self._move_by_label: dict[str, str] = {}
        self._build(root)
        self._reload()

    # -- Aufbau --------------------------------------------------------------
    def _build(self, root: tk.Tk) -> None:
        dialog = tk.Toplevel(root)
        self._dialog = dialog
        dialog.title("Smemo – Aufnahmen")
        dialog.geometry("960x600")
        dialog.minsize(760, 480)
        if root.winfo_viewable():
            try:
                dialog.transient(root)
            except tk.TclError:
                pass

        body = ttk.Frame(dialog, padding=12)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text="Aufnahmen", font=("Segoe UI Semibold", 14)).pack(anchor="w")

        panes = ttk.PanedWindow(body, orient="horizontal")
        panes.pack(fill="both", expand=True, pady=(6, 6))

        # Linke Spalte: Ordnerbaum
        left = ttk.Frame(panes, padding=(0, 0, 8, 0))
        panes.add(left, weight=1)
        ttk.Label(left, text="Ordner", font=("Segoe UI Semibold", 11)).pack(anchor="w")
        self._folder_tree = ttk.Treeview(left, show="tree", height=16)
        self._folder_tree.pack(fill="both", expand=True, pady=(4, 6))
        self._folder_tree.bind("<<TreeviewSelect>>", lambda _event: self._on_folder_select())
        folder_buttons = ttk.Frame(left)
        folder_buttons.pack(fill="x")
        ttk.Button(folder_buttons, text="Neu", width=6, command=self._new_folder).pack(side="left")
        ttk.Button(
            folder_buttons, text="Unterordner", command=self._new_subfolder
        ).pack(side="left", padx=(4, 0))
        folder_buttons2 = ttk.Frame(left)
        folder_buttons2.pack(fill="x", pady=(4, 0))
        ttk.Button(
            folder_buttons2, text="Umbenennen", command=self._rename_folder
        ).pack(side="left")
        ttk.Button(folder_buttons2, text="Löschen", command=self._delete_folder).pack(
            side="left", padx=(4, 0)
        )

        # Rechte Spalte: Filter + Aufnahmenliste
        right = ttk.Frame(panes, padding=(8, 0, 0, 0))
        panes.add(right, weight=3)

        filters = ttk.Frame(right)
        filters.pack(fill="x", pady=(0, 6))
        self._fav_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            filters, text="Nur Favoriten", variable=self._fav_var, command=self._apply_filters
        ).pack(side="left")
        ttk.Label(filters, text="Tag").pack(side="left", padx=(12, 4))
        self._tag_var = tk.StringVar(value="")
        self._tag_combo = ttk.Combobox(filters, textvariable=self._tag_var, state="readonly", width=16)
        self._tag_combo.pack(side="left")
        self._tag_combo.bind("<<ComboboxSelected>>", lambda _event: self._apply_filters())
        ttk.Button(filters, text="Aktualisieren", command=self._reload).pack(side="right")

        container = ttk.Frame(right)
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

        move_row = ttk.Frame(right)
        move_row.pack(fill="x", pady=(8, 0))
        ttk.Label(move_row, text="Angekreuzte verschieben nach").pack(side="left")
        self._move_var = tk.StringVar(value=ROOT_TARGET)
        self._move_combo = ttk.Combobox(
            move_row, textvariable=self._move_var, state="readonly", width=26
        )
        self._move_combo.pack(side="left", padx=(8, 6))
        ttk.Button(move_row, text="Verschieben", command=self._move_checked).pack(side="left")

        footer = ttk.Frame(body)
        footer.pack(fill="x")
        self.status = ttk.Label(footer, text="", foreground="#64748b")
        self.status.pack(side="left")
        ttk.Button(footer, text="Schließen", command=self._close).pack(side="right")

        dialog.protocol("WM_DELETE_WINDOW", self._close)

    # -- Helfer (Thread/Queue) -----------------------------------------------
    def _api(self) -> SmemoApiClient:
        make = self.api_factory or SmemoApiClient
        return make(
            self.config.url,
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
        folder = self._folder_filter or None

        def work() -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
            api = self._api()
            try:
                return api.list_sessions(folder=folder), api.list_tags(), api.list_folders()
            finally:
                api.close()

        self._run(work, self._reload_done, busy="Lade Aufnahmen …")

    def _reload_done(
        self,
        result: tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]],
    ) -> None:
        self._sessions, self._tags, self._folders = result
        labels = ["alle"] + [str(tag.get("label") or "") for tag in self._tags]
        self._tag_combo.configure(values=labels)
        if self._tag_var.get() not in labels:
            self._tag_var.set("alle")
        self._render_folders()
        self._render_move_targets()
        self._render()
        self.status.configure(text=f"{len(self._sessions)} Aufnahme(n).", foreground="#15803d")

    def _apply_filters(self) -> None:
        self._fav_only = bool(self._fav_var.get())
        active = self._tag_var.get()
        self._active_tag = "" if active in ("", "alle") else active
        self._render()

    # -- Ordnerbaum ----------------------------------------------------------
    def _render_folders(self) -> None:
        tree = self._folder_tree
        tree.delete(*tree.get_children())
        tree.insert("", "end", iid="all", text="Alle Aufnahmen")
        tree.insert("", "end", iid="root", text="Wurzel (ohne Ordner)")
        by_parent: dict[str, list[dict[str, Any]]] = {}
        for folder in self._folders:
            key = str(folder.get("parent_id") or "root")
            by_parent.setdefault(key, []).append(folder)

        def add(parent_iid: str, key: str) -> None:
            for folder in sorted(
                by_parent.get(key, []), key=lambda item: str(item.get("name") or "").lower()
            ):
                iid = str(folder["id"])
                tree.insert(
                    parent_iid, "end", iid=iid, text=str(folder.get("name") or "(ohne Namen)")
                )
                add(iid, iid)

        add("root", "root")
        target = self._folder_filter or "all"
        if tree.exists(target):
            tree.selection_set(target)
            tree.see(target)

    def _selected_folder_id(self) -> str:
        """Gewählte echte Ordner-ID – leer bei „Alle“/„Wurzel“/keiner Auswahl."""
        selection = self._folder_tree.selection()
        if not selection:
            return ""
        iid = selection[0]
        return "" if iid in ("", "all", "root") else str(iid)

    def _on_folder_select(self) -> None:
        selection = self._folder_tree.selection()
        if not selection:
            return
        iid = selection[0]
        new_filter = "" if iid == "all" else str(iid)
        if new_filter == self._folder_filter:
            return
        self._folder_filter = new_filter
        self._reload()

    def _render_move_targets(self) -> None:
        labels = [ROOT_TARGET]
        self._move_by_label = {}
        for folder in sorted(
            self._folders, key=lambda item: str(item.get("name") or "").lower()
        ):
            label = str(folder.get("name") or "(ohne Namen)")
            labels.append(label)
            self._move_by_label[label] = str(folder["id"])
        self._move_combo.configure(values=labels)
        if self._move_var.get() not in labels:
            self._move_var.set(ROOT_TARGET)

    def _new_folder(self) -> None:
        self._create_folder(parent_id=None)

    def _new_subfolder(self) -> None:
        parent_id = self._selected_folder_id()
        if not parent_id:
            self.status.configure(
                text="Bitte zuerst einen Ordner auswählen (Unterordner).", foreground="#b91c1c"
            )
            return
        self._create_folder(parent_id=parent_id)

    def _create_folder(self, *, parent_id: str | None) -> None:
        name = simpledialog.askstring(
            "Neuer Ordner", "Name des Ordners:", parent=self._dialog
        )
        if not name or not name.strip():
            return

        def work() -> dict[str, Any]:
            api = self._api()
            try:
                return api.create_folder(name.strip(), parent_id)
            finally:
                api.close()

        self._run(work, lambda _result: self._reload(), busy="Erstelle Ordner …")

    def _rename_folder(self) -> None:
        folder_id = self._selected_folder_id()
        if not folder_id:
            self.status.configure(
                text="Bitte einen Ordner zum Umbenennen auswählen.", foreground="#b91c1c"
            )
            return
        current = next(
            (folder for folder in self._folders if str(folder["id"]) == folder_id), {}
        )
        name = simpledialog.askstring(
            "Ordner umbenennen",
            "Neuer Name:",
            initialvalue=str(current.get("name") or ""),
            parent=self._dialog,
        )
        if not name or not name.strip():
            return

        def work() -> dict[str, Any]:
            api = self._api()
            try:
                return api.update_folder(folder_id, name=name.strip())
            finally:
                api.close()

        self._run(work, lambda _result: self._reload(), busy="Benenne Ordner um …")

    def _delete_folder(self) -> None:
        folder_id = self._selected_folder_id()
        if not folder_id:
            self.status.configure(
                text="Bitte einen Ordner zum Löschen auswählen.", foreground="#b91c1c"
            )
            return
        if not messagebox.askyesno(
            "Ordner löschen",
            "Ordner löschen? Unterordner und Aufnahmen wandern in den Elternordner.",
        ):
            return

        def work() -> None:
            api = self._api()
            try:
                api.delete_folder(folder_id)
            finally:
                api.close()

        def done(_result: object) -> None:
            if self._folder_filter == folder_id:
                self._folder_filter = ""
            self._reload()

        self._run(work, done, busy="Lösche Ordner …")

    def _move_checked(self) -> None:
        ids = [session_id for session_id, var in self._checked.items() if var.get()]
        if not ids:
            self.status.configure(
                text="Bitte mindestens eine Aufnahme ankreuzen.", foreground="#b91c1c"
            )
            return
        target = self._move_var.get()
        folder_id = None if target in ("", ROOT_TARGET) else self._move_by_label.get(target)

        def work() -> dict[str, Any]:
            api = self._api()
            try:
                return api.move_sessions(ids, folder_id)
            finally:
                api.close()

        self._run(work, lambda _result: self._reload(), busy="Verschiebe Aufnahmen …")

    # -- Liste ---------------------------------------------------------------
    def _render(self) -> None:
        for child in self._list.winfo_children():
            child.destroy()
        rows = [s for s in self._sessions if not self._fav_only or s.get("favorite")]
        if self._active_tag:
            rows = [
                s for s in rows
                if any(str(t.get("label")) == self._active_tag for t in (s.get("tags") or []))
            ]
        keep = {str(session["id"]) for session in rows}
        self._checked = {sid: var for sid, var in self._checked.items() if sid in keep}
        if not rows:
            ttk.Label(self._list, text="Keine Aufnahmen für diesen Filter.").pack(anchor="w", pady=6)
            return
        for session in rows:
            self._render_row(session)

    def _render_row(self, session: dict[str, Any]) -> None:
        row = ttk.Frame(self._list)
        row.pack(fill="x", pady=2)
        session_id = str(session["id"])
        check = self._checked.get(session_id)
        if check is None:
            check = tk.BooleanVar(value=False)
            self._checked[session_id] = check
        ttk.Checkbutton(row, variable=check).pack(side="left")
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
                chips, text=str(tag.get("label") or ""), background="#e2e8f0",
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
        current = {str(t.get("label")) for t in session.get("tags") or []}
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
            tags = [{"label": label} for label, var in vars_map.items() if var.get()]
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
