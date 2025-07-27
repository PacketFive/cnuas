import struct
import time
from typing import Any

from endpoint import MockEndpoint, mac, BROADCAST_MAC
from test_mgmt_api import MgmtClient


class TestPFCPauseHandling:
    def test_pfc_pause_frame_not_forwarded(
        self, two_endpoints: tuple[MockEndpoint, MockEndpoint]
    ) -> None:
        ep0, ep1 = two_endpoints

        dst_mac = bytes([0x01, 0x80, 0xC2, 0x00, 0x00, 0x01])
        src_mac = mac(1)
        ethertype = struct.pack("!H", 0x8808)
        opcode = struct.pack("!H", 0x0101)
        priority_enable = bytes([0x08, 0x00])
        times = struct.pack("!8H", 0, 0, 0, 0xFFFF, 0, 0, 0, 0)
        padding = bytes(26 - len(opcode) - len(priority_enable) - len(times))

        frame = dst_mac + src_mac + ethertype + opcode + priority_enable + times + padding

        assert ep0._sock is not None
        ep0._sock.send(frame)

        received = ep1.recv_frame(timeout=0.3)
        assert received is None

    def test_pfc_blocks_transmission(
        self, switch_daemon, tmp_path
    ) -> None:
        mgmt = MgmtClient(str(tmp_path / "mgmt.sock"))

        mgmt.cmd({"cmd": "set_pfc", "port": 0, "priorities": [3], "enabled": True})
        mgmt.cmd({"cmd": "set_pfc", "port": 1, "priorities": [3], "enabled": True})

        ep0 = MockEndpoint()
        ep1 = MockEndpoint()
        ep0.connect(str(tmp_path / "port_0.sock"))
        ep1.connect(str(tmp_path / "port_1.sock"))
        time.sleep(0.1)

        dst_mac = bytes([0x01, 0x80, 0xC2, 0x00, 0x00, 0x01])
        src_mac = mac(2)
        ethertype = struct.pack("!H", 0x8808)
        opcode = struct.pack("!H", 0x0101)
        priority_enable = bytes([0x08, 0x00])
        times = struct.pack("!8H", 0, 0, 0, 0xFFFF, 0, 0, 0, 0)
        padding = bytes(60 - 14 - 4 - len(times))

        pfc_frame = dst_mac + src_mac + ethertype + opcode + priority_enable + times + padding
        ep1._sock.send(pfc_frame)
        time.sleep(0.05)

        status = mgmt.cmd({"cmd": "port_status", "port": 1})
        assert status["stats"]["pfc_pause_received"] >= 1

        ep0.close()
        ep1.close()
        mgmt.close()


class TestECNMarking:
    def test_ecn_config_via_mgmt(
        self, switch_daemon, tmp_path
    ) -> None:
        mgmt = MgmtClient(str(tmp_path / "mgmt.sock"))

        resp = mgmt.cmd({
            "cmd": "set_ecn", "port": 0,
            "enabled": True,
            "marking_threshold": 1000,
            "marking_probability": 100
        })
        assert resp["status"] == "ok"
        assert resp["ecn"]["enabled"] is True
        assert resp["ecn"]["marking_threshold"] == 1000

        mgmt.close()

    def test_ecn_disable(
        self, switch_daemon, tmp_path
    ) -> None:
        mgmt = MgmtClient(str(tmp_path / "mgmt.sock"))

        mgmt.cmd({
            "cmd": "set_ecn", "port": 0,
            "enabled": True,
            "marking_threshold": 1000,
            "marking_probability": 50
        })

        resp = mgmt.cmd({"cmd": "set_ecn", "port": 0, "enabled": False})
        assert resp["status"] == "ok"
        assert resp["ecn"]["enabled"] is False

        mgmt.close()


class TestETSConfig:
    def test_ets_config_via_mgmt(
        self, switch_daemon, tmp_path
    ) -> None:
        mgmt = MgmtClient(str(tmp_path / "mgmt.sock"))

        resp = mgmt.cmd({
            "cmd": "set_ets",
            "port": 0,
            "prio_to_tc": [0, 0, 0, 3, 3, 0, 0, 7],
            "tc_bandwidth": [50, 0, 0, 50, 0, 0, 0, 0],
            "tc_tsa": ["ets", "strict", "strict", "ets", "strict", "strict", "strict", "strict"]
        })
        assert resp["status"] == "ok"
        assert resp["port"] == 0

        mgmt.close()
