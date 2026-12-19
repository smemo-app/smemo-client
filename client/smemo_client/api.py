"""HTTP-Client für die lokale Smemo-API (Sitzung, Chunk-Upload, Datei-Upload).

**TLS:** Die Prüfung bleibt immer aktiv – es wird nur die Quelle der
Wurzelzertifikate gewählt (siehe :func:`verify_context`):

1. ``ca_bundle`` (Parameter · ``SMEMO_CA_BUNDLE`` · ``recorder.json``) – dieser
   PEM-Bundle wird verwendet (für eigene CAs, idealerweise als Kombi-Bundle).
2. sonst ``truststore``: der **Store des Betriebssystems** – damit gelten
   öffentliche Zertifikate *und* eine dort installierte eigene CA, genau wie im
   Browser.
3. sonst httpx-Standard (``certifi``): öffentliche Zertifikate funktionieren.
"""

from __future__ import annotations

import json
import os
import ssl
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Iterator

import httpx

from .settings import ENV_CA_BUNDLE

# Name des Anmelde-Cookies im Backend (`backend/app/auth.py`). Der Aufnahme-Client
# nutzt dessen Wert als Bearer-Token – so braucht er keinen Cookie-Speicher und
# keine CSRF-Köpfe.
SESSION_COOKIE = "smemo_sid"

#: Kurzhinweis für Zertifikatsfehler (Details: ``client/docs/TLS.md``).
TLS_HELP = (
    "Bei einem eigenen Zertifikat (z. B. https://smemo.local:8443) muss die "
    "Smemo-CA zusätzlich dem Client bekannt sein: im System-Zertifikatsspeicher "
    "installieren (wie beim Browser) oder eine CA-Datei angeben "
    "(SMEMO_CA_BUNDLE bzw. `smemo-client trust --ca <smemo-ca.crt>`). "
    "Anleitung: client/docs/TLS.md."
)


#: Hinweis bei ``429`` (Login-Rate-Limit bzw. Kontosperre).
RETRY_HINT = "Zu viele Fehlversuche – bitte einen Moment warten."
#: Hinweis bei ``401`` (abgelaufene oder fehlende Sitzung).
SESSION_EXPIRED_HINT = "Sitzung abgelaufen oder nicht angemeldet – bitte neu anmelden."


class SmemoApiError(RuntimeError):
    """Antwort des Backends war ein Fehler."""


def verify_context(ca_bundle: str | Path | None = None) -> ssl.SSLContext | bool:
    """Baut die TLS-Prüfung für httpx (``verify=...``).

    ``True`` bedeutet: httpx-Standard (certifi) – nur öffentliche Zertifikate.
    Ein ``SSLContext`` wird direkt verwendet, damit die Prüfung nachweislich
    aktiv bleibt (kein ``CERT_NONE``).
    """
    if ca_bundle:
        path = Path(ca_bundle).expanduser()
        if not path.is_file():
            raise SmemoApiError(f"CA-Datei nicht gefunden: {path}")
        return ssl.create_default_context(cafile=str(path))
    try:  # System-Store (Windows/macOS/Linux) – wie der Browser
        import truststore
    except ImportError:  # pragma: no cover - nur ohne truststore
        return True
    return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)


def describe_transport_error(exc: Exception) -> str:
    """Netzwerk-/TLS-Fehler in eine verständliche deutsche Meldung übersetzen.

    Reihenfolge: erst die **spezifischen** TLS-Fälle (Name/Zeitraum), dann der
    allgemeine Fall „Aussteller unbekannt" – OpenSSL hängt bei allen dreien
    ``certificate verify failed`` voran.
    """
    text = str(exc)
    lowered = text.lower()
    if (
        "hostname mismatch" in lowered
        or "certificate is not valid for" in lowered
        or "ip address mismatch" in lowered
    ):
        return (
            "Das Zertifikat passt nicht zur Adresse: In der Server-Adresse denselben "
            "Namen verwenden, der im Zertifikat steht (z. B. https://smemo.local:8443 "
            "statt der IP). Alternativ die IP in Caddyfile und Zertifikat aufnehmen."
        )
    if "certificate has expired" in lowered or "certificate is not yet valid" in lowered:
        return (
            "Das Zertifikat ist abgelaufen bzw. noch nicht gültig – auf dem Server neu "
            "ausstellen (python -m app.certificates --force) und Caddy neu starten."
        )
    if (
        "unable to get local issuer" in lowered
        or "self signed certificate" in lowered
        or "certificate verify failed" in lowered
    ):
        return f"Zertifikat des Servers nicht vertrauenswürdig (CA unbekannt). {TLS_HELP}"
    return text


