"""Unscharfer Sperr-Hintergrund für das Aufnahme-Fenster.

Beim Sperren soll der Fensterinhalt nicht mehr lesbar sein. Tkinter kann Fenster
nicht selbst weichzeichnen, deshalb wird ein **Bildschirmausschnitt** des Fensters
(mit Pillow) aufgenommen, weichgezeichnet, leicht abgedunkelt und als randloses,
deckungsgleiches Fenster über das Hauptfenster gelegt. Der Sperr-Dialog erscheint
darüber.

Ist das Fenster beim Sperren gerade **minimiert**, wird die Abdeckung angelegt,
sobald es wieder sichtbar wird – so erscheint der Inhalt nie unbedeckt.

Ohne Pillow bzw. wenn die Aufnahme scheitert, wird das Fenster stattdessen mit
einer dunklen, halbtransparenten Fläche verdeckt – der Inhalt bleibt so oder so
verborgen. Ein Fehler in der Aufnahme darf das Sperren nie verhindern.
"""

from __future__ import annotations

import tkinter as tk
from typing import Any

try:  # Pillow ist optional: fehlt es, greift die dunkle Abdeckung.
    from PIL import Image, ImageFilter, ImageGrab, ImageTk

    _PIL_AVAILABLE = True
except Exception:  # noqa: BLE001 - unvollständige Installation tolerieren
    _PIL_AVAILABLE = False

#: Weichzeichnen-Stärke (in Bildpunkten).
BLUR_RADIUS = 12
#: Zusätzliche Abdunklung des Bildes (0 = keine, 1 = schwarz).
DIM = 0.28
#: Farbe der dunklen Abdeckung bzw. des Sperrfensters.
COVER_BG = "#0b1220"
#: Deckkraft der Abdeckung, wenn nicht weichgezeichnet werden kann.
COVER_ALPHA = 0.95


def pillow_available() -> bool:
    """Ob weichgezeichnet werden kann (Pillow vorhanden und importierbar)."""
    return _PIL_AVAILABLE


