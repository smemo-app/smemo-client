"""Einstiegspunkt für das gebündelte Programm (PyInstaller).

Ein ``gui-script`` aus ``pyproject.toml`` existiert in einer EXE nicht – die
gebündelte Anwendung startet deshalb über diese Datei. Sie entspricht
``smemo-recorder`` (``smemo_client.gui:main``).
"""

from __future__ import annotations

import sys

from smemo_client.gui import main

if __name__ == "__main__":
    sys.exit(main())
