"""TLS-Prüfung des API-Clients.

Zwei Zusagen werden geprüft:

* **Öffentliche Zertifikate** funktionieren ohne jede Einstellung (System-Speicher
  über ``truststore``, sonst ``certifi``).
* Eine **eigene CA** lässt sich über eine CA-Datei (``ca_bundle``) ergänzen –
  inklusive Kombi-Bundle, damit öffentliche Zertifikate gültig bleiben.
"""

from __future__ import annotations

import ssl
import sys
from pathlib import Path

import pytest

CLIENT_ROOT = Path(__file__).resolve().parents[1]
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

from smemo_client.api import (  # noqa: E402
    SmemoApiClient,
    SmemoApiError,
    describe_transport_error,
    verify_context,
)
from smemo_client.settings import load_config  # noqa: E402
from smemo_client.trust import (  # noqa: E402
    TrustError,
    build_bundle,
    certifi_bundle,
    clear_ca,
    install_ca,
)

PEM = (
    "-----BEGIN CERTIFICATE-----\n"
    "MIIBhTCCASugAwIBAgIUZGVtby1jYQ==\n"
    "-----END CERTIFICATE-----\n"
)


def write_ca(tmp_path: Path, name: str = "smemo-ca.crt") -> Path:
    path = tmp_path / name
    path.write_text(PEM, encoding="utf-8")
    return path


def real_bundle() -> Path:
    """Ein gültiger PEM-Bundle (certifi) – für das Laden echter Kontexte."""
    certifi = pytest.importorskip("certifi")
    return Path(certifi.where())


# -- Prüf-Kontext -------------------------------------------------------------
def test_public_certificates_need_no_configuration(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ohne CA-Datei: httpx-Standard (certifi) → öffentliche CAs gelten."""
    monkeypatch.delenv("SMEMO_CA_BUNDLE", raising=False)
    monkeypatch.setitem(sys.modules, "truststore", None)  # „nicht installiert"
    assert verify_context(None) is True


def test_system_store_is_used_when_available(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SMEMO_CA_BUNDLE", raising=False)
    truststore = pytest.importorskip("truststore")
    context = verify_context(None)
    assert isinstance(context, ssl.SSLContext)
    assert isinstance(context, truststore.SSLContext)


def test_ca_bundle_file_is_used(tmp_path: Path) -> None:
    context = verify_context(real_bundle())
    assert isinstance(context, ssl.SSLContext)
    assert context.verify_mode == ssl.CERT_REQUIRED  # Prüfung bleibt aktiv
    assert context.get_ca_certs()


def test_missing_ca_bundle_is_reported(tmp_path: Path) -> None:
    with pytest.raises(SmemoApiError) as excinfo:
        verify_context(tmp_path / "fehlt.crt")
    assert "CA-Datei nicht gefunden" in str(excinfo.value)


def test_client_takes_ca_bundle_from_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bundle = real_bundle()
    monkeypatch.setenv("SMEMO_CA_BUNDLE", str(bundle))
    api = SmemoApiClient("https://smemo.local:8443", "token")
    try:
        assert api.ca_bundle == str(bundle)
        assert isinstance(api._verify, ssl.SSLContext)
    finally:
        api.close()


def test_client_verifies_without_bundle(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ohne eigene CA bleibt die Prüfung an (True oder System-Kontext)."""
    monkeypatch.delenv("SMEMO_CA_BUNDLE", raising=False)
    api = SmemoApiClient("https://smemo.example.org", "token")
    try:
        assert api._verify is True or isinstance(api._verify, ssl.SSLContext)
    finally:
        api.close()


# -- Fehlermeldungen ----------------------------------------------------------
def test_transport_errors_are_explained() -> None:
    unknown_ca = describe_transport_error(
        Exception(
            "[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: unable to get "
            "local issuer certificate (_ssl.c:1087)"
        )
    )
    assert "CA" in unknown_ca and "smemo-ca.crt" in unknown_ca

    mismatch = describe_transport_error(
        Exception(
            "certificate verify failed: Hostname mismatch, certificate is not valid for "
            "'smemo.local'. (_ssl.c:1087)"
        )
    )
    assert "Adresse" in mismatch

    expired = describe_transport_error(
        Exception("certificate verify failed: certificate has expired (_ssl.c:1087)")
    )
    assert "abgelaufen" in expired

    assert describe_transport_error(Exception("timed out")) == "timed out"


# -- Kombi-Bundle -------------------------------------------------------------
def test_bundle_keeps_public_roots_and_adds_ca(tmp_path: Path) -> None:
    bundle = build_bundle(write_ca(tmp_path), tmp_path / "ca-bundle.pem")
    text = bundle.read_text(encoding="utf-8")

    assert PEM.splitlines()[0] in text
    assert text.count("-----BEGIN CERTIFICATE-----") >= 1
    if certifi_bundle():
        assert text.count("-----BEGIN CERTIFICATE-----") > 1


def test_install_and_clear_ca(tmp_path: Path) -> None:
    ca = write_ca(tmp_path)
    config = tmp_path / "recorder.json"

    bundle, path = install_ca(ca, config, tmp_path / "bundle.pem")
    assert bundle.is_file()
    assert path == config
    saved = load_config(config)
    assert saved.ca_bundle == str(bundle)
    assert saved.url == ""  # nur der CA-Eintrag wird geschrieben

    clear_ca(config)
    assert load_config(config).ca_bundle == ""


def test_install_ca_rejects_files_without_certificate(tmp_path: Path) -> None:
    bogus = tmp_path / "kein-zertifikat.crt"
    bogus.write_text("nur text", encoding="utf-8")
    with pytest.raises(TrustError) as excinfo:
        install_ca(bogus, tmp_path / "recorder.json", tmp_path / "bundle.pem")
    assert "PEM" in str(excinfo.value)
