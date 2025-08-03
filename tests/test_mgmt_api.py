import json
import socket
import time
from pathlib import Path
from typing import Any

import pytest


class MgmtClient:
    def __init__(self, sock_path: str) -> None:
        self._sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._sock.settimeout(5.0)

        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            try:
                self._sock.connect(sock_path)
                return
            except (FileNotFoundError, ConnectionRefusedError):
                time.sleep(0.05)
        raise ConnectionError(f"Cannot connect to {sock_path}")

    def cmd(self, command: dict[str, Any]) -> dict[str, Any]:
        payload = json.dumps(command) + "\n"
        self._sock.sendall(payload.encode())
        data = b""
        while b"\n" not in data:
            chunk = self._sock.recv(4096)
            if not chunk:
                break
            data += chunk
        return json.loads(data.decode().strip())

    def close(self) -> None:
        self._sock.close()


@pytest.fixture()
def mgmt(switch_daemon, tmp_path: Path) -> MgmtClient:
    client = MgmtClient(str(tmp_path / "mgmt.sock"))
    yield client
    client.close()


class TestPortStatus:
    def test_all_ports(self, mgmt: MgmtClient) -> None:
        resp = mgmt.cmd({"cmd": "port_status"})
        assert resp["status"] == "ok"
        assert len(resp["ports"]) == 10
        assert resp["ports"][0]["role"] == "FABRIC"
        assert resp["ports"][8]["role"] == "UPLINK"
        assert resp["ports"][9]["role"] == "CONSOLE"

    def test_single_port(self, mgmt: MgmtClient) -> None:
        resp = mgmt.cmd({"cmd": "port_status", "port": 0})
        assert resp["status"] == "ok"
        assert resp["port"] == 0
        assert resp["role"] == "FABRIC"
        assert resp["mode"] == "AUTO"
        assert "stats" in resp

    def test_invalid_port(self, mgmt: MgmtClient) -> None:
        resp = mgmt.cmd({"cmd": "port_status", "port": 99})
        assert resp["status"] == "error"


class TestSetPortMode:
    def test_set_strict_eth(self, mgmt: MgmtClient) -> None:
        resp = mgmt.cmd({"cmd": "set_port_mode", "port": 0, "mode": "STRICT_ETH"})
        assert resp["status"] == "ok"
        assert resp["mode"] == "STRICT_ETH"

        status = mgmt.cmd({"cmd": "port_status", "port": 0})
        assert status["mode"] == "STRICT_ETH"

    def test_set_strict_ib(self, mgmt: MgmtClient) -> None:
        resp = mgmt.cmd({"cmd": "set_port_mode", "port": 1, "mode": "STRICT_IB"})
        assert resp["status"] == "ok"
        assert resp["mode"] == "STRICT_IB"

    def test_reject_uplink_mode_change(self, mgmt: MgmtClient) -> None:
        resp = mgmt.cmd({"cmd": "set_port_mode", "port": 8, "mode": "STRICT_IB"})
        assert resp["status"] == "error"


class TestSetLinkState:
    def test_set_link_down(self, mgmt: MgmtClient) -> None:
        resp = mgmt.cmd({"cmd": "set_link_state", "port": 0, "state": "DOWN"})
        assert resp["status"] == "ok"
        assert resp["link_state"] == "DOWN"

    def test_set_link_up(self, mgmt: MgmtClient) -> None:
        mgmt.cmd({"cmd": "set_link_state", "port": 0, "state": "DOWN"})
        resp = mgmt.cmd({"cmd": "set_link_state", "port": 0, "state": "UP"})
        assert resp["status"] == "ok"
        assert resp["link_state"] == "UP"


class TestPFC:
    def test_enable_pfc(self, mgmt: MgmtClient) -> None:
        resp = mgmt.cmd({"cmd": "set_pfc", "port": 0, "priorities": [3, 4], "enabled": True})
        assert resp["status"] == "ok"
        assert resp["pfc_enabled"][3] is True
        assert resp["pfc_enabled"][4] is True
        assert resp["pfc_enabled"][0] is False

    def test_pfc_rejected_on_uplink(self, mgmt: MgmtClient) -> None:
        resp = mgmt.cmd({"cmd": "set_pfc", "port": 8, "priorities": [3], "enabled": True})
        assert resp["status"] == "error"


