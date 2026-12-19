"""Guards für den unscharfen Sperr-Hintergrund (ohne echtes Fenster).

Geprüft wird, dass Pillow optional bleibt (sonst dunkle Abdeckung) und dass der
Bildschirmausschnitt aufgenommen wird, **bevor** die Abdeckung das Fenster
verdeckt – sonst würde sie sich selbst fotografieren und nichts mehr zeigen.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

CLIENT_ROOT = Path(__file__).resolve().parents[1]
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

SOURCE = (CLIENT_ROOT / "smemo_client" / "lockview.py").read_text(encoding="utf-8")


def test_pillow_import_is_optional() -> None:
    """Ohne Pillow muss das Modul importierbar bleiben (dunkle Abdeckung)."""
    assert "try:" in SOURCE and "_PIL_AVAILABLE" in SOURCE
    assert "def _paint_cover" in SOURCE


def test_snapshot_happens_before_cover_is_shown() -> None:
    """Aufnahme vor dem Anlegen der Abdeckung – die Abdeckung deckt nichts zu früh."""
    block = SOURCE[SOURCE.index("def _create(self)") : SOURCE.index("def _paint(self")]
    assert block.index("self._source = self._snapshot") < block.index("tk.Toplevel")


def test_minimized_window_is_covered_on_restore() -> None:
    """Minimiert: Abdeckung erst beim Wiederherstellen – nie unbedeckt sichtbar."""
    assert "def _on_map" in SOURCE
    assert 'self._window.bind("<Map>"' in SOURCE
    assert "_pending = True" in SOURCE


def test_resize_scales_but_does_not_regrab() -> None:
    """Beim Vergrößern wird nur skaliert – kein erneuter Bildschirmabgriff."""
    refresh_block = SOURCE[
        SOURCE.index("def _refresh(self)") : SOURCE.index("def _unbind_map")
    ]
    assert "_snapshot" not in refresh_block
    assert "_paint(" in refresh_block


def test_module_has_public_api() -> None:
    pytest.importorskip("tkinter")
    from smemo_client import lockview

    assert isinstance(lockview.pillow_available(), bool)
    assert callable(lockview.blur_window)
    assert hasattr(lockview, "BlurOverlay")
