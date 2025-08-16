#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Attach endpoints to CnuasSwitch fabric ports and hold them open.

A fabric port reports its link down until something is plugged into it.
In a rack-scale run that something is an emulated sled, which needs a
guest. When only the host side is being shown, this attaches the same
kind of endpoint directly so the switch has a populated fabric to
forward across.

    scripts/demo/attach_sleds.py --run-dir .demo-run/cnuas --ports 8

Runs until interrupted, because the links drop when it exits.
"""

from __future__ import annotations

import argparse
import signal
import select
import socket
import sys
import time
from pathlib import Path

# Every switch port is a SOCK_SEQPACKET unix socket carrying one frame
# per datagram, which is what the emulated NIC on a sled connects to.
SOCKET_TYPE = socket.SOCK_SEQPACKET

# Largest frame the fabric carries, so a receive never truncates one.
FRAME_MAX = 9216


def attach(run_dir: Path, port: int, timeout: float = 5.0) -> socket.socket:
    path = run_dir / f"port_{port}.sock"
    deadline = time.monotonic() + timeout
    last: Exception | None = None
    while time.monotonic() < deadline:
        sock = socket.socket(socket.AF_UNIX, SOCKET_TYPE)
        try:
            sock.connect(str(path))
            return sock
        except (FileNotFoundError, ConnectionRefusedError) as exc:
            last = exc
            sock.close()
            time.sleep(0.05)
    raise ConnectionError(f"could not attach to {path}: {last}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", default=".demo-run/cnuas")
    parser.add_argument("--ports", type=int, default=8)
    args = parser.parse_args()

    run_dir = Path(args.run_dir)
    socks = []
    for port in range(args.ports):
        try:
            socks.append(attach(run_dir, port))
            print(f"port {port} attached")
        except ConnectionError as exc:
            print(f"port {port} skipped, {exc}", file=sys.stderr)

    if not socks:
        print("no ports attached", file=sys.stderr)
        return 1

    print(f"\n{len(socks)} fabric port(s) up. Interrupt to detach.")
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))

    # A real endpoint consumes what the switch delivers to it. Without this
    # the socket buffers fill, the switch has nowhere to put flooded or
    # forwarded frames, and traffic through the fabric stalls.
    try:
        while True:
            ready, _, _ = select.select(socks, [], [], 1.0)
            for sock in ready:
                try:
                    if not sock.recv(FRAME_MAX):
                        socks.remove(sock)
                        sock.close()
                except (BlockingIOError, InterruptedError):
                    continue
                except OSError:
                    socks.remove(sock)
                    sock.close()
            if not socks:
                print("all ports detached", file=sys.stderr)
                return 1
    except KeyboardInterrupt:
        pass
    finally:
        for sock in socks:
            sock.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
