"""Chat-Fenster des Aufnahme-Clients (Tkinter).

Freie Unterhaltung mit dem Modell – getrennt von den Aufnahmen. Links die
Chat-Liste (neu/löschen), rechts der Verlauf; unten die Eingabe mit Modellwahl,
Fähigkeiten-Anzeige, umschaltbaren Skills und Anhang.

Die Antwort wird **gestreamt**: Die eigene Nachricht erscheint sofort, danach
„denkt nach …“, dann die Antwort Stück für Stück.

Die Netzwerkaufrufe laufen im Hintergrund-Thread; Tk wird nur im Hauptthread
angefasst (gleiches Muster wie :mod:`smemo_client.account`).
"""

from __future__ import annotations

import queue
import threading
import tkinter as tk
import webbrowser
from collections.abc import Callable
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any

from .api import SmemoApiClient
from .settings import RecorderConfig

ApiFactory = Callable[..., SmemoApiClient]

CAPABILITY_LABELS = {
    "text": "Text",
    "vision": "Bilder",
    "audio": "Audio",
    "tools": "Werkzeuge",
}


def _fmt_ms(value: Any) -> str:
    total = max(0, int(value or 0) // 1000)
    return f"{total // 60}:{total % 60:02d}"


class ChatDialog:
    """Unterhaltung mit dem Modell: Chats verwalten, Nachrichten senden/streamen."""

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
        self._chats: list[dict[str, Any]] = []
        self._models: list[dict[str, Any]] = []
        self._skills: list[dict[str, Any]] = []
        self._model_by_label: dict[str, dict[str, Any]] = {}
        self._current: dict[str, Any] | None = None
        self._messages: list[dict[str, Any]] = []
        self._pending: list[dict[str, Any]] = []
        self._skill_vars: dict[str, tk.BooleanVar] = {}
        self._stream: dict[str, Any] | None = None
        self._user_msg: dict[str, Any] | None = None
        self._dirty = False
        self._build(root)
        self._load_catalog()
        self._load_chats()

    # -- Aufbau --------------------------------------------------------------
    def _build(self, root: tk.Tk) -> None:
        dialog = tk.Toplevel(root)
        self._dialog = dialog
        dialog.title("Smemo – Chat")
        dialog.geometry("900x660")
        dialog.minsize(760, 520)
        if root.winfo_viewable():
            try:
                dialog.transient(root)
            except tk.TclError:
                pass

        body = ttk.Frame(dialog, padding=12)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text="Chat", font=("Segoe UI Semibold", 14)).pack(anchor="w")

        panes = ttk.PanedWindow(body, orient="horizontal")
        panes.pack(fill="both", expand=True, pady=(8, 8))

        # Linke Spalte: Chat-Liste
        left = ttk.Frame(panes, padding=6)
        panes.add(left, weight=1)
        self.chat_list = tk.Listbox(left, exportselection=False, height=20)
        self.chat_list.pack(fill="both", expand=True)
        self.chat_list.bind("<<ListboxSelect>>", lambda _event: self._select_from_list())
        left_buttons = ttk.Frame(left)
        left_buttons.pack(fill="x", pady=(6, 0))
        ttk.Button(left_buttons, text="Neuer Chat", command=self._new_chat).pack(
            side="left"
        )
        ttk.Button(left_buttons, text="Löschen", command=self._delete_chat).pack(
            side="left", padx=(6, 0)
        )

        # Rechte Spalte: Verlauf + Eingabe
        right = ttk.Frame(panes, padding=6)
        panes.add(right, weight=3)
        title_row = ttk.Frame(right)
        title_row.pack(fill="x")
        ttk.Label(title_row, text="Titel").pack(side="left")
        self.title_var = tk.StringVar()
        self.title_entry = ttk.Entry(title_row, textvariable=self.title_var)
        self.title_entry.pack(side="left", fill="x", expand=True, padx=(8, 0))
        self.title_entry.bind("<FocusOut>", lambda _event: self._rename_chat())

        context_row = ttk.Frame(right)
        context_row.pack(fill="x", pady=(4, 0))
        ttk.Label(context_row, text="Kontext").pack(side="left")
        self.context_label = ttk.Label(context_row, text="kein Kontext", foreground="#64748b")
        self.context_label.pack(side="left", padx=(8, 0))
        ttk.Button(context_row, text="Kontext wählen …", command=self._choose_context).pack(side="right")
        ttk.Button(context_row, text="Kontext löschen", command=self._clear_context).pack(side="right", padx=(0, 6))

        self.messages = tk.Text(right, wrap="word", height=18, state="disabled")
        self.messages.pack(fill="both", expand=True, pady=(6, 6))
        self.messages.tag_configure("user", foreground="#1d4ed8")
        self.messages.tag_configure("assistant", foreground="#0f172a")
        self.messages.tag_configure("error", foreground="#b91c1c")
        self.messages.tag_configure("meta", foreground="#64748b")
        self.messages.tag_configure("source", foreground="#1d4ed8", underline=True)

        # Modell + Fähigkeiten
        model_row = ttk.Frame(right)
        model_row.pack(fill="x")
        ttk.Label(model_row, text="Modell").pack(side="left")
        self.model_var = tk.StringVar()
        self.model_combo = ttk.Combobox(
            model_row, textvariable=self.model_var, state="readonly"
        )
        self.model_combo.pack(side="left", fill="x", expand=True, padx=(8, 0))
        self.model_combo.bind("<<ComboboxSelected>>", lambda _event: self._model_changed())
        self.caps_label = ttk.Label(right, text="", foreground="#64748b")
        self.caps_label.pack(anchor="w", pady=(2, 4))

        # Skills
        options_row = ttk.Frame(right)
        options_row.pack(fill="x")
        self.skills_frame = ttk.Labelframe(options_row, text="Skills")
        self.skills_frame.pack(side="left", fill="x", expand=True)

        # Anhänge
        self.pending_label = ttk.Label(right, text="", foreground="#64748b")
        self.pending_label.pack(anchor="w")

        # Eingabe
        composer = ttk.Frame(right)
        composer.pack(fill="x", pady=(4, 0))
        self.input = tk.Text(composer, wrap="word", height=3)
        self.input.pack(side="left", fill="both", expand=True)
        self.input.bind("<Control-Return>", lambda _event: self._send())
        buttons = ttk.Frame(composer)
        buttons.pack(side="right", fill="y", padx=(6, 0))
        ttk.Button(buttons, text="Anhang …", command=self._attach).pack(fill="x")
        self.send_button = ttk.Button(buttons, text="Senden", command=self._send)
        self.send_button.pack(fill="x", pady=(4, 0))

        footer = ttk.Frame(body)
        footer.pack(fill="x")
        self.status = ttk.Label(footer, text="", wraplength=700, justify="left")
        self.status.pack(side="left", fill="x", expand=True)
        ttk.Button(footer, text="Schließen", command=self._close).pack(side="right")

        dialog.protocol("WM_DELETE_WINDOW", self._close)
        dialog.bind("<Escape>", lambda _event: self._close())

    # -- Helfer (Thread/Queue) -----------------------------------------------
    def _api(self) -> SmemoApiClient:
        make = self.api_factory or SmemoApiClient
        return make(
            self.config.url,
            self.config.token,
            session_token=self.config.session_token,
            timeout=120.0,
            ca_bundle=self.config.ca_bundle,
        )

    def _post(self, handler: Callable[[Any], None] | None, payload: Any) -> None:
        self._queue.put((handler, payload))

    def _run(self, work: Callable[[], Any], done: Callable[[Any], None], *, busy: str) -> None:
        """Einmalige Hintergrund-Aktion; Ergebnis wird im Hauptthread verarbeitet."""
        if self._busy:
            return
        self._busy = True
        self.status.configure(text=busy, foreground="#334155")

        def runner() -> None:
            try:
                result = work()
            except Exception as exc:  # noqa: BLE001 - Meldung statt Absturz
                self._post(None, exc)
            else:
                def wrapped(payload: Any, _done: Callable[[Any], None] = done) -> None:
                    self._busy = False
                    _done(payload)

                self._post(wrapped, result)

        threading.Thread(target=runner, daemon=True).start()
        self._dialog.after(60, self._poll)

    def _poll(self) -> None:
        """Alle anstehenden Ereignisse abarbeiten, dann einmal neu rendern."""
        if not self._dialog.winfo_exists():
            return
        try:
            while True:
                handler, payload = self._queue.get_nowait()
                if handler is None:
                    self._busy = False
                    self._show_error(payload)
                else:
                    handler(payload)
        except queue.Empty:
            pass
        if self._dirty:
            self._dirty = False
            self._render_transcript()
        if self._busy:
            self._dialog.after(60, self._poll)

    def _show_error(self, exc: object) -> None:
        text = str(exc)
        if "401" in text or "Anmeldung erforderlich" in text:
            text = "Anmeldung erforderlich – bitte im Konto-Dialog anmelden."
        self.status.configure(text=text, foreground="#b91c1c")

    def _ok(self, text: str) -> None:
        self.status.configure(text=text, foreground="#15803d")

    # -- Katalog (Modelle/Skills) --------------------------------------------
    def _load_catalog(self) -> None:
        def work() -> tuple[dict[str, Any], list[dict[str, Any]]]:
            api = self._api()
            try:
                return api.chat_models(), api.chat_skills()
            finally:
                api.close()

        self._run(work, self._catalog_done, busy="Lade Modelle …")

    def _catalog_done(self, result: tuple[dict[str, Any], list[dict[str, Any]]]) -> None:
        catalog, skills = result
        self._skills = skills
        self._models = []
        self._model_by_label = {}
        labels: list[str] = []
        for provider in catalog.get("providers", []):
            for model in provider.get("models", []):
                entry = {**model, "provider": provider.get("name", "")}
                label = f"{provider.get('name')} · {model.get('id')}"
                self._models.append(entry)
                self._model_by_label[label] = entry
                labels.append(label)
        self.model_combo.configure(values=labels)
        self._render_skills()
        self._ok("Modelle geladen.")

    def _render_skills(self) -> None:
        for child in self.skills_frame.winfo_children():
            child.destroy()
        self._skill_vars = {}
        for skill in self._skills:
            var = tk.BooleanVar(value=False)
            self._skill_vars[str(skill["key"])] = var
            check = ttk.Checkbutton(
                self.skills_frame,
                text=str(skill.get("title") or skill["key"]),
                variable=var,
                command=self._skills_changed,
            )
            check.pack(side="left", padx=(0, 8))

    def _skills_changed(self) -> None:
        if self._current is None:
            return
        active = [key for key, var in self._skill_vars.items() if var.get()]
        chat_id = str(self._current["id"])

        def work() -> dict[str, Any]:
            api = self._api()
            try:
                return api.update_chat(chat_id, skills=active)
            finally:
                api.close()

        self._run(work, lambda chat: self._apply_chat(chat, keep_selection=True), busy="Speichere Skills …")

    # -- Chat-Liste ----------------------------------------------------------
    def _load_chats(self) -> None:
        def work() -> list[dict[str, Any]]:
            api = self._api()
            try:
                return api.list_chats()
            finally:
                api.close()

        self._run(work, self._chats_done, busy="Lade Chats …")

    def _chats_done(self, chats: list[dict[str, Any]]) -> None:
        self._chats = chats
        self.chat_list.delete(0, tk.END)
        for chat in chats:
            title = chat.get("title") or "Neuer Chat"
            self.chat_list.insert(tk.END, f"{title}  ({chat.get('message_count', 0)})")
        if self._current is not None:
            for index, chat in enumerate(chats):
                if str(chat["id"]) == str(self._current["id"]):
                    self.chat_list.selection_clear(0, tk.END)
                    self.chat_list.selection_set(index)
                    break
        self._ok(f"{len(chats)} Chat(s).")

    def _select_from_list(self) -> None:
        selection = self.chat_list.curselection()
        if not selection:
            return
        index = int(selection[0])
        if 0 <= index < len(self._chats):
            self._open_chat(str(self._chats[index]["id"]))

    def _new_chat(self) -> None:
        def work() -> dict[str, Any]:
            api = self._api()
            try:
                return api.create_chat()
            finally:
                api.close()

        def done(chat: dict[str, Any]) -> None:
            self._messages = []
            self._apply_chat(chat)
            self._render_transcript()
            self._load_chats()
            self.input.focus_set()

        self._run(work, done, busy="Erstelle Chat …")

    def _delete_chat(self) -> None:
        if self._current is None:
            return
        if not messagebox.askyesno("Chat löschen", "Diesen Chat mit allen Nachrichten löschen?"):
            return
        chat_id = str(self._current["id"])

        def work() -> None:
            api = self._api()
            try:
                api.delete_chat(chat_id)
            finally:
                api.close()

        def done(_result: object) -> None:
            self._current = None
            self._pending = []
            self._messages = []
            self._render_pending()
            self._render_transcript()
            self.title_var.set("")
            self._load_chats()

        self._run(work, done, busy="Lösche Chat …")

    def _rename_chat(self) -> None:
        if self._current is None:
            return
        title = self.title_var.get().strip()
        if title == (self._current.get("title") or ""):
            return
        chat_id = str(self._current["id"])

        def work() -> dict[str, Any]:
            api = self._api()
            try:
                return api.update_chat(chat_id, title=title)
            finally:
                api.close()

        self._run(work, lambda chat: self._apply_chat(chat, keep_selection=True), busy="Speichere Titel …")

    # -- Verlauf -------------------------------------------------------------
    def _open_chat(self, chat_id: str) -> None:
        def work() -> dict[str, Any]:
            api = self._api()
            try:
                return api.get_chat(chat_id)
            finally:
                api.close()

        self._run(work, self._detail_done, busy="Lade Verlauf …")

    def _detail_done(self, payload: dict[str, Any]) -> None:
        self._apply_chat(payload.get("chat") or {}, keep_selection=True)
        self._messages = list(payload.get("messages") or [])
        self._render_transcript()

    def _apply_chat(self, chat: dict[str, Any], *, keep_selection: bool = False) -> None:
        self._current = chat
        self.title_var.set(str(chat.get("title") or ""))
        provider = str(chat.get("provider") or "")
        model = str(chat.get("model") or "")
        for label, entry in self._model_by_label.items():
            if entry.get("provider") == provider and entry.get("id") == model:
                self.model_var.set(label)
                break
        else:
            if self._models:
                self.model_var.set(next(iter(self._model_by_label), ""))
        self._model_changed(persist=False)
        active = {str(key) for key in (chat.get("skills") or [])}
        for key, var in self._skill_vars.items():
            var.set(key in active)
        context_ids = chat.get("context_session_ids") or []
        self.context_label.configure(
            text=(f"{len(context_ids)} Aufnahme(n)" if context_ids else "kein Kontext")
        )
        if keep_selection:
            self._ok("Aktualisiert.")

    def _choose_context(self) -> None:
        if self._current is None:
            return

        def work() -> dict[str, Any]:
            api = self._api()
            try:
                return api.rag_sources()
            finally:
                api.close()

        self._run(work, self._context_done, busy="Lade Aufnahmen …")

    def _context_done(self, data: dict[str, Any]) -> None:
        sources = data.get("sources", [])
        current = set(self._current.get("context_session_ids") or []) if self._current else set()
        dialog = tk.Toplevel(self._dialog)
        dialog.title("Kontext wählen")
        dialog.geometry("480x440")
        dialog.transient(self._dialog)
        body = ttk.Frame(dialog, padding=10)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text="Aufnahmen als Kontext (Volltext/RAG):").pack(anchor="w")
        list_frame = ttk.Frame(body)
        list_frame.pack(fill="both", expand=True, pady=(6, 0))
        canvas = tk.Canvas(list_frame, highlightthickness=0)
        scroll = ttk.Scrollbar(list_frame, orient="vertical", command=canvas.yview)
        inner = ttk.Frame(canvas)
        canvas.create_window((0, 0), window=inner, anchor="nw")
        canvas.configure(yscrollcommand=scroll.set)
        canvas.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        vars_map: dict[str, tk.BooleanVar] = {}
        for source in sources:
            var = tk.BooleanVar(value=str(source["id"]) in current)
            vars_map[str(source["id"])] = var
            label = str(source.get("title") or source["id"]) + (
                "" if source.get("indexed") else " (nicht indexiert)"
            )
            ttk.Checkbutton(inner, text=label, variable=var).pack(anchor="w")
        inner.update_idletasks()
        canvas.configure(scrollregion=canvas.bbox("all"))

        def apply() -> None:
            ids = [sid for sid, var in vars_map.items() if var.get()]
            dialog.destroy()
            self._set_context(ids)

        footer = ttk.Frame(body)
        footer.pack(fill="x", pady=(8, 0))
        ttk.Button(footer, text="Übernehmen", command=apply).pack(side="right")
        ttk.Button(footer, text="Abbrechen", command=dialog.destroy).pack(side="right", padx=(0, 6))

    def _set_context(self, ids: list[str]) -> None:
        if self._current is None:
            return
        chat_id = str(self._current["id"])

        def work() -> dict[str, Any]:
            api = self._api()
            try:
                return api.update_chat(chat_id, context_session_ids=ids)
            finally:
                api.close()

        self._run(work, lambda chat: self._apply_chat(chat, keep_selection=True), busy="Speichere Kontext …")

    def _clear_context(self) -> None:
        if self._current is None:
            return
        if not (self._current.get("context_session_ids") or []):
            return
        if not messagebox.askyesno(
            "Kontext löschen", "Kontext dieses Chats entfernen? (Nachrichten bleiben erhalten)"
        ):
            return
        self._set_context([])

    def _open_source(self, session_id: Any) -> None:
        if not session_id:
            return
        webbrowser.open(f"{self.config.url}/sessions/{session_id}")

    def _model_changed(self, *, persist: bool = True) -> None:
        entry = self._model_by_label.get(self.model_var.get())
        if entry is None:
            self.caps_label.configure(text="")
            return
        labels = entry.get("capabilities") or []
        readable = ", ".join(CAPABILITY_LABELS.get(str(item), str(item)) for item in labels)
        self.caps_label.configure(text=f"Fähigkeiten: {readable}")
        if not persist or self._current is None:
            return
        chat_id = str(self._current["id"])
        provider = str(entry.get("provider") or "")
        model = str(entry.get("id") or "")

        def work() -> dict[str, Any]:
            api = self._api()
            try:
                return api.update_chat(chat_id, provider=provider, model=model)
            finally:
                api.close()

        self._run(work, lambda chat: self._apply_chat(chat, keep_selection=True), busy="Wechsle Modell …")

    def _render_transcript(self) -> None:
        self.messages.configure(state="normal")
        self.messages.delete("1.0", tk.END)
        for message in self._messages:
            is_user = str(message.get("role") or "user") == "user"
            name = "Du" if is_user else "Modell"
            tag = "user" if is_user else ("error" if message.get("status") == "failed" else "assistant")
            content = str(message.get("content") or "")
            if not is_user and message.get("status") == "streaming" and not content:
                content = "denkt nach …"
            if message.get("status") == "failed":
                content = content or ("⚠️ " + str(message.get("error") or "Antwort fehlgeschlagen."))
            self.messages.insert(tk.END, f"{name}:\n", tag)
            self.messages.insert(tk.END, f"{content}\n\n")
            for attachment in message.get("attachments") or []:
                self.messages.insert(tk.END, f"  📎 {attachment.get('filename')}\n", "meta")
            for source in message.get("sources") or []:
                sid = str(source.get("session_id") or "")
                tag_name = f"src_{sid}_{source.get('start_ms')}"
                text = (
                    f"  ↳ {source.get('title') or 'Aufnahme'} – "
                    f"{_fmt_ms(source.get('start_ms'))}\n"
                )
                self.messages.insert(tk.END, text, ("source", tag_name))
                self.messages.tag_bind(
                    tag_name, "<Button-1>", lambda _event, s=sid: self._open_source(s)
                )
        self.messages.configure(state="disabled")
        self.messages.see(tk.END)

    # -- Anhänge -------------------------------------------------------------
    def _attach(self) -> None:
        if self._current is None:
            return
        path = filedialog.askopenfilename(title="Anhang wählen")
        if not path:
            return
        chat_id = str(self._current["id"])

        def work() -> dict[str, Any]:
            api = self._api()
            try:
                return api.upload_chat_attachment(chat_id, Path(path))
            finally:
                api.close()

        def done(attachment: dict[str, Any]) -> None:
            self._pending.append(attachment)
            self._render_pending()
            self._ok("Anhang hinzugefügt.")

        self._run(work, done, busy="Lade Anhang hoch …")

    def _render_pending(self) -> None:
        if not self._pending:
            self.pending_label.configure(text="")
            return
        names = ", ".join(str(item.get("filename") or "Anhang") for item in self._pending)
        self.pending_label.configure(text=f"Anhänge: {names}")

    # -- Senden (optimistisch + Streaming) -----------------------------------
    def _send(self) -> None:
        if self._current is None or self._busy:
            return
        content = self.input.get("1.0", tk.END).strip()
        if not content and not self._pending:
            return
        chat_id = str(self._current["id"])
        entry = self._model_by_label.get(self.model_var.get()) or {}
        provider = str(entry.get("provider") or "")
        model = str(entry.get("id") or "")
        attachments = [str(item.get("id")) for item in self._pending]

        # Optimistisch: eigene Nachricht sofort, Antwort als „denkt nach …“.
        optimistic: dict[str, Any] = {
            "id": "pending-user", "role": "user", "content": content, "reasoning": "",
            "status": "complete", "error": "", "created_at": "",
            "attachments": list(self._pending),
        }
        placeholder: dict[str, Any] = {
            "id": "pending-assistant", "role": "assistant", "content": "", "reasoning": "",
            "status": "streaming", "error": "", "model": model, "created_at": "",
            "attachments": [],
        }
        self._messages.append(optimistic)
        self._messages.append(placeholder)
        self._user_msg = optimistic
        self._stream = placeholder
        self.input.delete("1.0", tk.END)
        self._pending = []
        self._render_pending()
        self._render_transcript()

        self._busy = True
        self.send_button.configure(state="disabled")
        self.status.configure(text="Modell antwortet …", foreground="#334155")
        self._dialog.after(60, self._poll)

        def runner() -> None:
            api = self._api()
            try:
                for event in api.stream_chat_message(
                    chat_id,
                    content=content,
                    provider=provider,
                    model=model,
                    attachments=attachments,
                ):
                    self._post(self._apply_stream_event, event)
            except Exception as exc:  # noqa: BLE001 - Meldung statt Absturz
                self._post(None, exc)
            finally:
                api.close()
                self._post(self._finish_stream, None)

        threading.Thread(target=runner, daemon=True).start()

    def _apply_stream_event(self, event: dict[str, Any]) -> None:
        kind = str(event.get("type") or "")
        if kind == "user":
            msg = event.get("message") or {}
            if self._user_msg is not None:
                self._user_msg["id"] = str(msg.get("id") or self._user_msg.get("id"))
                if msg.get("attachments"):
                    self._user_msg["attachments"] = msg["attachments"]
        elif kind == "content" and self._stream is not None:
            self._stream["content"] = str(self._stream.get("content") or "") + str(event.get("delta") or "")
        elif kind == "done":
            message = event.get("message")
            if isinstance(message, dict) and event.get("sources"):
                message = {**message, "sources": event["sources"]}
            self._replace_stream(message)
            chat = event.get("chat") or {}
            if chat:
                self._current = chat
        elif kind == "error":
            if self._stream is not None:
                self._stream["status"] = "failed"
                self._stream["error"] = str(event.get("error") or "")
            self._replace_stream(event.get("message"))
            self._show_error(event.get("error") or "Antwort fehlgeschlagen.")
        self._dirty = True

    def _replace_stream(self, message: Any) -> None:
        if self._stream is None or not isinstance(message, dict) or not message:
            return
        try:
            index = self._messages.index(self._stream)
        except ValueError:
            return
        self._messages[index] = message
        self._stream = None

    def _finish_stream(self, _payload: object) -> None:
        self._busy = False
        self.send_button.configure(state="normal")
        self._stream = None
        self._user_msg = None
        self._dirty = True
        self._ok("Fertig.")
        self._load_chats()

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


__all__ = ["ChatDialog"]
