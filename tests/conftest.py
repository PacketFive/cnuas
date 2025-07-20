"""
conftest.py - pytest fixtures for Cnuas Virtual Switch tests.

Provides fixtures to:
- Spawn the switch daemon in a temporary directory
- Create and connect mock endpoints to switch ports
"""

import os
import subprocess
import time
from pathlib import Path
from typing import Generator

import pytest

from endpoint import MockEndpoint, mac


# Path to the switch binary (relative to repo root)
SWITCH_BIN = os.path.join(
    os.path.dirname(__file__), "..", "src", "cnuasswitch", "switch", "build", "cnuas-vswitchd"
)


@pytest.fixture()
def switch_daemon(tmp_path: Path) -> Generator[subprocess.Popen, None, None]:
    """Spawn cnuas-vswitchd with the fixed 10-port layout.

    Uses tmp_path as the runtime directory so each test gets isolated
    socket files. Runs in foreground mode with debug logging.
    """
    if not os.path.exists(SWITCH_BIN):
        pytest.skip(
            f"switch daemon not built at {SWITCH_BIN}; "
            "run 'make -C src/cnuasswitch/switch' first"
        )

    proc = subprocess.Popen(
        [
            SWITCH_BIN,
            "--run-dir", str(tmp_path),
            "--foreground",
            "--log-level", "debug",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )

    # Wait for the management socket to appear (indicates switch is ready)
    mgmt_sock = tmp_path / "mgmt.sock"
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        if mgmt_sock.exists():
            break
        # Check if process died
        if proc.poll() is not None:
            stderr = proc.stderr.read().decode() if proc.stderr else ""
            raise RuntimeError(
                f"Switch daemon exited with code {proc.returncode}: {stderr}"
            )
        time.sleep(0.05)
    else:
        proc.terminate()
        raise RuntimeError("Switch daemon did not start within 5 seconds")

    yield proc

    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()


@pytest.fixture()
def fabric_endpoints(
    switch_daemon: subprocess.Popen, tmp_path: Path
) -> Generator[list[MockEndpoint], None, None]:
    """Create and connect mock endpoints to all 8 fabric ports (0-7)."""
    eps: list[MockEndpoint] = []
    for i in range(8):
        ep = MockEndpoint()
        ep.connect(str(tmp_path / f"port_{i}.sock"))
        eps.append(ep)

    # Small delay for all link-up events to be processed
    time.sleep(0.1)

    yield eps

    for ep in eps:
        ep.close()


@pytest.fixture()
def two_endpoints(
    switch_daemon: subprocess.Popen, tmp_path: Path
) -> Generator[tuple[MockEndpoint, MockEndpoint], None, None]:
    """Create two endpoints on ports 0 and 1 (most common test case)."""
    ep0 = MockEndpoint()
    ep1 = MockEndpoint()
    ep0.connect(str(tmp_path / "port_0.sock"))
    ep1.connect(str(tmp_path / "port_1.sock"))

    time.sleep(0.1)

    yield ep0, ep1

    ep0.close()
    ep1.close()


@pytest.fixture()
def uplink_endpoint(
    switch_daemon: subprocess.Popen, tmp_path: Path
) -> Generator[MockEndpoint, None, None]:
    """Create and connect a mock endpoint to the uplink port (8)."""
    ep = MockEndpoint()
    ep.connect(str(tmp_path / "port_8.sock"))

    time.sleep(0.1)

    yield ep

    ep.close()
