"""Shared fixtures, fake daemons and fake sysfs trees for offline tests."""

from __future__ import annotations

import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable

import pytest

from cnuas.config import Settings
from cnuas.service import CnuasService


class FakeSocketServer:
    """A tiny AF_UNIX JSON server that mimics cnuas-vswitchd / cnuaslink.

    Reads one request (JSON, optionally newline-terminated), dispatches it to a
    handler keyed by the ``cmd`` field, and writes ``json + "\\n"`` back.
    """

    def __init__(self, path: str, handlers: dict[str, Callable[[dict], dict]]):
        self.path = path
        self.handlers = handlers
        self._sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._sock.bind(path)
        self._sock.listen(8)
        self._sock.settimeout(0.5)
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._serve, daemon=True)

    def start(self) -> "FakeSocketServer":
        self._thread.start()
        return self

    def _serve(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _ = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with conn:
                try:
                    buf = b""
                    conn.settimeout(1.0)
                    while b"\n" not in buf:
                        chunk = conn.recv(8192)
                        if not chunk:
                            break
                        buf += chunk
                        # cnuaslink sends no newline; parse-attempt to stop early
                        try:
                            json.loads(buf.decode().strip())
                            break
                        except ValueError:
                            continue
                    req = json.loads(buf.decode().strip())
                    handler = self.handlers.get(req.get("cmd"))
                    if handler is None:
                        resp: dict[str, Any] = {
                            "status": "error",
                            "message": "Unknown command",
                        }
                    else:
                        resp = handler(req)
                    conn.sendall((json.dumps(resp) + "\n").encode())
                except Exception as exc:  # noqa: BLE001 - test server
                    try:
                        conn.sendall(
                            (json.dumps({"status": "error", "message": str(exc)}) + "\n").encode()
                        )
                    except OSError:
                        pass

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=2)
        try:
            self._sock.close()
        finally:
            Path(self.path).unlink(missing_ok=True)


def _switch_handlers() -> dict[str, Callable[[dict], dict]]:
    ports = [
        {
            "port": i,
            "role": "FABRIC",
            "link_state": "UP" if i < 2 else "DOWN",
            "mode": "AUTO",
            "mac": f"02:00:00:00:00:0{i}",
        }
        for i in range(4)
    ]

    def port_status(req: dict) -> dict:
        if "port" in req:
            p = next((x for x in ports if x["port"] == req["port"]), None)
            if p is None:
                return {"status": "error", "message": "no such port"}
            return {"status": "ok", **p}
        return {"status": "ok", "ports": ports}

    return {
        "port_status": port_status,
        "set_port_mode": lambda r: {"status": "ok", "port": r["port"], "mode": r["mode"]},
        "set_link_state": lambda r: {"status": "ok", "port": r["port"], "enabled": r["enabled"]},
        "set_pfc": lambda r: {"status": "ok"},
        "set_ecn": lambda r: {"status": "ok"},
        "set_ets": lambda r: {"status": "ok"},
        "fdb_add": lambda r: {"status": "ok"},
        "fdb_del": lambda r: {"status": "ok"},
        "fdb_dump": lambda r: {"status": "ok", "entries": []},
        "lft_add": lambda r: {"status": "ok"},
        "lft_del": lambda r: {"status": "ok"},
        "lft_dump": lambda r: {"status": "ok", "entries": []},
        "sm_enable": lambda r: {"status": "ok", "enabled": True},
        "sm_disable": lambda r: {"status": "ok", "enabled": False},
        "sm_trigger": lambda r: {"status": "ok"},
        "sm_status": lambda r: {"status": "ok", "enabled": True, "state": "MASTER"},
        "telemetry_dump": lambda r: {"status": "ok", "counters": {}},
        "telemetry_clear": lambda r: {"status": "ok"},
    }


def _cnuaslink_handlers() -> dict[str, Callable[[dict], dict]]:
    return {
        "port_status": lambda r: {"status": "ok", "ports": [{"port": 0, "link_up": True}]},
        "gpu_fdb_dump": lambda r: {"status": "ok", "entries": []},
        "telemetry_dump": lambda r: {"status": "ok", "counters": {}},
        "telemetry_clear": lambda r: {"status": "ok"},
        "set_link_state": lambda r: {"status": "ok", "port": r["port"], "enabled": r["enabled"]},
        "version": lambda r: {"status": "ok", "version": "v1", "protocol": 1},
    }


