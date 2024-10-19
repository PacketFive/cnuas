"""Unit tests for the QMP client and the QMP-backed GPIO.

A real UNIX socket with a threaded stub monitor is used rather than a mocked
socket: the parts worth testing are the greeting, the capability handshake,
event skipping and error mapping, all of which are protocol behaviour.
"""

from __future__ import annotations

import json
import socket
import threading
from pathlib import Path

import pytest

from cnuas_tools.sledbmc.gpio import QmpGpio
from cnuas_tools.sledbmc.qmp import QmpClient, QmpError


class StubMonitor:
    """A minimal QMP server holding a dict of QOM properties."""

    def __init__(self, path: Path, *, events_before_reply: int = 0) -> None:
        self.path = path
        self.props: dict[str, object] = {"gpioE0": True, "gpioE2": False}
        self.events_before_reply = events_before_reply
        self.requests: list[dict] = []
        self._sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._sock.bind(str(path))
        self._sock.listen(1)
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self) -> None:
        try:
            conn, _ = self._sock.accept()
        except OSError:
            return
        with conn, conn.makefile("rw", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps({"QMP": {"version": {}, "capabilities": []}}) + "\n")
            f.flush()
            for line in f:
                if not line.strip():
                    continue
                req = json.loads(line)
                self.requests.append(req)
                for _ in range(self.events_before_reply):
                    f.write(json.dumps({"event": "STOP", "timestamp": {}}) + "\n")
                f.write(json.dumps(self._reply(req)) + "\n")
                f.flush()

    def _reply(self, req: dict) -> dict:
        cmd = req.get("execute")
        args = req.get("arguments", {})
        if cmd == "qmp_capabilities":
            return {"return": {}}
        if cmd == "qom-get":
            name = args.get("property")
            if name not in self.props:
                return {"error": {"class": "GenericError", "desc": f"no {name}"}}
            return {"return": self.props[name]}
        if cmd == "qom-set":
            self.props[args["property"]] = args["value"]
            return {"return": {}}
        return {"error": {"class": "CommandNotFound", "desc": cmd}}

    def close(self) -> None:
        self._sock.close()


@pytest.fixture()
def monitor(tmp_path: Path):
    m = StubMonitor(tmp_path / "qmp.sock")
    yield m
    m.close()


def test_client_handshakes_and_reads(monitor: StubMonitor) -> None:
    with QmpClient(monitor.path) as c:
        assert c.qom_get("/machine/soc/gpio", "gpioE0") is True
    assert monitor.requests[0]["execute"] == "qmp_capabilities"


def test_client_writes(monitor: StubMonitor) -> None:
    with QmpClient(monitor.path) as c:
        c.qom_set("/machine/soc/gpio", "gpioE2", True)
    assert monitor.props["gpioE2"] is True


def test_client_skips_events(tmp_path: Path) -> None:
    m = StubMonitor(tmp_path / "noisy.sock", events_before_reply=3)
    try:
        with QmpClient(m.path) as c:
            assert c.qom_get("/machine/soc/gpio", "gpioE0") is True
    finally:
        m.close()


def test_client_maps_errors(monitor: StubMonitor) -> None:
    with QmpClient(monitor.path) as c:
        with pytest.raises(QmpError, match="no gpioZZ0"):
            c.qom_get("/machine/soc/gpio", "gpioZZ0")


def test_client_reports_a_missing_socket(tmp_path: Path) -> None:
    with pytest.raises(QmpError, match="cannot connect"):
        QmpClient(tmp_path / "absent.sock").connect()


def test_client_rejects_use_before_connect(tmp_path: Path) -> None:
    with pytest.raises(QmpError, match="not connected"):
        QmpClient(tmp_path / "absent.sock").execute("qom-get")


def test_gpio_round_trip(monitor: StubMonitor) -> None:
    gpio = QmpGpio(monitor.path)
    try:
        assert gpio.get("gpioE0") is True
        gpio.set("gpioE0", False)
        assert gpio.get("gpioE0") is False
    finally:
        gpio.close()


def test_gpio_drops_the_connection_on_error(monitor: StubMonitor) -> None:
    gpio = QmpGpio(monitor.path)
    try:
        with pytest.raises(QmpError):
            gpio.get("gpioZZ0")
        assert gpio._client is None
    finally:
        gpio.close()