class BlurOverlay:
    """Randlose Abdeckung über einem Fenster – unscharf oder dunkel.

    Die Abdeckung folgt Größe und Position des Fensters (über ``<Configure>``).
    Beim Vergrößern wird das bereits aufgenommene Bild nur skaliert – es wird
    **nicht** erneut der Bildschirm abgegriffen, damit die Abdeckung sich nicht
    selbst fotografiert.

    ``keep_above`` (z. B. der Sperr-Dialog) wird nach dem Anlegen angehoben,
    damit er über der Abdeckung liegt.
    """

    def __init__(self, window: tk.Misc, *, keep_above: tk.Misc | None = None) -> None:
        self._window = window
        self._keep_above = keep_above
        self._overlay: tk.Toplevel | None = None
        self._label: tk.Label | None = None
        self._source: Any = None
        self._photo: Any = None
        self._map_bind_id: str | None = None
        self._configure_bind_id: str | None = None
        self._job: str | None = None
        self._pending = False
        self._closed = False

    @property
    def active(self) -> bool:
        """Ob die Abdeckung angelegt ist oder auf das Sichtbarwerden wartet."""
        return not self._closed and (self._overlay is not None or self._pending)

    # -- Aufbau --------------------------------------------------------------
    def show(self) -> None:
        """Abdeckung anlegen – oder warten, bis das Fenster sichtbar wird."""
        if self._window_viewable():
            self._create()
            return
        # Minimiert: erst abdecken, wenn das Fenster wieder erscheint, damit der
        # Inhalt beim Wiederherstellen nie unbedeckt sichtbar wird.
        self._pending = True
        try:
            self._map_bind_id = self._window.bind("<Map>", self._on_map, add="+")
        except tk.TclError:
            self._map_bind_id = None

    def _window_viewable(self) -> bool:
        try:
            return bool(self._window.winfo_viewable())
        except tk.TclError:
            return False

    def _on_map(self, _event: object = None) -> None:
        self._pending = False
        self._unbind_map()
        if not self._closed:
            self._create()

    def _create(self) -> None:
        """Abdeckung jetzt aufbauen (Fenster ist sichtbar)."""
        if self._closed or self._overlay is not None:
            return
        try:
            width = int(self._window.winfo_width())
            height = int(self._window.winfo_height())
            x = int(self._window.winfo_rootx())
            y = int(self._window.winfo_rooty())
        except tk.TclError:
            return
        if width <= 1 or height <= 1:
            return
        # Bild aufnehmen, BEVOR die Abdeckung das Fenster verdeckt.
        self._source = self._snapshot(width, height)
        try:
            overlay = tk.Toplevel(self._window)
        except tk.TclError:
            return
        self._overlay = overlay
        overlay.overrideredirect(True)
        overlay.geometry(f"{width}x{height}+{x}+{y}")
        overlay.configure(background=COVER_BG)
        label = tk.Label(
            overlay, borderwidth=0, highlightthickness=0, background=COVER_BG
        )
        label.pack(fill="both", expand=True)
        self._label = label
        self._paint(width, height)
        try:
            self._configure_bind_id = self._window.bind(
                "<Configure>", self._on_configure, add="+"
            )
        except tk.TclError:
            self._configure_bind_id = None
        if self._keep_above is not None:
            try:
                self._keep_above.lift()
            except tk.TclError:
                pass

    def _paint(self, width: int, height: int) -> None:
        """Abdeckung zeichnen: unscharfes Bild oder dunkle Fläche."""
        label = self._label
        if label is None or self._source is None:
            self._paint_cover()
            return
        try:
            image = self._source
            if image.size != (width, height):
                image = image.resize((width, height))
            self._photo = ImageTk.PhotoImage(image)
            label.configure(image=self._photo, text="")
        except Exception:  # noqa: BLE001 - dann eben dunkel verdecken
            self._paint_cover()

    def _paint_cover(self) -> None:
        """Ohne Pillow/Bild: dunkle, halbtransparente Fläche mit Schloss."""
        label = self._label
        overlay = self._overlay
        if label is None or overlay is None:
            return
        try:
            overlay.attributes("-alpha", COVER_ALPHA)
        except tk.TclError:
            pass
        label.configure(
            text="🔒",
            font=("Segoe UI", 44),
            foreground="#94a3b8",
            background=COVER_BG,
        )

    # -- Aufnahme ------------------------------------------------------------
    def _snapshot(self, width: int, height: int) -> Any:
        """Unscharfen, abgedunkelten Ausschnitt des Fensters liefern (oder None)."""
        if not _PIL_AVAILABLE:
            return None
        try:
            x = int(self._window.winfo_rootx())
            y = int(self._window.winfo_rooty())
        except tk.TclError:
            return None
        image = self._grab((x, y, x + width, y + height))
        if image is None:
            return None
        try:
            if image.mode != "RGB":
                image = image.convert("RGB")
            if image.size != (width, height):
                image = image.resize((width, height))
            image = image.filter(ImageFilter.GaussianBlur(BLUR_RADIUS))
            if DIM > 0:
                dark = Image.new("RGB", image.size, (8, 15, 26))
                image = Image.blend(image, dark, DIM)
        except Exception:  # noqa: BLE001 - lieber dunkel als gar nicht sperren
            return None
        return image

    @staticmethod
    def _grab(bbox: tuple[int, int, int, int]) -> Any:
        """Bildschirmausschnitt aufnehmen – plattformabhängig robust."""
        try:
            return ImageGrab.grab(bbox=bbox, all_screens=True)
        except Exception:  # noqa: BLE001 - nächsten Versuch probieren
            pass
        try:
            return ImageGrab.grab(bbox=bbox)
        except Exception:  # noqa: BLE001
            return None

    # -- Folgeverhalten ------------------------------------------------------
    def _on_configure(self, _event: object = None) -> None:
        """Fenster verschoben/vergrößert: Abdeckung nachziehen (leicht entprellt)."""
        if self._closed or self._overlay is None:
            return
        if self._job is not None:
            try:
                self._overlay.after_cancel(self._job)
            except tk.TclError:
                pass
        self._job = None
        try:
            self._job = self._overlay.after(120, self._refresh)
        except tk.TclError:
            self._job = None

    def _refresh(self) -> None:
        self._job = None
        overlay = self._overlay
        if self._closed or overlay is None:
            return
        try:
            width = int(self._window.winfo_width())
            height = int(self._window.winfo_height())
            x = int(self._window.winfo_rootx())
            y = int(self._window.winfo_rooty())
        except tk.TclError:
            return
        if width <= 1 or height <= 1:
            return
        try:
            overlay.geometry(f"{width}x{height}+{x}+{y}")
        except tk.TclError:
            return
        self._paint(width, height)

    # -- Abbau ---------------------------------------------------------------
    def _unbind_map(self) -> None:
        if self._map_bind_id is None:
            return
        try:
            self._window.unbind("<Map>", self._map_bind_id)
        except tk.TclError:
            pass
        self._map_bind_id = None

    def close(self) -> None:
        """Abdeckung entfernen und Bindungen lösen (mehrfach aufrufbar)."""
        if self._closed:
            return
        self._closed = True
        self._pending = False
        self._unbind_map()
        if self._configure_bind_id is not None:
            try:
                self._window.unbind("<Configure>", self._configure_bind_id)
            except tk.TclError:
                pass
            self._configure_bind_id = None
        overlay = self._overlay
        if overlay is not None and self._job is not None:
            try:
                overlay.after_cancel(self._job)
            except tk.TclError:
                pass
        self._job = None
        if overlay is not None:
            try:
                overlay.destroy()
            except tk.TclError:
                pass
        self._overlay = None
        self._label = None
        self._photo = None


def blur_window(
    window: tk.Misc, *, keep_above: tk.Misc | None = None
) -> BlurOverlay | None:
    """Fenster unscharf abdecken; Rückgabe der Abdeckung (oder ``None``).

    Scheitert der Aufbau, wird nichts verändert und ``None`` geliefert – das
    Sperren läuft dann ohne Abdeckung weiter.
    """
    overlay = BlurOverlay(window, keep_above=keep_above)
    try:
        overlay.show()
    except Exception:  # noqa: BLE001 - Sperren darf nie daran scheitern
        overlay.close()
        return None
    if overlay.active:
        return overlay
    overlay.close()
    return None


__all__ = [
    "BLUR_RADIUS",
    "BlurOverlay",
    "blur_window",
    "pillow_available",
]
