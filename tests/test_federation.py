"""Two Cnuas instances joined into one fabric.

One instance is bounded by its host. Several become one datacentre by
joining their top of rack switches, which ``scripts/demo/uplink_bridge.py``
carries over TCP. These tests run two switch daemons in separate runtime
directories, join them, and check that a frame sent on one instance arrives
on the other.
"""

import os
import socket
import struct
import subprocess
import sys
import time
from pathlib import Path

import pytest

from endpoint import MockEndpoint, mac

REPO = Path(__file__).resolve().parents[1]
SWITCH_BIN = REPO / "src" / "cnuasswitch" / "switch" / "build" / "cnuas-vswitchd"
BRIDGE = REPO / "scripts" / "demo" / "uplink_bridge.py"

UPLINK_PORT = 8
BROADCAST = b"\xff" * 6


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _start_switch(run_dir: Path) -> subprocess.Popen:
    run_dir.mkdir(parents=True, exist_ok=True)
    proc = subprocess.Popen(
        [str(SWITCH_BIN), "--run-dir", str(run_dir), "--foreground"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        if (run_dir / "mgmt.sock").exists():
            return proc
        if proc.poll() is not None:
            raise RuntimeError(f"switch exited with {proc.returncode}")
        time.sleep(0.05)
    proc.terminate()
    raise RuntimeError("switch did not start")


def _start_bridge(run_dir: Path, *args: str) -> subprocess.Popen:
    return subprocess.Popen(
        [sys.executable, str(BRIDGE), "--run-dir", str(run_dir), *args],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def _stop(proc: subprocess.Popen) -> None:
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()


@pytest.fixture()
def joined_instances(tmp_path: Path):
    """Two switch instances with their uplinks bridged over TCP."""
    if not SWITCH_BIN.exists():
        pytest.skip(
            f"switch daemon not built at {SWITCH_BIN}; "
            "run 'make -C src/cnuasswitch/switch' first"
        )

    dir_a = tmp_path / "a"
    dir_b = tmp_path / "b"
    procs = [_start_switch(dir_a), _start_switch(dir_b)]

    tcp_port = _free_port()
    procs.append(_start_bridge(dir_a, "--listen", str(tcp_port)))
    time.sleep(0.4)
    procs.append(
        _start_bridge(dir_b, "--connect", f"127.0.0.1:{tcp_port}")
    )
    time.sleep(0.8)

    for proc in procs:
        assert proc.poll() is None, "a switch or bridge exited during setup"

    try:
        yield dir_a, dir_b
    finally:
        for proc in reversed(procs):
            _stop(proc)


def test_frame_crosses_the_join(joined_instances):
    """A frame flooded on one instance reaches an endpoint on the other."""
    dir_a, dir_b = joined_instances

    sender = MockEndpoint()
    sender.connect(str(dir_a / "port_0.sock"))
    receiver = MockEndpoint()
    receiver.connect(str(dir_b / "port_3.sock"))
    time.sleep(0.3)
    receiver.drain(0.2)

    payload = b"across the join"
    sender.send_eth_frame(BROADCAST, mac(0x11), payload)

    deadline = time.monotonic() + 3.0
    seen = None
    while time.monotonic() < deadline and seen is None:
        frame = receiver.recv_frame(timeout=0.5)
        if frame and payload in frame:
            seen = frame
    sender.close()
    receiver.close()

    assert seen is not None, "the frame did not cross the join"
    assert seen[:6] == BROADCAST
    assert seen[6:12] == mac(0x11)


def test_join_preserves_frame_boundaries(joined_instances):
    """Frames stay whole and in order over a byte stream transport."""
    dir_a, dir_b = joined_instances

    sender = MockEndpoint()
    sender.connect(str(dir_a / "port_0.sock"))
    receiver = MockEndpoint()
    receiver.connect(str(dir_b / "port_3.sock"))
    time.sleep(0.3)
    receiver.drain(0.2)

    sizes = [64, 1500, 4096, 9000, 128]
    for index, size in enumerate(sizes):
        payload = struct.pack("!H", index) + bytes([index & 0xFF]) * (size - 2)
        sender.send_eth_frame(BROADCAST, mac(0x22), payload)

    received = []
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline and len(received) < len(sizes):
        frame = receiver.recv_frame(timeout=0.5)
        if frame and frame[6:12] == mac(0x22):
            received.append(frame)
    sender.close()
    receiver.close()

    assert len(received) == len(sizes), (
        f"expected {len(sizes)} frames across the join, got {len(received)}"
    )
    for index, (frame, size) in enumerate(zip(received, sizes)):
        body = frame[14:]
        assert len(body) == size, f"frame {index} arrived at {len(body)} bytes"
        assert struct.unpack_from("!H", body)[0] == index, "frames reordered"


def test_endpoints_on_both_instances_reach_each_other(joined_instances):
    """The join carries traffic in both directions."""
    dir_a, dir_b = joined_instances

    on_a = MockEndpoint()
    on_a.connect(str(dir_a / "port_1.sock"))
    on_b = MockEndpoint()
    on_b.connect(str(dir_b / "port_5.sock"))
    time.sleep(0.3)
    on_a.drain(0.2)
    on_b.drain(0.2)

    on_b.send_eth_frame(BROADCAST, mac(0x33), b"from b to a")

    deadline = time.monotonic() + 3.0
    seen = None
    while time.monotonic() < deadline and seen is None:
        frame = on_a.recv_frame(timeout=0.5)
        if frame and b"from b to a" in frame:
            seen = frame
    on_a.close()
    on_b.close()

    assert seen is not None, "the reverse direction did not carry"
