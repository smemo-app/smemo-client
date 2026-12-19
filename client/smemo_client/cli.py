"""Kommandozeile: ``python -m smemo_client <devices|health|record|upload|trust>``."""

from __future__ import annotations

import argparse
import getpass
import json
import signal
import sys
from dataclasses import replace
from pathlib import Path

from .api import SmemoApiClient, SmemoApiError
from .capture import describe_backends
from .recorder import Recorder, RecordOptions
from .settings import (
    RecorderConfig,
    config_path,
    normalize_server_url,
    resolve_config,
    save_config,
)

CA_HELP = (
    "CA-Bundle (PEM) für Server mit eigenem Zertifikat – ohne Angabe gilt der "
    "System-Speicher (öffentliche Zertifikate)"
)
CONFIG_HELP = "Andere Konfigurationsdatei (Standard: recorder.json im Benutzerprofil)"


def _add_auth_args(parser: argparse.ArgumentParser) -> None:
    """Gemeinsame Optionen der Konto-/Auth-Befehle."""
    parser.add_argument(
        "--api", default=None, help="Server-Adresse (Standard: gespeicherte Konfiguration)"
    )
    parser.add_argument("--ca-bundle", default=None, help=CA_HELP)
    parser.add_argument("--config", default=None, help=CONFIG_HELP)
    parser.add_argument("--json", action="store_true", help="Ergebnis als JSON ausgeben")



