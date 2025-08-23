#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Carry a Cnuas switch uplink between two hosts.

One Cnuas instance is bounded by the machine it runs on. Several instances
become one datacentre by joining their top of rack switches, and this is what
carries that join across a network.

A switch port is a ``SOCK_SEQPACKET`` unix socket carrying one Ethernet frame
per datagram. TCP is a byte stream, so each frame is framed with a two byte
big-endian length on the wire and the boundary is restored on the far side.

One side listens, the other dials:

    host-a$ ./uplink_bridge.py --run-dir .demo-run/cnuas --listen 3487
    host-b$ ./uplink_bridge.py --run-dir .demo-run/cnuas --connect host-a:3487

Both switches then see the other instance's traffic on their uplink port, and
flood, learning and subnet management proceed across the join exactly as they
do inside one instance.
"""

from __future__ import annotations

import argparse
import selectors
import socket
import struct
import sys
import time
from pathlib import Path

UPLINK_PORT = 8
FRAME_MAX = 9216
HEADER = struct.Struct("!H")


def open_uplink(run_dir: Path, port: int) -> socket.socket:
    path = run_dir / f"port_{port}.sock"
    if not path.exists():
        raise SystemExit(f"no such switch port: {path}")
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
    sock.connect(str(path))
    return sock


def accept_peer(port: int, bind: str) -> socket.socket:
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind((bind, port))
    listener.listen(1)
    print(f"waiting for a peer on {bind}:{port}", flush=True)
    peer, addr = listener.accept()
    listener.close()
    print(f"peer joined from {addr[0]}:{addr[1]}", flush=True)
    return peer


def dial_peer(target: str, retry: float) -> socket.socket:
    host, _, port = target.rpartition(":")
    if not host:
        raise SystemExit("--connect wants host:port")
    while True:
        try:
            peer = socket.create_connection((host, int(port)), timeout=10)
            print(f"joined {host}:{port}", flush=True)
            return peer
        except OSError as exc:
            print(f"{host}:{port} not answering ({exc}), retrying", flush=True)
            time.sleep(retry)


def relay(uplink: socket.socket, peer: socket.socket) -> None:
    peer.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    sel = selectors.DefaultSelector()
    sel.register(uplink, selectors.EVENT_READ, "uplink")
    sel.register(peer, selectors.EVENT_READ, "peer")

    pending = b""
    to_peer = 0
    to_uplink = 0
    reported = time.monotonic()

    while True:
        for key, _ in sel.select(timeout=1.0):
            if key.data == "uplink":
                frame = uplink.recv(FRAME_MAX)
                if not frame:
                    print("the switch closed the uplink", flush=True)
                    return
                peer.sendall(HEADER.pack(len(frame)) + frame)
                to_peer += 1
            else:
                chunk = peer.recv(65536)
                if not chunk:
                    print("the peer closed the join", flush=True)
                    return
                pending += chunk
                while len(pending) >= HEADER.size:
                    (length,) = HEADER.unpack_from(pending)
                    if length > FRAME_MAX:
                        print("oversized frame on the join", flush=True)
                        return
                    if len(pending) < HEADER.size + length:
                        break
                    frame = pending[HEADER.size:HEADER.size + length]
                    pending = pending[HEADER.size + length:]
                    uplink.send(frame)
                    to_uplink += 1

        now = time.monotonic()
        if now - reported >= 10.0:
            print(
                f"{to_peer} frame(s) out, {to_uplink} frame(s) in",
                flush=True,
            )
            reported = now


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", type=Path, default=Path(".demo-run/cnuas"))
    parser.add_argument("--port", type=int, default=UPLINK_PORT,
                        help="switch port to bridge, the uplink by default")
    parser.add_argument("--listen", type=int, metavar="TCP_PORT")
    parser.add_argument("--connect", metavar="HOST:PORT")
    parser.add_argument("--bind", default="0.0.0.0")
    parser.add_argument("--retry", type=float, default=2.0)
    args = parser.parse_args()

    if bool(args.listen) == bool(args.connect):
        parser.error("give exactly one of --listen or --connect")

    uplink = open_uplink(args.run_dir, args.port)
    peer = (accept_peer(args.listen, args.bind) if args.listen
            else dial_peer(args.connect, args.retry))
    try:
        relay(uplink, peer)
    except KeyboardInterrupt:
        pass
    finally:
        peer.close()
        uplink.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
