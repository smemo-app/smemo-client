"""HTTP-Client für die lokale Smemo-API (Token, Chunk-Upload, Datei-Upload)."""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any

import httpx

# Name des Anmelde-Cookies im Backend (`backend/app/auth.py`). Der Aufnahme-Client
# nutzt dessen Wert als Bearer-Token – so braucht er keinen Cookie-Speicher und
# keine CSRF-Köpfe.
SESSION_COOKIE = "smemo_sid"


class SmemoApiError(RuntimeError):
    """Antwort des Backends war ein Fehler."""


class SmemoApiClient:
    """HTTP-Client für die Smemo-API.

    Zwei Zugänge werden unterstützt:

    * ``token`` – gemeinsamer **Zugangs-Token** (``X-API-Token``): erfüllt das Gate
      und gilt im Break-Glass-Fall als Admin-Zugang.
    * ``session_token`` – Anmelde-Token eines **Benutzerkontos** (``Authorization:
      Bearer``). Wird über :meth:`login` geholt; das Backend prüft ihn ohne
      Cookie, deshalb ist hier kein CSRF-Token nötig.
    """

    def __init__(
        self,
        base_url: str,
        token: str | None = None,
        *,
        session_token: str | None = None,
        timeout: float = 60.0,
        session: httpx.Client | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.token = (token if token is not None else os.environ.get("SMEMO_TOKEN", "")).strip()
        self.session_token = (session_token or "").strip()
        self.user: dict[str, Any] = {}
        self._timeout = timeout
        self._owns_client = session is None
        self._client = session or httpx.Client(
            base_url=self.base_url, timeout=httpx.Timeout(timeout, connect=10.0)
        )

    # -- intern --------------------------------------------------------------
    def _headers(self) -> dict[str, str]:
        headers: dict[str, str] = {}
        if self.token:
            headers["X-API-Token"] = self.token
        if self.session_token:
            headers["Authorization"] = f"Bearer {self.session_token}"
        return headers

    @staticmethod
    def _error_detail(response: httpx.Response, method: str, path: str) -> str:
        detail = ""
        try:
            payload = response.json()
            detail = str(payload.get("detail") or payload)
        except ValueError:
            detail = response.text[:300]
        return f"{method} {path} -> {response.status_code}: {detail}"

    def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        headers = {**self._headers(), **kwargs.pop("headers", {})}
        try:
            response = self._client.request(method, path, headers=headers, **kwargs)
        except httpx.HTTPError as exc:
            raise SmemoApiError(f"Backend nicht erreichbar ({self.base_url}): {exc}") from exc
        if response.status_code >= 400:
            raise SmemoApiError(self._error_detail(response, method, path))
        return response

    # -- API -----------------------------------------------------------------
    def health(self) -> dict[str, Any]:
        return self._request("GET", "/api/health").json()

    def me(self) -> dict[str, Any]:
        """Anmeldezustand (``authenticated``, ``user``) – immer 200."""
        return self._request("GET", "/api/auth/me").json()

    def login(self, username: str, password: str) -> dict[str, Any]:
        """Anmeldung mit Benutzerkonto; die Sitzung wird als Bearer-Token genutzt.

        Das Backend setzt das Anmelde-Token nur als Cookie. Deshalb läuft die
        Anmeldung über einen eigenen Client **ohne** Cookie-Speicher: so bleibt
        der Haupt-Client cookie-frei und die CSRF-Prüfung (die nur bei
        Cookie-Anmeldung greift) wird nicht ausgelöst.
        """
        payload = {"username": username, "password": password}
        try:
            with httpx.Client(
                base_url=self.base_url, timeout=httpx.Timeout(self._timeout, connect=10.0)
            ) as plain:
                response = plain.post(
                    "/api/auth/login", json=payload, headers=self._headers()
                )
        except httpx.HTTPError as exc:
            raise SmemoApiError(f"Backend nicht erreichbar ({self.base_url}): {exc}") from exc
        if response.status_code >= 400:
            raise SmemoApiError(self._error_detail(response, "POST", "/api/auth/login"))
        session_token = response.cookies.get(SESSION_COOKIE) or ""
        if not session_token:
            raise SmemoApiError("Anmeldung lieferte keine Sitzung (Cookie fehlt).")
        body = response.json()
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

    def list_sessions(self) -> list[dict[str, Any]]:
        return self._request("GET", "/api/sessions").json().get("sessions", [])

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