def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="smemo_client",
        description="Nativer Aufnahme-Client für Smemo (Mikrofon + Systemaudio).",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    devices = subparsers.add_parser("devices", help="Audio-Geräte und Backends anzeigen")
    devices.add_argument("--json", action="store_true", help="Maschinenlesbare Ausgabe")

    health = subparsers.add_parser("health", help="Backend-Erreichbarkeit prüfen")
    health.add_argument("--api", default=None)
    health.add_argument("--ca-bundle", default=None, help=CA_HELP)
    health.add_argument("--config", default=None, help=CONFIG_HELP)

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
    record.add_argument("--api", default=None)
    record.add_argument("--ca-bundle", default=None, help=CA_HELP)
    record.add_argument("--config", default=None, help=CONFIG_HELP)

    upload = subparsers.add_parser("upload", help="Audiodatei hochladen und verarbeiten lassen")
    upload.add_argument("path", help="Pfad zur Audiodatei")
    upload.add_argument("--title", default="")
    upload.add_argument("--language", default="")
    upload.add_argument("--auto-analyze", action="store_true")
    upload.add_argument(
        "--speakers", type=int, default=0, help="Erwartete Sprecherzahl (0 = automatisch)"
    )
    upload.add_argument("--api", default=None)
    upload.add_argument("--ca-bundle", default=None, help=CA_HELP)
    upload.add_argument("--config", default=None, help=CONFIG_HELP)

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
        help="Einrichtung öffnen (Server-Adresse, Benutzerkonto)",
    )
    gui.add_argument(
        "--config",
        default=None,
        help="Andere Konfigurationsdatei (Standard: recorder.json im Benutzerprofil)",
    )

    login = subparsers.add_parser(
        "login", help="Mit Benutzerkonto anmelden (Sitzung speichern, 2FA möglich)"
    )
    login.add_argument("--username", required=True)
    login.add_argument(
        "--password", default=None, help="Passwort (leer = geschützte Abfrage)"
    )
    login.add_argument(
        "--totp", default=None, help="2FA-Code (6 Stellen, nur bei aktiviertem 2FA)"
    )
    login.add_argument(
        "--recovery-code",
        default=None,
        help="Wiederherstellungscode (Notfallzugang; Pflicht bei passwortlosen Konten)",
    )
    _add_auth_args(login)

    logout = subparsers.add_parser("logout", help="Benutzer-Sitzung beenden")
    _add_auth_args(logout)

    whoami = subparsers.add_parser("whoami", help="Angemeldetes Konto/Status anzeigen")
    _add_auth_args(whoami)

    totp = subparsers.add_parser("totp", help="Zwei-Faktor-Authentifizierung (2FA)")
    totp_sub = totp.add_subparsers(dest="totp_command", required=True)
    totp_status = totp_sub.add_parser("status", help="2FA-Status anzeigen")
    _add_auth_args(totp_status)
    totp_setup = totp_sub.add_parser(
        "setup", help="Neues Secret erzeugen (Secret/URI ausgeben)"
    )
    _add_auth_args(totp_setup)
    totp_enable = totp_sub.add_parser(
        "enable", help="2FA mit Code aus der Authenticator-App aktivieren"
    )
    totp_enable.add_argument("code", help="6-stelliger Code")
    _add_auth_args(totp_enable)
    totp_disable = totp_sub.add_parser("disable", help="2FA deaktivieren")
    totp_disable.add_argument(
        "--password", default=None, help="Passwort (leer = geschützte Abfrage)"
    )
    totp_disable.add_argument("--code", default=None, help="2FA-Code (bei aktivem 2FA)")
    _add_auth_args(totp_disable)

    recovery = subparsers.add_parser(
        "recovery", help="Wiederherstellungscodes (Notfallzugang)"
    )
    recovery_sub = recovery.add_subparsers(dest="recovery_command", required=True)
    recovery_status = recovery_sub.add_parser("status", help="Anzahl verfügbarer Codes")
    _add_auth_args(recovery_status)
    recovery_generate = recovery_sub.add_parser(
        "generate", help="Neue Codes erzeugen (Klartext einmalig ausgeben)"
    )
    _add_auth_args(recovery_generate)
    recovery_clear = recovery_sub.add_parser("clear", help="Alle Codes verwerfen")
    _add_auth_args(recovery_clear)

    password = subparsers.add_parser("password", help="Eigenes Passwort ändern")
    password_sub = password.add_subparsers(dest="password_command", required=True)
    password_change = password_sub.add_parser("change", help="Passwort ändern")
    password_change.add_argument(
        "--current", default=None, help="Aktuelles Passwort (leer = Abfrage)"
    )
    password_change.add_argument(
        "--new", default=None, help="Neues Passwort (leer = Abfrage)"
    )
    _add_auth_args(password_change)

    logins = subparsers.add_parser("logins", help="Eigenen Anmeldeverlauf anzeigen")
    logins.add_argument("--limit", type=int, default=25, help="Anzahl (1–100)")
    _add_auth_args(logins)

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
    api_url = args.api
    if options.upload:
        api_url, ca_bundle, session_token = _connection(args)
        api = SmemoApiClient(
            api_url, session_token=session_token, ca_bundle=ca_bundle
        )
        try:
            health = api.health()
        except SmemoApiError as exc:
            print(f"FEHLER: {exc}", file=sys.stderr)
            print("Tipp: Backend starten (docker compose up -d) oder --no-upload nutzen.", file=sys.stderr)
            api.close()
            return 2
        print(f"Backend ok: {health.get('status')} ({api_url})", flush=True)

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
        print(
            f"Verarbeitung gestartet – UI: {api_url.rstrip('/')}/sessions/{summary['session_id']}"
        )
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
    if args.command == "login":
        return _handle_login(args)
    if args.command == "logout":
        return _handle_logout(args)
    if args.command == "whoami":
        return _handle_whoami(args)
    if args.command == "totp":
        return _handle_totp(args)
    if args.command == "recovery":
        return _handle_recovery(args)
    if args.command == "password":
        return _handle_password(args)
    if args.command == "logins":
        return _handle_logins(args)
    parser.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())


def _config_file(value: str | None) -> Path:
    return Path(value).expanduser() if value else config_path()


def _connection(args: argparse.Namespace) -> tuple[str, str, str]:
    """Adresse/CA/Sitzung aus Parametern und gespeicherter Konfiguration."""
    config = resolve_config(_config_file(getattr(args, "config", None)))
    api_value = getattr(args, "api", None)
    if api_value:
        api_url = normalize_server_url(api_value)
    else:
        api_url = config.url or "http://127.0.0.1:8080"
    ca_value = getattr(args, "ca_bundle", None)
    ca_bundle = (ca_value if ca_value is not None else config.ca_bundle).strip()
    return api_url, ca_bundle, config.session_token


