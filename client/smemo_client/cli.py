"""Kommandozeile: ``python -m smemo_client <devices|health|record|upload|trust>``."""

from __future__ import annotations

import argparse
import json
import signal
import sys
from pathlib import Path

from .api import SmemoApiClient, SmemoApiError
from .capture import describe_backends
from .recorder import Recorder, RecordOptions
from .settings import resolve_config

CA_HELP = (
    "CA-Bundle (PEM) für Server mit eigenem Zertifikat – ohne Angabe gilt der "
    "System-Speicher (öffentliche Zertifikate)"
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="smemo_client",
        description="Nativer Aufnahme-Client für Smemo (Mikrofon + Systemaudio).",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    devices = subparsers.add_parser("devices", help="Audio-Geräte und Backends anzeigen")
    devices.add_argument("--json", action="store_true", help="Maschinenlesbare Ausgabe")

    health = subparsers.add_parser("health", help="Backend-Erreichbarkeit prüfen")
    health.add_argument("--api", default="http://127.0.0.1:8080")
    health.add_argument("--token", default=None)
    health.add_argument("--ca-bundle", default=None, help=CA_HELP)

    record = subparsers.add_parser("record", help="Aufnahme starten (Ende mit Strg+C)")
    record.add_argument("--source", choices=["mic", "system", "mixed", "split"], default="split")
    record.add_argument("--title", default="", help="Titel der Session")
    record.add_argument("--language", default="", help="Sprachcode (z. B. de) oder leer = auto")
    record.add_argument("--live", action="store_true", help="Live-Vorschau im Backend aktivieren")
    record.add_argument("--duration", type=float, default=None, help="Aufnahmedauer in Sekunden")
    record.add_argument("--chunk-seconds", type=float, default=5.0, help="Chunk-Größe in Sekunden")
    record.add_argument("--block-seconds", type=float, default=0.25)
    record.add_argument("--out-dir", default=None, help="Ordner für lokale Sicherungskopien")
    record.add_argument("--mic-device", default=None, help="Geräte-ID/Name des Mikrofons")
    record.add_argument("--system-device", default=None, help="Geräte-ID/Name des Loopbacks")
    record.add_argument("--backend", default="soundcard", choices=["soundcard", "sounddevice"])
    record.add_argument("--simulate", default=None, help="WAV-Datei als Live-Quelle einspielen")
    record.add_argument(
        "--speakers",
        type=int,
        default=0,
        help="Erwartete Sprecherzahl inkl. dir (0 = automatisch)",
    )
    record.add_argument("--no-upload", action="store_true", help="Nur lokal aufnehmen, kein Upload")
    record.add_argument(
        "--encrypt-recordings",
        dest="encrypt_recordings",
        action="store_true",
        default=None,
        help="Lokale Aufnahmen verschlüsseln (überschreibt die Einstellung)",
    )
    record.add_argument(
        "--no-encrypt-recordings",
        dest="encrypt_recordings",
        action="store_false",
        help="Lokale Aufnahmen im Klartext behalten (überschreibt die Einstellung)",
    )
    record.add_argument("--api", default="http://127.0.0.1:8080")
    record.add_argument("--token", default=None)
    record.add_argument("--ca-bundle", default=None, help=CA_HELP)

    upload = subparsers.add_parser("upload", help="Audiodatei hochladen und verarbeiten lassen")
    upload.add_argument("path", help="Pfad zur Audiodatei")
    upload.add_argument("--title", default="")
    upload.add_argument("--language", default="")
    upload.add_argument("--auto-analyze", action="store_true")
    upload.add_argument(
        "--speakers", type=int, default=0, help="Erwartete Sprecherzahl (0 = automatisch)"
    )
    upload.add_argument("--api", default="http://127.0.0.1:8080")
    upload.add_argument("--token", default=None)
    upload.add_argument("--ca-bundle", default=None, help=CA_HELP)

    trust = subparsers.add_parser(
        "trust",
        help="CA-Datei für eigene Zertifikate hinterlegen (Kombi-Bundle)",
    )
    trust.add_argument(
        "--ca",
        default=None,
        help="Pfad zur CA-Datei (PEM), z. B. certs/smemo-ca.crt",
    )
    trust.add_argument(
        "--clear", action="store_true", help="Eintrag entfernen (zurück zu System-/Standardzertifikaten)"
    )
    trust.add_argument(
        "--config",
        default=None,
        help="Andere Konfigurationsdatei (Standard: recorder.json im Benutzerprofil)",
    )

    recordings = subparsers.add_parser(
        "recordings",
        help="Lokale Aufnahmen verschlüsseln/entsperren (Einstellung oder einzelne Datei)",
    )
    rec_sub = recordings.add_subparsers(dest="recordings_command", required=True)
    encryption = rec_sub.add_parser(
        "encryption", help="Verschlüsselung der Aufnahmen ein-/ausschalten oder anzeigen"
    )
    encryption.add_argument("state", choices=["on", "off", "status"])
    encryption.add_argument("--config", default=None, help="Andere recorder.json")
    seal = rec_sub.add_parser("seal", help="Datei/Ordner jetzt verschlüsseln")
    seal.add_argument("path")
    seal.add_argument("--config", default=None, help="Andere recorder.json")
    open_file_cmd = rec_sub.add_parser(
        "open", help="Verschlüsselte Aufnahme lesbar machen (Kopie)"
    )
    open_file_cmd.add_argument("path")
    open_file_cmd.add_argument("--out", default=None, help="Zieldatei der Klartext-Kopie")
    open_file_cmd.add_argument("--config", default=None, help="Andere recorder.json")

    gui = subparsers.add_parser(
        "gui",
        help="Grafisches Fenster (Mikrofon/Ausgang/Programm, Pegel, Start/Pause/Stopp)",
    )
    gui.add_argument(
        "--no-preview",
        action="store_true",
        help="Pegel-Vorschau im Leerlauf nicht automatisch starten",
    )
    gui.add_argument(
        "--settings",
        action="store_true",
        help="Einrichtung öffnen (Server-Adresse, Zugangs-Token, Benutzerkonto)",
    )
    gui.add_argument(
        "--config",
        default=None,
        help="Andere Konfigurationsdatei (Standard: recorder.json im Benutzerprofil)",
    )

    return parser


def _print_devices(as_json: bool) -> int:
    data = describe_backends()
    if as_json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return 0
    for backend, info in data.items():
        state = "verfügbar" if info["available"] else "nicht verfügbar"
        print(f"[{backend}] {state} – {info['detail']}")
        for device in info["devices"]:
            marker = "LOOPBACK" if device["loopback"] else "INPUT"
            print(f"    {marker:<8} {device['name']}  ({device['id']})")
    return 0


def _handle_record(args: argparse.Namespace) -> int:
    config = resolve_config()
    encrypt = (
        config.encrypt_recordings
        if getattr(args, "encrypt_recordings", None) is None
        else bool(args.encrypt_recordings)
    )
    options = RecordOptions(
        source=args.source,
        title=args.title,
        language=args.language,
        live=args.live,
        chunk_seconds=args.chunk_seconds,
        block_seconds=args.block_seconds,
        duration=args.duration,
        out_dir=Path(args.out_dir) if args.out_dir else None,
        mic_device=args.mic_device,
        system_device=args.system_device,
        simulate=Path(args.simulate) if args.simulate else None,
        upload=not args.no_upload,
        backend=args.backend,
        speakers=max(0, int(args.speakers or 0)),
        encrypt_recordings=encrypt,
    )
    api = None
    if options.upload:
        api = SmemoApiClient(args.api, args.token, ca_bundle=getattr(args, "ca_bundle", None))
        try:
            health = api.health()
        except SmemoApiError as exc:
            print(f"FEHLER: {exc}", file=sys.stderr)
            print("Tipp: Backend starten (docker compose up -d) oder --no-upload nutzen.", file=sys.stderr)
            api.close()
            return 2
        print(f"Backend ok: {health.get('status')} ({args.api})", flush=True)

    recorder = Recorder(options, api, on_status=lambda message: print(message, flush=True))

    def _stop(_signum, _frame):
        print("\nBeende Aufnahme …", flush=True)
        recorder.request_stop()

    previous = signal.signal(signal.SIGINT, _stop)
    try:
        summary = recorder.run()
    except Exception as exc:  # noqa: BLE001 - CLI soll verständlich scheitern
        print(f"FEHLER: {exc}", file=sys.stderr)
        return 1
    finally:
        signal.signal(signal.SIGINT, previous)
        if api is not None:
            api.close()

    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if summary.get("errors"):
        return 1
    if options.upload and summary.get("pipeline_started"):
        print(f"Verarbeitung gestartet – UI: {args.api.rstrip('/')}/sessions/{summary['session_id']}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "devices":
        return _print_devices(args.json)
    if args.command == "health":
        return _handle_health(args)
    if args.command == "record":
        return _handle_record(args)
    if args.command == "upload":
        return _handle_upload(args)
    if args.command == "trust":
        return _handle_trust(args)
    if args.command == "recordings":
        return _handle_recordings(args)
    if args.command == "gui":
        return _handle_gui(args)
    parser.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())


def _handle_health(args: argparse.Namespace) -> int:
    api = SmemoApiClient(args.api, args.token, ca_bundle=getattr(args, "ca_bundle", None))
    try:
        print(json.dumps(api.health(), ensure_ascii=False, indent=2))
    except SmemoApiError as exc:
        print(f"FEHLER: {exc}", file=sys.stderr)
        return 1
    finally:
        api.close()
    return 0


def _handle_gui(args: argparse.Namespace) -> int:
    try:
        from .gui import main as gui_main
    except Exception as exc:  # noqa: BLE001 - Tkinter kann fehlen (Server/CI)
        print(f"FEHLER: GUI nicht verfügbar ({exc}).", file=sys.stderr)
        return 1
    argv: list[str] = []
    if getattr(args, "no_preview", False):
        argv.append("--no-preview")
    if getattr(args, "settings", False):
        argv.append("--settings")
    config = getattr(args, "config", None)
    if config:
        argv.extend(["--config", str(config)])
    return gui_main(argv)


def _handle_upload(args: argparse.Namespace) -> int:
    api = SmemoApiClient(args.api, args.token, ca_bundle=getattr(args, "ca_bundle", None))
    try:
        detail = api.upload_file(
            Path(args.path),
            title=args.title,
            language=args.language,
            auto_analyze=args.auto_analyze,
            speakers=max(0, int(args.speakers or 0)),
        )
    except SmemoApiError as exc:
        print(f"FEHLER: {exc}", file=sys.stderr)
        return 1
    finally:
        api.close()
    session_id = detail["session"]["id"]
    print(f"Upload ok – Session {session_id}")
    print(f"UI: {args.api.rstrip('/')}/sessions/{session_id}")
    return 0


def _handle_trust(args: argparse.Namespace) -> int:
    """CA-Datei hinterlegen bzw. Eintrag entfernen (``trust``)."""
    from .trust import TrustError, clear_ca, install_ca

    config_file = Path(args.config).expanduser() if getattr(args, "config", None) else None
    if getattr(args, "clear", False):
        try:
            path = clear_ca(config_file)
        except OSError as exc:
            print(f"FEHLER: Nicht gespeichert: {exc}", file=sys.stderr)
            return 1
        print(f"CA-Eintrag entfernt: {path}")
        print("Der Client nutzt wieder System-Speicher bzw. Standardzertifikate.")
        return 0
    if not getattr(args, "ca", None):
        print("FEHLER: --ca <pfad zur CA-Datei> angeben (oder --clear).", file=sys.stderr)
        return 2
    try:
        bundle, path = install_ca(Path(args.ca).expanduser(), config_file)
    except TrustError as exc:
        print(f"FEHLER: {exc}", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"FEHLER: Nicht gespeichert: {exc}", file=sys.stderr)
        return 1
    print(f"Kombi-Bundle (öffentliche CAs + eigene CA): {bundle}")
    print(f"Eingetragen in: {path}")
    print("Prüfen: smemo-client health --api https://<server>:8443 --token <token>")
    return 0


def _handle_recordings(args: argparse.Namespace) -> int:
    """Verschlüsselung der lokalen Aufnahmen: Einstellung, Versiegeln, Öffnen."""
    from dataclasses import replace

    from .recordings_crypto import RecordingCryptoError, is_sealed, open_file, seal_paths
    from .settings import config_path, load_config, save_config

    config_file = (
        Path(args.config).expanduser() if getattr(args, "config", None) else config_path()
    )
    action = getattr(args, "recordings_command", "")
    try:
        if action == "encryption":
            config = load_config(config_file)
            if args.state == "status":
                state = "an" if config.encrypt_recordings else "aus"
                print(f"Verschlüsselung lokaler Aufnahmen: {state} ({config_file})")
                return 0
            enabled = args.state == "on"
            save_config(replace(config, encrypt_recordings=enabled), config_file)
            print(
                "Verschlüsselung lokaler Aufnahmen "
                + ("eingeschaltet" if enabled else "ausgeschaltet")
                + f": {config_file}"
            )
            if enabled:
                print("Neue Aufnahmen werden nach dem Stoppen als AES-256-GCM versiegelt.")
                print("Lesbar machen: smemo-client recordings open <datei>")
            return 0

        target = Path(args.path).expanduser()
        if not target.exists():
            print(f"FEHLER: Pfad nicht gefunden: {target}", file=sys.stderr)
            return 1
        if action == "seal":
            if target.is_dir():
                candidates = [
                    item
                    for item in sorted(target.rglob("*"))
                    if item.is_file() and not is_sealed(item)
                ]
            else:
                candidates = [target]
            sealed = seal_paths(candidates, config_file=config_file)
            print(f"{len(sealed)} Datei(en) verschlüsselt in {target}")
            return 0
        if action == "open":
            out = Path(args.out).expanduser() if getattr(args, "out", None) else None
            written = open_file(target, out, config_file=config_file)
            print(f"Klartext-Kopie: {written}")
            return 0
    except RecordingCryptoError as exc:
        print(f"FEHLER: {exc}", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"FEHLER: {exc}", file=sys.stderr)
        return 1
    print("FEHLER: Unbekannter recordings-Befehl.", file=sys.stderr)
    return 2

