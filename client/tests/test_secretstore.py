"""Tests für die geschützte Ablage der Zugangsdaten."""

from __future__ import annotations

import os
import sys
from pathlib import Path

CLIENT_ROOT = Path(__file__).resolve().parents[1]
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

from smemo_client import secretstore  # noqa: E402


def test_roundtrip_uses_separate_file(tmp_path: Path) -> None:
    config = tmp_path / "recorder.json"
    secretstore.save({"token": "abc", "session_token": "sitzung"}, config)
    path = secretstore.secrets_path(config)
    assert path.is_file()
    assert path.name == "recorder.secrets"
    assert secretstore.load(config) == {"token": "abc", "session_token": "sitzung"}
    if os.name != "nt":
        assert path.stat().st_mode & 0o777 == 0o600


def test_empty_values_remove_the_file(tmp_path: Path) -> None:
    config = tmp_path / "recorder.json"
    secretstore.save({"token": "x"}, config)
    assert secretstore.save({}, config) is None
    assert not secretstore.secrets_path(config).exists()
    secretstore.delete(config)  # idempotent
    assert secretstore.load(config) == {}


def test_corrupt_file_is_ignored(tmp_path: Path) -> None:
    config = tmp_path / "recorder.json"
    secretstore.secrets_path(config).write_bytes(b"{kaputt")
    assert secretstore.load(config) == {}