class SmemoApiClient:
    """HTTP-Client für die Smemo-API.

    Zugriff gibt es nur mit **Benutzerkonto**: :meth:`login` holt eine
    Anmelde-Sitzung, deren Wert als ``Authorization: Bearer`` gesendet wird. Das
    Backend prüft den Bearer ohne Cookie, deshalb ist hier kein CSRF-Token nötig.

    Zur TLS-Prüfung: ``ca_bundle`` (Pfad zu einer PEM-Datei) hat Vorrang vor
    ``SMEMO_CA_BUNDLE``; ohne Angabe wird der System-Store bzw. ``certifi``
    verwendet – siehe :func:`verify_context`.
    """

    def __init__(
        self,
        base_url: str,
        *,
        session_token: str | None = None,
        timeout: float = 60.0,
        ca_bundle: str | None = None,
        session: httpx.Client | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.session_token = (session_token or "").strip()
        self.ca_bundle = (
            ca_bundle if ca_bundle is not None else os.environ.get(ENV_CA_BUNDLE, "")
        ).strip()
        self.user: dict[str, Any] = {}
        self._timeout = timeout
        self._owns_client = session is None
        if session is not None:
            # Fertiger Client (Tests/Launcher): TLS-Konfiguration bleibt seine Sache.
            self._verify: ssl.SSLContext | bool = True
            self._client = session
        else:
            self._verify = verify_context(self.ca_bundle)
            self._client = httpx.Client(
                base_url=self.base_url,
                timeout=httpx.Timeout(timeout, connect=10.0),
                verify=self._verify,
            )

    # -- intern --------------------------------------------------------------
    def _headers(self) -> dict[str, str]:
        headers: dict[str, str] = {}
        if self.session_token:
            headers["Authorization"] = f"Bearer {self.session_token}"
        return headers

    @staticmethod
    def _retry_hint(headers: Mapping[str, str]) -> str:
        """``Retry-After`` (Sekunden) in einen Wartehinweis übersetzen."""
        raw = (headers.get("Retry-After") or "").strip()
        try:
            seconds = max(1, int(float(raw)))
        except (TypeError, ValueError):
            return "Bitte einen Moment warten und erneut versuchen."
        return f"Bitte {seconds} s warten und erneut versuchen."

    @classmethod
    def _error_message(
        cls,
        *,
        method: str,
        path: str,
        status_code: int,
        detail: str,
        headers: Mapping[str, str],
    ) -> str:
        message = f"{method} {path} -> {status_code}: {detail}"
        if status_code == 429:
            return f"{message} ({cls._retry_hint(headers)})"
        # Login meldet einen 401 als „falsche Zugangsdaten" – nur bei
        # sitzungsgeschützten Aufrufen auf die abgelaufene Sitzung hinweisen.
        if status_code == 401 and not path.endswith("/auth/login"):
            return f"{message} {SESSION_EXPIRED_HINT}"
        return message

    @classmethod
    def _error_detail(cls, response: httpx.Response, method: str, path: str) -> str:
        detail = ""
        try:
            payload = response.json()
            detail = str(payload.get("detail") or payload)
        except ValueError:
            detail = response.text[:300]
        return cls._error_message(
            method=method,
            path=path,
            status_code=response.status_code,
            detail=detail,
            headers=response.headers,
        )

    def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        headers = {**self._headers(), **kwargs.pop("headers", {})}
        try:
            response = self._client.request(method, path, headers=headers, **kwargs)
        except httpx.HTTPError as exc:
            raised = SmemoApiError(
                f"Backend nicht erreichbar ({self.base_url}): {describe_transport_error(exc)}"
            )
            raise raised from exc
        if response.status_code >= 400:
            raise SmemoApiError(self._error_detail(response, method, path))
        return response

    # -- API -----------------------------------------------------------------
    def health(self) -> dict[str, Any]:
        return self._request("GET", "/api/health").json()

    def me(self) -> dict[str, Any]:
        """Anmeldezustand (``authenticated``, ``user``) – immer 200."""
        return self._request("GET", "/api/auth/me").json()

    def auth_status(self) -> dict[str, Any]:
        """Öffentlicher Auth-Status (Mehrbenutzer, HTTPS)."""
        return self._request("GET", "/api/auth/status").json()

    def _post_public(self, path: str, payload: dict[str, Any]) -> tuple[dict[str, Any], str]:
        """POST ohne Cookie-Speicher; liefert (Body, Sitzungs-Token).

        Das Backend setzt das Anmelde-Token nur als Cookie. Der Aufruf läuft
        über einen eigenen Client **ohne** Cookie-Speicher: so bleibt der
        Haupt-Client cookie-frei und die CSRF-Prüfung (nur bei Cookie-Anmeldung)
        wird nicht ausgelöst. Der Cookie-Wert wird als Bearer-Token übernommen.
        """
        try:
            with httpx.Client(
                base_url=self.base_url,
                timeout=httpx.Timeout(self._timeout, connect=10.0),
                verify=self._verify,
            ) as plain:
                response = plain.post(path, json=payload, headers=self._headers())
        except httpx.HTTPError as exc:
            raised = SmemoApiError(
                f"Backend nicht erreichbar ({self.base_url}): {describe_transport_error(exc)}"
            )
            raise raised from exc
        if response.status_code >= 400:
            raise SmemoApiError(self._error_detail(response, "POST", path))
        try:
            body = response.json()
        except ValueError:
            body = {}
        session_token = response.cookies.get(SESSION_COOKIE) or ""
        return dict(body or {}), session_token

    def _post_session(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        body, session_token = self._post_public(path, payload)
        if not session_token:
            # Neu (Hardware-Schlüssel): Passwort korrekt, aber der zweite Faktor
            # (WebAuthn/Passkey) fehlt – im Browser abschließen, TOTP nutzen oder
            # einen Wiederherstellungscode verwenden.
            if str((body or {}).get("next") or "") == "webauthn":
                raise SmemoApiError(
                    "Dieses Konto verlangt einen Hardware-Schlüssel (WebAuthn). "
                    "Bitte im Browser mit Passkey anmelden – oder, falls 2FA aktiv "
                    "ist, den 2FA-Code mit angeben (--totp) bzw. einen "
                    "Wiederherstellungscode (--recovery-code) verwenden."
                )
            raise SmemoApiError("Anmeldung lieferte keine Sitzung (Cookie fehlt).")
        self.session_token = session_token
        self.user = dict(body.get("user") or {})
        return body

    def login(
        self, username: str, password: str, totp: str | None = None
    ) -> dict[str, Any]:
        """Anmeldung mit Benutzerkonto; die Sitzung wird als Bearer-Token genutzt.

        ``totp`` ist der 6-stellige Code der Authenticator-App – nötig, wenn für
        das Konto 2FA aktiviert ist. Fehlt der Code, antwortet das Backend mit
        „2FA-Code erforderlich.“ (das Einrichtungsfenster blendet das Feld ein).

        Hat das Konto einen **Hardware-Schlüssel (WebAuthn)** registriert, kann
        der native Client ihn nicht verwenden. In dem Fall gelingt der Login nur
        mit **TOTP-Code** (falls 2FA zusätzlich aktiv ist). Ist das Konto
        **passwortlos**, ist der Passwort-Login gesperrt – dann hilft
        :meth:`login_with_recovery`.
        """
        payload = {"username": username, "password": password}
        code = (totp or "").strip()
        if code:
            payload["totp"] = code
        return self._post_session("/api/auth/login", payload)

    def login_with_recovery(
        self, username: str, code: str, password: str | None = None
    ) -> dict[str, Any]:
        """Notfall-Anmeldung mit einem Wiederherstellungscode.

        Passwortlose Konten melden sich allein mit dem Code an. Für Konten mit
        Passwort ist zusätzlich ``password`` nötig (sonst meldet das Backend
        ``next: password``).
        """
        payload: dict[str, Any] = {"username": username, "code": code}
        if password:
            payload["password"] = password
        body, session_token = self._post_public("/api/auth/login/recovery", payload)
        if not session_token:
            if str((body or {}).get("next") or "") == "password":
                raise SmemoApiError(
                    "Für dieses Konto ist zusätzlich das Passwort erforderlich."
                )
            raise SmemoApiError(
                "Wiederherstellungscode ungültig oder Konto nicht nutzbar."
            )
        self.session_token = session_token
        self.user = dict(body.get("user") or {})
        return body

    def logout(self) -> None:
        if not self.session_token:
            return
        try:
            self._request("POST", "/api/auth/logout")
        finally:
            self.session_token = ""
            self.user = {}

    # -- Konto & Sicherheit ---------------------------------------------------
    def totp_status(self) -> dict[str, Any]:
        """2FA-Status des eigenen Kontos (``enabled``, ``confirmed_at``)."""
        return self._request("GET", "/api/auth/totp").json()

    def start_totp_setup(self) -> dict[str, Any]:
        """Neues 2FA-Secret erzeugen (noch deaktiviert). Liefert Secret/URI/QR."""
        return self._request("POST", "/api/auth/totp/setup").json()

    def enable_totp(self, code: str) -> dict[str, Any]:
        """2FA nach erfolgreicher Code-Prüfung aktivieren."""
        return self._request(
            "POST", "/api/auth/totp/enable", json={"code": (code or "").strip()}
        ).json()

    def disable_totp(self, password: str, code: str | None = None) -> dict[str, Any]:
        """2FA deaktivieren (Passwort; bei aktivem 2FA zusätzlich Code)."""
        payload: dict[str, Any] = {"password": password}
        if (code or "").strip():
            payload["code"] = code.strip()
        return self._request("POST", "/api/auth/totp/disable", json=payload).json()

    def change_password(self, current_password: str, new_password: str) -> dict[str, Any]:
        """Eigenes Passwort ändern (nur mit Benutzerkonto)."""
        return self._request(
            "POST",
            "/api/auth/password",
            json={
                "current_password": current_password,
                "new_password": new_password,
            },
        ).json()

    def recovery_status(self) -> dict[str, Any]:
        """Status der Wiederherstellungscodes (``remaining``, ``total``, ``auth_mode``)."""
        return self._request("GET", "/api/auth/recovery").json()

    def generate_recovery_codes(self) -> list[str]:
        """Neue Wiederherstellungscodes erzeugen (Klartext nur einmalig zurück)."""
        return list(self._request("POST", "/api/auth/recovery").json().get("codes") or [])

    def delete_recovery_codes(self) -> None:
        """Alle Wiederherstellungscodes verwerfen."""
        self._request("DELETE", "/api/auth/recovery")

    def disable_passwordless(
        self, new_password: str, *, keep_as_second_factor: bool = True
    ) -> dict[str, Any]:
        """Passwortlose Anmeldung beenden und ein neues Passwort setzen."""
        return self._request(
            "POST",
            "/api/auth/passwordless/disable",
            json={
                "new_password": new_password,
                "keep_as_second_factor": bool(keep_as_second_factor),
            },
        ).json()

    def login_history(self, limit: int = 25) -> list[dict[str, Any]]:
        """Eigene Anmelde-Historie (neueste zuerst)."""
        payload = self._request(
            "GET", "/api/auth/logins", params={"limit": max(1, min(100, int(limit)))}
        ).json()
        return list(payload.get("events") or [])

    def create_capture(
        self,
        *,
        title: str,
        source: str,
        live: bool,
        language: str = "",
        speakers: int = 0,
    ) -> dict[str, Any]:
        return self._request(
            "POST",
            "/api/capture/sessions",
            json={
                "title": title,
                "source": source,
                "live": live,
                "language": language,
                "speakers": max(0, int(speakers or 0)),
            },
        ).json()

    def upload_chunk(
        self,
        session_id: str,
        track_id: str,
        seq: int,
        payload: bytes,
        *,
        retries: int = 3,
    ) -> dict[str, Any]:
        last_error: Exception | None = None
        for attempt in range(1, retries + 1):
            try:
                return self._request(
                    "POST",
                    f"/api/capture/sessions/{session_id}/chunks",
                    params={"track": track_id, "seq": seq},
                    content=payload,
                    headers={"Content-Type": "application/octet-stream"},
                ).json()
            except SmemoApiError as exc:
                last_error = exc
                if attempt >= retries:
                    break
                time.sleep(0.4 * attempt)
        raise SmemoApiError(f"Chunk {seq} konnte nicht hochgeladen werden: {last_error}")

    def finish(self, session_id: str) -> dict[str, Any]:
        return self._request("POST", f"/api/capture/sessions/{session_id}/finish").json()

    def abort(self, session_id: str) -> None:
        self._request("POST", f"/api/capture/sessions/{session_id}/abort")

    def get_session(self, session_id: str) -> dict[str, Any]:
        return self._request("GET", f"/api/sessions/{session_id}").json()

    def list_sessions(self, folder: str | None = None) -> list[dict[str, Any]]:
        """Eigene Aufnahmen; ``folder`` filtert nach Ordner (``"root"`` = ohne)."""
        if folder:
            response = self._request("GET", "/api/sessions", params={"folder": folder})
        else:
            response = self._request("GET", "/api/sessions")
        return response.json().get("sessions", [])

    def list_tags(self) -> list[dict[str, Any]]:
        """Tags des Kontos (nur ``id`` und ``label`` – keine Farbe mehr)."""
        return self._request("GET", "/api/tags").json().get("tags", [])

    def set_session_tags(
        self, session_id: str, tags: list[dict[str, str]]
    ) -> list[dict[str, Any]]:
        """Tags einer Aufnahme setzen – es wird nur das ``label`` gesendet."""
        labels = [
            {"label": str(item.get("label") or "")}
            for item in tags
            if str(item.get("label") or "").strip()
        ]
        return (
            self._request("PUT", f"/api/sessions/{session_id}/tags", json={"tags": labels})
            .json()
            .get("tags", [])
        )

    def update_session(self, session_id: str, **fields: Any) -> dict[str, Any]:
        """Beliebige Felder einer Aufnahme ändern (z. B. ``title``, ``favorite``)."""
        return self._request("PATCH", f"/api/sessions/{session_id}", json=fields).json()

    def set_session_favorite(self, session_id: str, value: bool) -> dict[str, Any]:
        return self.update_session(session_id, favorite=bool(value))

    def delete_session(self, session_id: str) -> None:
        self._request("DELETE", f"/api/sessions/{session_id}")

    # -- Ordner ---------------------------------------------------------------
    def list_folders(self) -> list[dict[str, Any]]:
        """Ordnerbaum des Kontos (``id``, ``name``, ``parent_id``)."""
        return self._request("GET", "/api/folders").json().get("folders", [])

    def create_folder(self, name: str, parent_id: str | None = None) -> dict[str, Any]:
        payload: dict[str, Any] = {"name": name}
        if parent_id:
            payload["parent_id"] = parent_id
        return self._request("POST", "/api/folders", json=payload).json().get("folder", {})

    def update_folder(
        self,
        folder_id: str,
        *,
        name: str | None = None,
        parent_id: str | None = None,
        move: bool = False,
    ) -> dict[str, Any]:
        """Ordner umbenennen (``name``) und/oder verschieben (``move``+``parent_id``)."""
        payload: dict[str, Any] = {}
        if name is not None:
            payload["name"] = name
        if move:
            payload["move"] = True
            payload["parent_id"] = parent_id
        return (
            self._request("PATCH", f"/api/folders/{folder_id}", json=payload)
            .json()
            .get("folder", {})
        )

    def delete_folder(self, folder_id: str) -> None:
        self._request("DELETE", f"/api/folders/{folder_id}")

    def move_sessions(
        self, session_ids: list[str], folder_id: str | None = None
    ) -> dict[str, Any]:
        """Aufnahmen in einen Ordner verschieben (``folder_id=None`` = Wurzel)."""
        return self._request(
            "POST",
            "/api/sessions/move",
            json={"ids": list(session_ids), "folder_id": folder_id},
        ).json()

    def update_preferences(self, *, context_latest_limit: int) -> dict[str, Any]:
        """Eigene Einstellungen (Anzahl der „letzten“ Aufnahmen im Chat-Kontext)."""
        return (
            self._request(
                "PATCH",
                "/api/auth/preferences",
                json={"context_latest_limit": int(context_latest_limit)},
            )
            .json()
            .get("preferences", {})
        )

    # -- Chat -----------------------------------------------------------------
    def chat_models(self) -> dict[str, Any]:
        """Provider + Modelle inkl. Stärke und Fähigkeiten (für die Modellwahl)."""
        return self._request("GET", "/api/chat/models").json()

    def chat_skills(self) -> list[dict[str, Any]]:
        """Umschaltbare Chat-Skills (eingebaut + benutzerdefiniert)."""
        return self._request("GET", "/api/chat/skills").json().get("skills", [])

    def rag_sources(self) -> dict[str, Any]:
        """Aufnahmen für die Kontextauswahl im Chat (id, Titel, indexiert?)."""
        return self._request("GET", "/api/rag/sources").json()

    def list_chats(self, search: str = "") -> list[dict[str, Any]]:
        params = {"search": search} if search.strip() else None
        return self._request("GET", "/api/chats", params=params).json().get("chats", [])

    def create_chat(
        self,
        *,
        title: str = "",
        provider: str = "",
        model: str = "",
        skills: list[str] | None = None,
        context_session_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        payload = {
            "title": title,
            "provider": provider,
            "model": model,
            "skills": list(skills or []),
            "context_session_ids": list(context_session_ids or []),
        }
        return self._request("POST", "/api/chats", json=payload).json().get("chat", {})

    def get_chat(self, chat_id: str) -> dict[str, Any]:
        """Chat inkl. ``messages`` (verschlüsselt auf dem Server)."""
        return self._request("GET", f"/api/chats/{chat_id}").json()

    def update_chat(self, chat_id: str, **fields: Any) -> dict[str, Any]:
        return (
            self._request("PATCH", f"/api/chats/{chat_id}", json=fields)
            .json()
            .get("chat", {})
        )

    def delete_chat(self, chat_id: str) -> None:
        self._request("DELETE", f"/api/chats/{chat_id}")

    def send_chat_message(
        self,
        chat_id: str,
        *,
        content: str,
        provider: str = "",
        model: str = "",
        attachments: list[str] | None = None,
    ) -> dict[str, Any]:
        payload = {
            "content": content,
            "provider": provider,
            "model": model,
            "attachments": list(attachments or []),
        }
        return self._request(
            "POST", f"/api/chats/{chat_id}/messages", json=payload
        ).json()

    def upload_chat_attachment(self, chat_id: str, path: Path) -> dict[str, Any]:
        """Datei/Bild an einen Chat anhängen (verschlüsselt gespeichert)."""
        path = Path(path)
        if not path.is_file():
            raise SmemoApiError(f"Datei nicht gefunden: {path}")
        with path.open("rb") as handle:
            files = {"file": (path.name, handle, "application/octet-stream")}
            return (
                self._request(
                    "POST", f"/api/chats/{chat_id}/attachments", files=files
                )
                .json()
                .get("attachment", {})
            )

    def stream_chat_message(
        self,
        chat_id: str,
        *,
        content: str,
        provider: str = "",
        model: str = "",
        attachments: list[str] | None = None,
    ) -> Iterator[dict[str, Any]]:
        """Nachricht senden und die Antwort als Ereignisse streamen (SSE).

        Liefert nacheinander ``{"type": "user"|"thinking"|"content"|"done"|"error", ...}``.
        """
        payload = {
            "content": content,
            "provider": provider,
            "model": model,
            "attachments": list(attachments or []),
        }
        path = f"/api/chats/{chat_id}/messages/stream"
        headers = {**self._headers(), "Accept": "text/event-stream"}
        try:
            with self._client.stream(
                "POST",
                path,
                json=payload,
                headers=headers,
                timeout=httpx.Timeout(None, connect=15.0),
            ) as response:
                if response.status_code >= 400:
                    detail = response.read().decode("utf-8", "replace")[:300]
                    raise SmemoApiError(
                        self._error_message(
                            method="POST",
                            path=path,
                            status_code=response.status_code,
                            detail=detail,
                            headers=response.headers,
                        )
                    )
                for line in response.iter_lines():
                    text = line.strip()
                    if not text.startswith("data:"):
                        continue
                    data = text[len("data:") :].strip()
                    if not data:
                        continue
                    try:
                        yield json.loads(data)
                    except ValueError:
                        continue
        except httpx.HTTPError as exc:
            raised = SmemoApiError(
                f"Backend nicht erreichbar ({self.base_url}): {describe_transport_error(exc)}"
            )
            raise raised from exc

    def upload_file(
        self,
        path: Path,
        *,
        title: str = "",
        language: str = "",
        auto_analyze: bool = False,
        speakers: int = 0,
    ) -> dict[str, Any]:
        path = Path(path)
        if not path.is_file():
            raise SmemoApiError(f"Datei nicht gefunden: {path}")
        with path.open("rb") as handle:
            files = {"file": (path.name, handle, "application/octet-stream")}
            data = {"title": title, "language": language}
            data["auto_analyze"] = "true" if auto_analyze else "false"
            data["speakers"] = str(max(0, int(speakers or 0)))
            return self._request("POST", "/api/sessions", files=files, data=data).json()

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> "SmemoApiClient":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()