@pytest.fixture
def fake_env(tmp_path: Path):
    """Provide a Settings pointing at fake daemons and fake sysfs trees."""
    switch_sock = str(tmp_path / "switch.sock")
    cnuaslink_sock = str(tmp_path / "cnuaslink.sock")

    # Fake CnuasGPU sysfs: cnuasgpu0 with attributes.
    gpu_root = tmp_path / "cnuasgpu"
    (gpu_root / "cnuasgpu0").mkdir(parents=True)
    (gpu_root / "cnuasgpu0" / "devmem_used").write_text("1048576\n")
    (gpu_root / "cnuasgpu0" / "link_up").write_text("1\n")
    (gpu_root / "cnuasgpu0" / "link_rx_ready").write_text("1\n")

    # Fake RDMA sysfs: cnuas0 with one port.
    nic_root = tmp_path / "infiniband"
    port_dir = nic_root / "cnuas0" / "ports" / "1"
    port_dir.mkdir(parents=True)
    (nic_root / "cnuas0" / "node_guid").write_text("0248:4341:4900:0001\n")
    (port_dir / "state").write_text("4: ACTIVE\n")
    (port_dir / "link_layer").write_text("InfiniBand\n")

    # Fake VM state.
    vms_dir = tmp_path / "vms"
    (vms_dir / "vm-a").mkdir(parents=True)
    (vms_dir / "vm-a" / "state.json").write_text(
        json.dumps(
            {
                "name": "vm-a",
                "ssh_port": 2222,
                "fabric_socket": "/run/cnuas/port_0.sock",
                "gpu_ids": [1],
                "pid": None,
                "engine": "qemu_direct",
            }
        )
    )

    settings = Settings(
        switch_socket=switch_sock,
        cnuaslink_socket=cnuaslink_sock,
        gpu_sysfs_root=str(gpu_root),
        gpu_dev_dir=str(tmp_path / "dev-empty"),  # no /dev/cnuasgpuN -> sysfs source
        nic_sysfs_root=str(nic_root),
        vms_dir=str(vms_dir),
        timeout=2.0,
    )
    return settings


@pytest.fixture
def switch_server(fake_env):
    server = FakeSocketServer(fake_env.switch_socket, _switch_handlers()).start()
    yield server
    server.stop()


@pytest.fixture
def cnuaslink_server(fake_env):
    server = FakeSocketServer(fake_env.cnuaslink_socket, _cnuaslink_handlers()).start()
    yield server
    server.stop()


@pytest.fixture
def service(fake_env, switch_server, cnuaslink_server):
    return CnuasService(fake_env)


class FakeRedfish:
    """A minimal Redfish server standing in for a sled BMC.

    Serves ``PowerState`` and accepts ``ComputerSystem.Reset``, recording every
    reset it was asked for so a test can assert what the control plane sent
    rather than what it claims to have sent.
    """

    def __init__(self) -> None:
        self.power_state = "Off"
        self.resets: list[dict[str, Any]] = []
        self.authorizations: list[str] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: Any) -> None:  # keep pytest output clean
                pass

            def _send(self, code: int, body: dict[str, Any] | None = None) -> None:
                raw = json.dumps(body or {}).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
                outer.authorizations.append(self.headers.get("Authorization", ""))
                if self.path == "/redfish/v1/Systems/system":
                    self._send(200, {"PowerState": outer.power_state})
                else:
                    self._send(404, {"error": "no such resource"})

            def do_POST(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
                outer.authorizations.append(self.headers.get("Authorization", ""))
                length = int(self.headers.get("Content-Length", "0"))
                payload = json.loads(self.rfile.read(length) or b"{}")
                if self.path.endswith("Actions/ComputerSystem.Reset"):
                    outer.resets.append(payload)
                    reset = payload.get("ResetType")
                    if reset == "On":
                        outer.power_state = "On"
                    elif reset in ("ForceOff", "GracefulShutdown"):
                        outer.power_state = "Off"
                    self._send(204)
                else:
                    self._send(404, {"error": "no such action"})

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        host, port = self._server.server_address[:2]
        return f"http://{host}:{port}"

    def start(self) -> "FakeRedfish":
        self._thread.start()
        return self

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()


@pytest.fixture
def redfish_server():
    server = FakeRedfish().start()
    yield server
    server.stop()


@pytest.fixture
def sled_env(fake_env, redfish_server):
    """fake_env, but with vm-a managed by the fake sled BMC."""
    fake_env.sled_bmcs = {"vm-a": redfish_server.url}
    return fake_env