def _account_client(args: argparse.Namespace) -> tuple[RecorderConfig, Path, SmemoApiClient]:
    """Konfiguration und API-Client für die Konto-Befehle (Benutzer-Sitzung)."""
    config_file = _config_file(getattr(args, "config", None))
    config = resolve_config(config_file)
    api_value = getattr(args, "api", None)
    url = normalize_server_url(api_value) if api_value else config.url
    if not url:
        raise ValueError(
            "Keine Server-Adresse bekannt – --api angeben oder zuerst die "
            "Einrichtung (gui --settings) ausführen."
        )
    ca_value = getattr(args, "ca_bundle", None)
    ca_bundle = (ca_value if ca_value is not None else config.ca_bundle).strip()
    api = SmemoApiClient(
        url, session_token=config.session_token, timeout=20.0, ca_bundle=ca_bundle
    )
    return config, config_file, api


def _save_auth(
    config: RecorderConfig,
    config_file: Path,
    api: SmemoApiClient,
    *,
    username: str,
    session_token: str,
) -> RecorderConfig:
    updated = replace(
        config,
        url=api.base_url,
        username=(username or "").strip(),
        session_token=session_token,
        ca_bundle=api.ca_bundle,
    )
    save_config(updated, config_file)
    return updated


def _prompt_password(label: str = "Passwort", *, confirm: bool = False) -> str:
    value = getpass.getpass(f"{label}: ")
    if confirm and value != getpass.getpass("Passwort wiederholen: "):
        raise ValueError("Die beiden Passwörter stimmen nicht überein.")
    return value


def _print_error(message: str) -> int:
    print(f"FEHLER: {message}", file=sys.stderr)
    return 1


