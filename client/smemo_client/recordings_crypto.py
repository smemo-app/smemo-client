"""Optionale Verschlüsselung der lokalen Aufnahmen (WAV/PCM).

Ist die Verschlüsselung im Installer/Einrichtungsdialog aktiviert, versiegelt der
Client seine lokalen Mitschnitte nach dem Beenden der Aufnahme (AES-256-GCM,
Chunks zu 1 MiB). Der Schlüssel liegt in der geschützten Ablage
(:mod:`smemo_client.secretstore`) – nicht im Klartext neben den Dateien.

Format (Dateiname bleibt gleich, Header verrät den Zustand)::

    b"SMEMOC1\\x00" | 4 Byte Headerlänge | Header (JSON)
    | wiederholt: 4 Byte Länge | 12 Byte Nonce | Ciphertext

Die AAD bindet jeden Chunk an Dateinamen und Index; ein Vertauschen von Chunks
oder eine Umbenennung der Datei wird beim Entschlüsseln erkannt.

Aufnahmen werden nur auf **Wunsch** verschlüsselt (Frage im Installer bzw.
Häkchen im Einrichtungsdialog). ``smemo-client recordings open <datei>``
entschlüsselt eine Kopie wieder zu einer normalen WAV/PCM-Datei.
"""

from __future__ import annotations

import base64
import json
import secrets
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from . import secretstore

MAGIC = b"SMEMOC1\x00"
CHUNK_BYTES = 1 << 20
HEADER_VERSION = 1
KEY_SECRET = "recordings_key"


class RecordingCryptoError(RuntimeError):
    """Schlüssel fehlt, Datei ist beschädigt oder nicht verschlüsselt."""


def _b64encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64decode(text: str) -> bytes:
    try:
        return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    except (ValueError, TypeError) as exc:
        raise RecordingCryptoError("Ungültiger Aufnahme-Schlüssel.") from exc


def key(config_file: str | Path | None = None) -> bytes:
    """Aufnahme-Schlüssel laden oder erzeugen (32 Byte, in der Secret-Ablage)."""
    values = secretstore.load(config_file)
    stored = values.get(KEY_SECRET, "")
    if stored:
        raw = _b64decode(stored)
        if len(raw) != 32:
            raise RecordingCryptoError("Aufnahme-Schlüssel hat die falsche Länge.")
        return raw
    raw = secrets.token_bytes(32)
    values[KEY_SECRET] = _b64encode(raw)
    try:
        secretstore.save(values, config_file)
    except OSError as exc:
        raise RecordingCryptoError(
            f"Aufnahme-Schlüssel konnte nicht gespeichert werden: {exc}"
        ) from exc
    return raw


def is_sealed(path: Path | str) -> bool:
    """True, wenn die Datei das Smemo-Verschlüsselungsformat trägt."""
    try:
        with Path(path).open("rb") as handle:
            return handle.read(len(MAGIC)) == MAGIC
    except OSError:
        return False


def _aad(name: str, index: int) -> bytes:
    """Kontextbindung je Chunk (Dateiname + Index)."""
    return f"client:{name}#{index}".encode("utf-8")


def seal_file(path: Path | str, *, config_file: str | Path | None = None) -> bool:
    """Datei an Ort und Stelle verschlüsseln (idempotent; ``False`` = schon dicht)."""
    target = Path(path)
    if not target.is_file() or is_sealed(target):
        return False
    aes = AESGCM(key(config_file))
    header = json.dumps({"v": HEADER_VERSION}, separators=(",", ":")).encode("utf-8")
    tmp = target.with_name(target.name + ".sealed.tmp")
    try:
        with target.open("rb") as source, tmp.open("wb") as out:
            out.write(MAGIC)
            out.write(len(header).to_bytes(4, "big"))
            out.write(header)
            index = 0
            while True:
                chunk = source.read(CHUNK_BYTES)
                if not chunk:
                    break
                nonce = secrets.token_bytes(12)
                sealed = aes.encrypt(nonce, chunk, _aad(target.name, index))
                out.write(len(sealed).to_bytes(4, "big"))
                out.write(nonce)
                out.write(sealed)
                index += 1
        try:
            tmp.chmod(0o600)
        except OSError:
            pass
        tmp.replace(target)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return True


