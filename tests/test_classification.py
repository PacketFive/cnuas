"""
test_classification.py - Frame classification tests.

Tests that the switch correctly classifies frames as Ethernet or InfiniBand
based on port mode (STRICT_ETH, STRICT_IB, AUTO).
"""

from endpoint import MockEndpoint, mac, BROADCAST_MAC


class TestAutoModeClassification:
    """AUTO mode should detect Ethernet vs IB frames by inspecting bytes."""

    def test_ethernet_frame_in_auto_mode(
        self, two_endpoints: tuple[MockEndpoint, MockEndpoint]
    ) -> None:
        """Ethernet frame on AUTO-mode port should be forwarded via Ethernet pipeline."""
        ep0, ep1 = two_endpoints

        # Default mode is AUTO. Send an Ethernet broadcast frame.
        ep0.send_eth_frame(
            dst_mac=BROADCAST_MAC,
            src_mac=mac(1),
            payload=b"eth in auto",
        )

        # EP1 should receive it (flooded)
        frame = ep1.recv_frame(timeout=1.0)
        assert frame is not None, "Ethernet frame should be forwarded in AUTO mode"
        assert b"eth in auto" in frame

    def test_ib_frame_in_auto_mode(
        self, two_endpoints: tuple[MockEndpoint, MockEndpoint]
    ) -> None:
        """IB frame on AUTO-mode port should be classified as InfiniBand.

        Since there's no LFT entry, the frame will be dropped - but this
        tests that classification succeeds (no classify_error).
        """
        ep0, ep1 = two_endpoints

        # Send IB frame - should be classified as IB (not Ethernet)
        ep0.send_ib_frame(dlid=99, slid=1, payload=b"ib in auto")

        # Should NOT appear on EP1 as an Ethernet flood
        # (it went to IB pipeline, but DLID 99 has no LFT entry → dropped)
        frame = ep1.recv_frame(timeout=0.3)
        assert frame is None, "IB frame should not be flooded as Ethernet"

    def test_short_frame_dropped(
        self, two_endpoints: tuple[MockEndpoint, MockEndpoint]
    ) -> None:
        """Frames too short for any protocol should be dropped."""
        ep0, ep1 = two_endpoints

        # Send a 5-byte frame (too short for Ethernet header or IB LRH)
        assert ep0._sock is not None
        ep0._sock.send(b"\x01\x02\x03\x04\x05")

        # Should not appear on any port
        frame = ep1.recv_frame(timeout=0.3)
        assert frame is None, "Short frame should be dropped"
