"""
test_ib_forwarding.py - InfiniBand LID routing tests.

Tests that the switch correctly routes IB frames based on DLID
using the LID Forwarding Table, and drops frames with unknown DLIDs.
"""

import json
import socket
import time

from endpoint import MockEndpoint, mac


class TestIBForwarding:
    """InfiniBand LRH-based forwarding via LFT."""

    def _mgmt_cmd(self, tmp_path, cmd: dict) -> dict:
        """Send a JSON command to the management socket and return the response.

        Note: Management command handling is not yet implemented in the switch.
        For now, we use the LFT add API once it's wired up. Until then,
        IB forwarding tests that require LFT entries will be skipped
        or use a workaround.
        """
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.connect(str(tmp_path / "mgmt.sock"))
        sock.sendall((json.dumps(cmd) + "\n").encode())
        sock.settimeout(2.0)
        data = sock.recv(4096)
        sock.close()
        return json.loads(data.decode())

    def test_ib_frame_dropped_without_lft_entry(
        self, two_endpoints: tuple[MockEndpoint, MockEndpoint]
    ) -> None:
        """IB frame with unknown DLID should be dropped (no LFT entry)."""
        ep0, ep1 = two_endpoints

        # Send IB frame from EP0 with DLID=42 (no LFT entry exists)
        ep0.send_ib_frame(dlid=42, slid=1, payload=b"ib test")

        # EP1 should NOT receive anything (frame dropped)
        frame = ep1.recv_frame(timeout=0.5)
        assert frame is None, "IB frame with unknown DLID should be dropped"

    def test_ib_frame_structure(self) -> None:
        """Verify the IB frame builder produces correct LRH bytes."""
        frame = MockEndpoint.build_ib_frame(
            dlid=100, slid=1, payload=b"test"
        )

        # LRH is 8 bytes
        assert len(frame) == 8 + 4  # LRH + payload

        # Byte 0: version=0, vl=0 → 0x00
        assert frame[0] == 0x00

        # Byte 1: lver=0, sl=0 → 0x00
        assert frame[1] == 0x00

        # Bytes 2-3: DLID=100 (big-endian)
        import struct
        dlid = struct.unpack("!H", frame[2:4])[0]
        assert dlid == 100

        # Bytes 6-7: SLID=1 (big-endian)
        slid = struct.unpack("!H", frame[6:8])[0]
        assert slid == 1

        # Payload follows LRH
        assert frame[8:] == b"test"
