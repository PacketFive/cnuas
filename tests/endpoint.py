"""
endpoint.py - Mock endpoint for testing the Cnuas Virtual Switch.

Connects to a switch port via UNIX SOCK_SEQPACKET socket and provides
helpers to craft and send raw Ethernet and InfiniBand frames.
"""

import socket
import struct
import time
from typing import Optional


class MockEndpoint:
    """Simulates a virtual NIC connected to a switch port."""

    def __init__(self) -> None:
        self._sock: Optional[socket.socket] = None
        self._path: str = ""

    def connect(self, sock_path: str, timeout: float = 5.0) -> None:
        """Connect to a switch port's UNIX SOCK_SEQPACKET socket."""
        self._path = sock_path

        # Wait for socket file to appear
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                self._sock = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
                self._sock.settimeout(timeout)
                self._sock.connect(sock_path)
                return
            except (FileNotFoundError, ConnectionRefusedError):
                if self._sock:
                    self._sock.close()
                    self._sock = None
                time.sleep(0.05)

        raise ConnectionError(f"Could not connect to {sock_path} within {timeout}s")

    def close(self) -> None:
        """Disconnect from the switch port."""
        if self._sock:
            self._sock.close()
            self._sock = None

    # -----------------------------------------------------------------------
    # Ethernet frame helpers
    # -----------------------------------------------------------------------

    @staticmethod
    def build_eth_frame(
        dst_mac: bytes,
        src_mac: bytes,
        payload: bytes,
        ethertype: int = 0x0800,
        vlan_id: Optional[int] = None,
        pcp: int = 0,
    ) -> bytes:
        """Build a raw Ethernet frame.

        Args:
            dst_mac: 6-byte destination MAC address.
            src_mac: 6-byte source MAC address.
            payload: Frame payload bytes.
            ethertype: EtherType value (default: 0x0800 IPv4).
            vlan_id: Optional VLAN ID (inserts 802.1Q tag).
            pcp: Priority Code Point (0-7, used if vlan_id is set).

        Returns:
            Raw frame bytes.
        """
        frame = dst_mac + src_mac

        if vlan_id is not None:
            # 802.1Q tag: TPID (0x8100) + TCI (PCP:3 | DEI:1 | VID:12)
            tci = ((pcp & 0x07) << 13) | (vlan_id & 0x0FFF)
            frame += struct.pack("!HH", 0x8100, tci)

        frame += struct.pack("!H", ethertype)
        frame += payload
        return frame

    def send_eth_frame(
        self,
        dst_mac: bytes,
        src_mac: bytes,
        payload: bytes,
        ethertype: int = 0x0800,
        vlan_id: Optional[int] = None,
        pcp: int = 0,
    ) -> None:
        """Build and send an Ethernet frame."""
        frame = self.build_eth_frame(dst_mac, src_mac, payload, ethertype, vlan_id, pcp)
        assert self._sock is not None, "Not connected"
        self._sock.send(frame)

    # -----------------------------------------------------------------------
    # InfiniBand frame helpers
    # -----------------------------------------------------------------------

    @staticmethod
    def build_ib_frame(
        dlid: int,
        slid: int,
        payload: bytes,
        vl: int = 0,
        sl: int = 0,
    ) -> bytes:
        """Build a raw InfiniBand frame with an LRH header.

        Args:
            dlid: Destination Local Identifier (16-bit).
            slid: Source Local Identifier (16-bit).
            payload: Frame payload bytes.
            vl: Virtual Lane (0-15).
            sl: Service Level (0-15).

        Returns:
            Raw frame bytes (LRH + payload).
        """
        # LRH: 8 bytes
        #   byte 0: [Version:4=0][VL:4]
        #   byte 1: [LVer:4=0][SL:4]
        #   bytes 2-3: DLID (big-endian)
        #   bytes 4-5: PktLen in 4-byte words (includes LRH + payload)
        #   bytes 6-7: SLID (big-endian)

        ver_vl = (0x00 << 4) | (vl & 0x0F)     # Version=0, VL
        lver_sl = (0x00 << 4) | (sl & 0x0F)    # LVer=0, SL

        total_len = 8 + len(payload)
        # Pad to 4-byte boundary for pktlen calculation
        pktlen_words = (total_len + 3) // 4

        lrh = struct.pack("!BBHHH",
                          ver_vl,
                          lver_sl,
                          dlid & 0xFFFF,
                          pktlen_words & 0x07FF,
                          slid & 0xFFFF)

        return lrh + payload

    def send_ib_frame(
        self,
        dlid: int,
        slid: int,
        payload: bytes,
        vl: int = 0,
        sl: int = 0,
    ) -> None:
        """Build and send an InfiniBand frame."""
        frame = self.build_ib_frame(dlid, slid, payload, vl, sl)
        assert self._sock is not None, "Not connected"
        self._sock.send(frame)

    # -----------------------------------------------------------------------
    # Receive
    # -----------------------------------------------------------------------

    def recv_frame(self, timeout: float = 1.0) -> Optional[bytes]:
        """Receive a frame from the switch.

        Returns:
            Raw frame bytes, or None on timeout.
        """
        assert self._sock is not None, "Not connected"
        self._sock.settimeout(timeout)
        try:
            data = self._sock.recv(9216)
            return data if data else None
        except socket.timeout:
            return None

    def recv_frame_nowait(self) -> Optional[bytes]:
        """Non-blocking receive. Returns None if no data available."""
        return self.recv_frame(timeout=0.01)

    def drain(self, timeout: float = 0.1) -> list[bytes]:
        """Receive all pending frames (drains the socket)."""
        frames: list[bytes] = []
        while True:
            frame = self.recv_frame(timeout=timeout)
            if frame is None:
                break
            frames.append(frame)
        return frames


# ---------------------------------------------------------------------------
# Convenience MAC address helpers
# ---------------------------------------------------------------------------

def mac(last_byte: int) -> bytes:
    """Generate a locally-administered MAC: 02:00:00:00:00:XX."""
    return bytes([0x02, 0x00, 0x00, 0x00, 0x00, last_byte])


BROADCAST_MAC = bytes([0xFF] * 6)