def open_file(
    path: Path | str,
    target: Path | str | None = None,
    *,
    config_file: str | Path | None = None,
) -> Path:
    """Verschlüsselte Aufnahme lesbar machen (Standardziel: ``<name>.plain``)."""
    source = Path(path)
    if not is_sealed(source):
        raise RecordingCryptoError(f"Datei ist nicht verschlüsselt: {source}")
    aes = AESGCM(key(config_file))
    destination = (
        Path(target) if target is not None else source.with_name(source.name + ".plain")
    )
    try:
        with source.open("rb") as handle, destination.open("wb") as out:
            if handle.read(len(MAGIC)) != MAGIC:
                raise RecordingCryptoError("Kopf der Datei ist beschädigt.")
            header_length = int.from_bytes(handle.read(4), "big")
            header = json.loads(handle.read(header_length).decode("utf-8") or "{}")
            if int(header.get("v") or 0) != HEADER_VERSION:
                raise RecordingCryptoError(f"Unbekannte Version: {header.get('v')!r}")
            index = 0
            while True:
                size_bytes = handle.read(4)
                if not size_bytes:
                    break
                if len(size_bytes) != 4:
                    raise RecordingCryptoError("Datei ist unvollständig.")
                size = int.from_bytes(size_bytes, "big")
                nonce = handle.read(12)
                sealed = handle.read(size)
                if len(nonce) != 12 or len(sealed) != size:
                    raise RecordingCryptoError("Datei ist unvollständig.")
                try:
                    out.write(aes.decrypt(nonce, sealed, _aad(source.name, index)))
                except Exception as exc:  # noqa: BLE001 - GCM-Fehler = falscher Schlüssel
                    raise RecordingCryptoError(
                        "Aufnahme kann nicht entschlüsselt werden (falscher Schlüssel, "
                        "beschädigt oder umbenannt)."
                    ) from exc
                index += 1
    except BaseException:
        destination.unlink(missing_ok=True)
        raise
    return destination


def seal_paths(
    paths: list[Path | str], *, config_file: str | Path | None = None
) -> list[Path]:
    """Mehrere Dateien versiegeln; Rückgabe der tatsächlich verschlüsselten."""
    sealed: list[Path] = []
    for item in paths:
        if seal_file(item, config_file=config_file):
            sealed.append(Path(item))
    return sealed


def unseal_file(path: Path | str, *, config_file: str | Path | None = None) -> bool:
    """Verschlüsselte Datei an Ort und Stelle wieder entschlüsseln.

    ``False`` = Datei war bereits Klartext (nichts zu tun). Der Klartext
    entsteht zuerst in einer temporären Datei und ersetzt erst nach Erfolg das
    Original – ein Abbruch lässt die verschlüsselte Fassung unangetastet.
    """
    target = Path(path)
    if not target.is_file() or not is_sealed(target):
        return False
    aes = AESGCM(key(config_file))
    tmp = target.with_name(target.name + ".plain.tmp")
    try:
        with target.open("rb") as handle, tmp.open("wb") as out:
            if handle.read(len(MAGIC)) != MAGIC:
                raise RecordingCryptoError("Kopf der Datei ist beschädigt.")
            header_length = int.from_bytes(handle.read(4), "big")
            header = json.loads(handle.read(header_length).decode("utf-8") or "{}")
            if int(header.get("v") or 0) != HEADER_VERSION:
                raise RecordingCryptoError(f"Unbekannte Version: {header.get('v')!r}")
            index = 0
            while True:
                size_bytes = handle.read(4)
                if not size_bytes:
                    break
                if len(size_bytes) != 4:
                    raise RecordingCryptoError("Datei ist unvollständig.")
                size = int.from_bytes(size_bytes, "big")
                nonce = handle.read(12)
                sealed = handle.read(size)
                if len(nonce) != 12 or len(sealed) != size:
                    raise RecordingCryptoError("Datei ist unvollständig.")
                try:
                    out.write(aes.decrypt(nonce, sealed, _aad(target.name, index)))
                except Exception as exc:  # noqa: BLE001 - GCM-Fehler = falscher Schlüssel
                    raise RecordingCryptoError(
                        "Aufnahme kann nicht entschlüsselt werden (falscher Schlüssel, "
                        "beschädigt oder umbenannt)."
                    ) from exc
                index += 1
        tmp.replace(target)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return True


def unseal_paths(
    paths: list[Path | str], *, config_file: str | Path | None = None
) -> list[Path]:
    """Mehrere Dateien entschlüsseln; Rückgabe der tatsächlich geöffneten."""
    opened: list[Path] = []
    for item in paths:
        if unseal_file(item, config_file=config_file):
            opened.append(Path(item))
    return opened


def recording_files(directory: Path | str) -> list[Path]:
    """Lokale Aufnahme-Dateien eines Ordners (rekursiv, .wav/.pcm)."""
    root = Path(directory)
    if not root.is_dir():
        return []
    suffixes = {".wav", ".pcm"}
    return [
        item
        for item in sorted(root.rglob("*"))
        if item.is_file() and item.suffix.lower() in suffixes
    ]


__all__ = [
    "KEY_SECRET",
    "MAGIC",
    "RecordingCryptoError",
    "is_sealed",
    "key",
    "open_file",
    "recording_files",
    "seal_file",
    "seal_paths",
    "unseal_file",
    "unseal_paths",
]
