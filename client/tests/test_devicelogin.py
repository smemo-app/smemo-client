"""Tests für die Geräte-Anmeldung des Clients (Runner ohne Tk)."""

from __future__ import annotations

import queue
import sys
import time
from pathlib import Path
from typing import ClassVar

CLIENT_ROOT = Path(__file__).resolve().parents[1]
if str(CLIENT_ROOT) not in sys.path:
    sys.path.insert(0, str(CLIENT_ROOT))

from smemo_client.api import SmemoApiError  # noqa: E402
from smemo_client.devicelogin import DeviceLoginRunner  # noqa: E402
from smemo_client.settings import RecorderConfig  # noqa: E402

START_INFO = {
    "device_code": "dc-123",
    "user_code": "ABCD-EFGH",
    "verification_uri": "http://server:8080/device",
    "verification_uri_complete": "http://server:8080/device?code=ABCD-EFGH",
    "expires_in": 600,
    "interval": 1,
}


class FakeDeviceApi:
    """Ersatz für ``SmemoApiClient`` ohne Netzwerk."""

    start_error: ClassVar[str] = ""
    poll_results: ClassVar[list[dict]] = []

    def __init__(self, url: str, *, timeout: float = 0.0, ca_bundle: str = "", **_: object) -> None:
        self.url = url
        self.timeout = timeout
        self.ca_bundle = ca_bundle
        self.closed = False

    def device_start(self, client_name: str = "") -> dict:
        if FakeDeviceApi.start_error:
            raise SmemoApiError(FakeDeviceApi.start_error)
        return dict(START_INFO)

    def device_poll(self, device_code: str) -> dict:
        assert device_code == "dc-123"
        if not FakeDeviceApi.poll_results:
            return {"status": "expired"}
        return FakeDeviceApi.poll_results.pop(0)

    def close(self) -> None:
        self.closed = True


def _collect(runner: DeviceLoginRunner, count: int, timeout: float = 6.0) -> list[tuple[str, object]]:
    events: list[tuple[str, object]] = []
    deadline = time.time() + timeout
    while time.time() < deadline and len(events) < count:
        try:
            events.append(runner.events.get(timeout=0.2))
        except queue.Empty:
            pass
    runner.stop()
    return events


def test_runner_reports_approved() -> None:
    FakeDeviceApi.start_error = ""
    FakeDeviceApi.poll_results = [
        {"status": "pending"},
        {"status": "approved", "token": "sid-1", "user": {"username": "anna"}},
    ]
    runner = DeviceLoginRunner(RecorderConfig(url="http://server:8080"), api_factory=FakeDeviceApi)
    runner.start()
    events = _collect(runner, 3)

    kinds = [kind for kind, _payload in events]
    assert kinds[0] == "started"
    assert kinds[-1] == "approved"
    assert events[0][1].user_code == "ABCD-EFGH"
    _user, token = events[-1][1]
    assert token == "sid-1"


def test_runner_reports_denied() -> None:
    FakeDeviceApi.start_error = ""
    FakeDeviceApi.poll_results = [{"status": "denied"}]
    runner = DeviceLoginRunner(RecorderConfig(url="http://server:8080"), api_factory=FakeDeviceApi)
    runner.start()
    events = _collect(runner, 2)
    assert [kind for kind, _ in events] == ["started", "denied"]


def test_runner_reports_expired() -> None:
    FakeDeviceApi.start_error = ""
    FakeDeviceApi.poll_results = [{"status": "expired"}]
    runner = DeviceLoginRunner(RecorderConfig(url="http://server:8080"), api_factory=FakeDeviceApi)
    runner.start()
    events = _collect(runner, 2)
    assert [kind for kind, _ in events] == ["started", "expired"]


def test_runner_reports_start_error() -> None:
    FakeDeviceApi.start_error = "Backend nicht erreichbar"
    FakeDeviceApi.poll_results = []
    runner = DeviceLoginRunner(RecorderConfig(url="http://server:8080"), api_factory=FakeDeviceApi)
    runner.start()
    events = _collect(runner, 1)
    assert events[0][0] == "error"
    assert "nicht erreichbar" in str(events[0][1])
