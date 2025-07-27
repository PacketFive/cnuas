"""
test_eth_forwarding.py - Ethernet L2 forwarding tests.

Tests that the switch correctly learns MACs, forwards unicast frames
to the right port, and floods broadcast/unknown-unicast.
"""

from endpoint import MockEndpoint, mac, BROADCAST_MAC


class TestEthernetUnicast:
    """Unicast forwarding after FDB learning."""

    def test_unicast_after_learning(self, two_endpoints: tuple[MockEndpoint, MockEndpoint]) -> None:
        """EP0 sends to EP1's MAC. EP1 should receive it after learning."""
        ep0, ep1 = two_endpoints

        # Step 1: EP1 sends a frame to EP0 so the switch learns EP1's MAC on port 1
        ep1.send_eth_frame(
            dst_mac=mac(1),   # to EP0's MAC
            src_mac=mac(2),   # EP1's MAC
            payload=b"learn",
        )

        # EP0 receives the frame (flooded because EP0's MAC isn't learned yet)
        frame = ep0.recv_frame(timeout=1.0)
        assert frame is not None, "EP0 should receive the learning frame"

        # Drain any other flooded copies
        ep1.drain(timeout=0.1)

        # Step 2: EP0 sends unicast to EP1's MAC (now learned on port 1)
        ep0.send_eth_frame(
            dst_mac=mac(2),   # EP1's MAC (learned on port 1)
            src_mac=mac(1),   # EP0's MAC
            payload=b"hello from ep0",
        )

        # EP1 should receive the frame
        frame = ep1.recv_frame(timeout=1.0)
        assert frame is not None, "EP1 should receive the unicast frame"
        assert b"hello from ep0" in frame

    def test_unknown_unicast_floods(self, two_endpoints: tuple[MockEndpoint, MockEndpoint]) -> None:
        """Unknown unicast (FDB miss) should be flooded to all ports."""
        ep0, ep1 = two_endpoints

        # Send to a MAC that hasn't been learned
        ep0.send_eth_frame(
            dst_mac=mac(99),   # Unknown MAC
            src_mac=mac(1),
            payload=b"unknown dest",
        )

        # EP1 should receive (flooded)
        frame = ep1.recv_frame(timeout=1.0)
        assert frame is not None, "Unknown unicast should be flooded"
        assert b"unknown dest" in frame


class TestEthernetBroadcast:
    """Broadcast and multicast flooding."""

    def test_broadcast_floods_to_all(self, fabric_endpoints: list[MockEndpoint]) -> None:
        """Broadcast from EP0 should reach all other fabric endpoints."""
        ep0 = fabric_endpoints[0]

        ep0.send_eth_frame(
            dst_mac=BROADCAST_MAC,
            src_mac=mac(1),
            payload=b"broadcast",
        )

        # All other endpoints should receive the broadcast
        for i in range(1, len(fabric_endpoints)):
            frame = fabric_endpoints[i].recv_frame(timeout=1.0)
            assert frame is not None, f"EP{i} should receive broadcast"
            assert b"broadcast" in frame

    def test_broadcast_not_echoed_to_sender(self, two_endpoints: tuple[MockEndpoint, MockEndpoint]) -> None:
        """Broadcast should NOT be sent back to the ingress port."""
        ep0, ep1 = two_endpoints

        ep0.send_eth_frame(
            dst_mac=BROADCAST_MAC,
            src_mac=mac(1),
            payload=b"no echo",
        )

        # EP1 receives it
        frame = ep1.recv_frame(timeout=1.0)
        assert frame is not None

        # EP0 should NOT receive its own broadcast back
        echo = ep0.recv_frame(timeout=0.3)
        assert echo is None, "Sender should not receive its own broadcast"