def _handle_login(args: argparse.Namespace) -> int:
    try:
        config, config_file, api = _account_client(args)
    except ValueError as exc:
        return _print_error(str(exc))
    try:
        recovery_code = (getattr(args, "recovery_code", None) or "").strip()
        if recovery_code:
            # Notfallzugang: passwortlose Konten brauchen kein Passwort, Konten
            # mit Passwort geben es zusätzlich an.
            password = args.password
            if password is None and sys.stdin.isatty():
                password = _prompt_password(
                    "Passwort (nur bei Konten mit Passwort, sonst leer lassen)",
                )
            body = api.login_with_recovery(
                str(args.username), recovery_code, password=password or None
            )
        else:
            password = args.password
            if password is None:
                password = _prompt_password()
            if not password:
                return _print_error("Bitte das Passwort eingeben.")
            try:
                body = api.login(str(args.username), password, totp=args.totp)
            except SmemoApiError as exc:
                # Zweiter Faktor fehlt: entweder 2FA-Code oder Hardware-Schlüssel.
                # Bei aktivem 2FA kann der Code nachgereicht werden – so bleibt der
                # native Client nutzbar, auch wenn ein Passkey registriert ist.
                second_factor = (
                    "2FA-Code erforderlich" in str(exc)
                    or "Hardware-Schlüssel" in str(exc)
                )
                if args.totp is None and second_factor and sys.stdin.isatty():
                    code = input("2FA-Code (6 Stellen, falls aktiviert – sonst leer): ").strip()
                    if not code:
                        raise
                    body = api.login(str(args.username), password, totp=code)
                else:
                    raise
        _save_auth(
            config,
            config_file,
            api,
            username=str(args.username),
            session_token=api.session_token,
        )
        user = body.get("user") or {}
    except (SmemoApiError, ValueError, OSError) as exc:
        return _print_error(str(exc))
    finally:
        api.close()
    if args.json:
        print(
            json.dumps(
                {"user": user, "session_saved": str(config_file)},
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        print(
            f"Angemeldet als {user.get('username') or args.username} "
            f"({user.get('role') or '?'}) – Sitzung gespeichert: {config_file}"
        )
        if user.get("totp_enabled"):
            print("Hinweis: Für dieses Konto ist 2FA aktiv.")
    return 0


def _handle_logout(args: argparse.Namespace) -> int:
    try:
        config, config_file, api = _account_client(args)
    except ValueError as exc:
        return _print_error(str(exc))
    had_session = bool(config.session_token)
    try:
        if had_session:
            api.logout()
    except SmemoApiError:
        pass  # Sitzung war bereits ungültig – lokal trotzdem entfernen
    finally:
        api.close()
    try:
        save_config(replace(config, session_token=""), config_file)
    except OSError as exc:
        return _print_error(f"Nicht gespeichert: {exc}")
    if args.json:
        print(json.dumps({"logged_out": True, "config": str(config_file)}))
    elif had_session:
        print(f"Abgemeldet – Sitzung entfernt: {config_file}")
    else:
        print(f"Keine gespeicherte Sitzung vorhanden: {config_file}")
    return 0


def _handle_whoami(args: argparse.Namespace) -> int:
    try:
        _config, _path, api = _account_client(args)
    except ValueError as exc:
        return _print_error(str(exc))
    try:
        me = api.me()
        status = api.auth_status()
    except SmemoApiError as exc:
        return _print_error(str(exc))
    finally:
        api.close()
    if args.json:
        print(json.dumps({"me": me, "status": status}, ensure_ascii=False, indent=2))
        return 0
    user = me.get("user") or {}
    if me.get("authenticated") and user.get("username"):
        print(
            f"Angemeldet als {user.get('username')} "
            f"({user.get('role') or '?'}) – {status.get('public_origin') or ''}".rstrip()
        )
        if user.get("totp_enabled"):
            print("2FA: aktiv")
    else:
        print("Nicht angemeldet (keine gültige Sitzung).")
    return 0


def _handle_totp(args: argparse.Namespace) -> int:
    try:
        _config, _path, api = _account_client(args)
    except ValueError as exc:
        return _print_error(str(exc))
    command = str(getattr(args, "totp_command", ""))
    try:
        if command == "status":
            data = api.totp_status()
            if args.json:
                print(json.dumps(data, ensure_ascii=False, indent=2))
            elif data.get("enabled"):
                print(f"2FA ist aktiv (seit {data.get('confirmed_at') or 'unbekannt'}).")
            else:
                print("2FA ist nicht aktiv.")
            return 0
        if command == "setup":
            data = api.start_totp_setup()
            if args.json:
                print(json.dumps(data, ensure_ascii=False, indent=2))
            else:
                print("2FA einrichten – Secret in der Authenticator-App hinterlegen:")
                print(f"  Secret: {data.get('secret') or ''}")
                print(f"  URI:    {data.get('uri') or ''}")
                print("Danach: smemo-client totp enable <6-stelliger-Code>")
            return 0
        if command == "enable":
            code = str(args.code or "").strip()
            if not code.isdigit() or len(code) != 6:
                return _print_error("Der Code muss 6 Ziffern haben.")
            data = api.enable_totp(code)
            print(
                json.dumps(data, ensure_ascii=False)
                if args.json
                else "2FA ist jetzt aktiv."
            )
            return 0
        if command == "disable":
            password = args.password
            if password is None:
                password = _prompt_password()
            data = api.disable_totp(password, args.code)
            print(
                json.dumps(data, ensure_ascii=False)
                if args.json
                else "2FA ist deaktiviert."
            )
            return 0
    except (SmemoApiError, ValueError) as exc:
        return _print_error(str(exc))
    finally:
        api.close()
    return _print_error("Unbekannter totp-Befehl.")


def _handle_recovery(args: argparse.Namespace) -> int:
    try:
        _config, _path, api = _account_client(args)
    except ValueError as exc:
        return _print_error(str(exc))
    command = str(getattr(args, "recovery_command", ""))
    try:
        if command == "status":
            data = api.recovery_status()
            if args.json:
                print(json.dumps(data, ensure_ascii=False, indent=2))
            else:
                print(
                    f"Wiederherstellungscodes: {data.get('remaining', 0)} von "
                    f"{data.get('total', 0)} verfügbar "
                    f"(Modus: {data.get('auth_mode') or '?'})."
                )
            return 0
        if command == "generate":
            codes = api.generate_recovery_codes()
            if args.json:
                print(json.dumps({"codes": codes}, ensure_ascii=False, indent=2))
            else:
                print("Neue Wiederherstellungscodes – nur jetzt sichtbar, sicher aufbewahren:")
                for code in codes:
                    print(f"  {code}")
            return 0
        if command == "clear":
            api.delete_recovery_codes()
            print(
                json.dumps({"ok": True}, ensure_ascii=False)
                if args.json
                else "Wiederherstellungscodes verworfen."
            )
            return 0
    except (SmemoApiError, ValueError) as exc:
        return _print_error(str(exc))
    finally:
        api.close()
    return _print_error("Unbekannter recovery-Befehl.")


def _handle_password(args: argparse.Namespace) -> int:
    if str(getattr(args, "password_command", "")) != "change":
        return _print_error("Unbekannter password-Befehl.")
    try:
        config, config_file, api = _account_client(args)
    except ValueError as exc:
        return _print_error(str(exc))
    try:
        current = args.current
        if current is None:
            current = _prompt_password("Aktuelles Passwort")
        new = args.new
        if new is None:
            new = _prompt_password("Neues Passwort (min. 10 Zeichen)", confirm=True)
        if len(new) < 10:
            return _print_error("Das neue Passwort muss mindestens 10 Zeichen haben.")
        api.change_password(current, new)
    except (SmemoApiError, ValueError) as exc:
        return _print_error(str(exc))
    finally:
        api.close()
    # Das Backend beendet nach dem Wechsel alle Sitzungen.
    try:
        save_config(replace(config, session_token=""), config_file)
    except OSError as exc:
        return _print_error(f"Passwort geändert, aber nicht gespeichert: {exc}")
    print("Passwort geändert. Die Sitzung wurde beendet – bitte neu anmelden.")
    return 0


def _handle_logins(args: argparse.Namespace) -> int:
    try:
        _config, _path, api = _account_client(args)
    except ValueError as exc:
        return _print_error(str(exc))
    try:
        events = api.login_history(int(args.limit))
    except SmemoApiError as exc:
        return _print_error(str(exc))
    finally:
        api.close()
    if args.json:
        print(json.dumps({"events": events}, ensure_ascii=False, indent=2))
        return 0
    if not events:
        print("Kein Anmeldeverlauf vorhanden.")
        return 0
    print(f"{'Zeit':<20}  {'Ergebnis':<8}  {'Methode':<14}  {'Client':<22}  IP")
    for event in events:
        stamp = str(event.get("at") or "").replace("T", " ")[:19]
        print(
            f"{stamp:<20}  {'ok' if event.get('success') else 'Fehler':<8}  "
            f"{(event.get('method') or '')!s:<14}  "
            f"{(event.get('client') or '')!s:<22}  {event.get('ip') or ''}"
        )
    return 0


def _handle_health(args: argparse.Namespace) -> int:
    api_url, ca_bundle, session_token = _connection(args)
    api = SmemoApiClient(
        api_url, session_token=session_token, ca_bundle=ca_bundle
    )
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
    api_url, ca_bundle, session_token = _connection(args)
    api = SmemoApiClient(
        api_url, session_token=session_token, ca_bundle=ca_bundle
    )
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
    print(f"UI: {api_url.rstrip('/')}/sessions/{session_id}")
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
    print("Prüfen: smemo-client health --api https://<server>:8443")
    return 0


def _handle_recordings(args: argparse.Namespace) -> int:
    """Verschlüsselung der lokalen Aufnahmen: Einstellung, Versiegeln, Öffnen."""
    from dataclasses import replace

    from .recordings_crypto import (
        RecordingCryptoError,
        is_sealed,
        open_file,
        seal_paths,
    )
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