class TestECN:
    def test_enable_ecn(self, mgmt: MgmtClient) -> None:
        resp = mgmt.cmd({
            "cmd": "set_ecn", "port": 0,
            "enabled": True,
            "marking_threshold": 32768,
            "marking_probability": 10
        })
        assert resp["status"] == "ok"
        assert resp["ecn"]["enabled"] is True
        assert resp["ecn"]["marking_threshold"] == 32768
        assert resp["ecn"]["marking_probability"] == 10


class TestFDB:
    def test_add_and_dump(self, mgmt: MgmtClient) -> None:
        resp = mgmt.cmd({
            "cmd": "fdb_add",
            "mac": "02:00:00:00:00:01",
            "vlan": 100,
            "port": 0
        })
        assert resp["status"] == "ok"
        assert resp["type"] == "static"

        dump = mgmt.cmd({"cmd": "fdb_dump"})
        assert dump["status"] == "ok"
        assert dump["count"] >= 1
        macs = [e["mac"] for e in dump["entries"]]
        assert "02:00:00:00:00:01" in macs

    def test_add_and_delete(self, mgmt: MgmtClient) -> None:
        mgmt.cmd({"cmd": "fdb_add", "mac": "02:00:00:00:00:99", "vlan": 0, "port": 1})
        resp = mgmt.cmd({"cmd": "fdb_del", "mac": "02:00:00:00:00:99", "vlan": 0})
        assert resp["status"] == "ok"
        assert resp["deleted"] is True

    def test_delete_nonexistent(self, mgmt: MgmtClient) -> None:
        resp = mgmt.cmd({"cmd": "fdb_del", "mac": "ff:ff:ff:ff:ff:ff", "vlan": 0})
        assert resp["status"] == "error"


class TestLFT:
    def test_add_and_dump(self, mgmt: MgmtClient) -> None:
        resp = mgmt.cmd({"cmd": "lft_add", "dlid": 42, "port": 2})
        assert resp["status"] == "ok"
        assert resp["dlid"] == 42

        dump = mgmt.cmd({"cmd": "lft_dump"})
        assert dump["status"] == "ok"
        assert dump["count"] >= 1
        dlids = [e["dlid"] for e in dump["entries"]]
        assert 42 in dlids

    def test_delete(self, mgmt: MgmtClient) -> None:
        mgmt.cmd({"cmd": "lft_add", "dlid": 99, "port": 3})
        resp = mgmt.cmd({"cmd": "lft_del", "dlid": 99})
        assert resp["status"] == "ok"
        assert resp["deleted"] is True


class TestTelemetry:
    def test_dump(self, mgmt: MgmtClient) -> None:
        resp = mgmt.cmd({"cmd": "telemetry_dump"})
        assert resp["status"] == "ok"
        assert len(resp["ports"]) == 10
        assert "fdb_entries" in resp
        assert "lft_entries" in resp

    def test_clear(self, mgmt: MgmtClient) -> None:
        resp = mgmt.cmd({"cmd": "telemetry_clear"})
        assert resp["status"] == "ok"
        assert resp["cleared"] is True


class TestErrorHandling:
    def test_invalid_json(self, mgmt: MgmtClient) -> None:
        mgmt._sock.sendall(b"not json\n")
        data = mgmt._sock.recv(4096)
        resp = json.loads(data.decode().strip())
        assert resp["status"] == "error"

    def test_unknown_command(self, mgmt: MgmtClient) -> None:
        resp = mgmt.cmd({"cmd": "nonexistent_command"})
        assert resp["status"] == "error"

    def test_missing_cmd_field(self, mgmt: MgmtClient) -> None:
        resp = mgmt.cmd({"foo": "bar"})
        assert resp["status"] == "error"
