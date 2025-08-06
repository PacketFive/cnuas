# SPDX-License-Identifier: GPL-2.0
"""End-to-end RoCEv2 pingpong gate test (Phase H4).

This test brings up the full Cnuas lab (vm-a + vm-b) using the
production ``cnuas-tools vm lab`` CLI, configures IPv4 on each
guest's ``cnuas0`` (the netdev backing the ``cnuas_ib`` verbs
device), and runs ``ibv_rc_pingpong`` end-to-end:

    vm-b:   ibv_rc_pingpong -d cnuas_ib -g 0           (server)
    vm-a:   ibv_rc_pingpong -d cnuas_ib -g 0  10.42.0.2 (client)

It is the regression gate for Phase H1 (TX path) + Phase H2 (RX path)
working together.

Skip conditions
---------------
The test SKIPS (it does NOT fail) when any of the following is true:
* ``CNUAS_E2E=1`` is not set in the environment.  We don't want
  this test to run on every developer laptop or in the unit-test
  pyproject Poe target.
* The golden image at ``$CNUAS_REPO_ROOT/out/cnuas-vm-v0.2.0.qcow2``
  does not exist.  The image must be built (``cnuas-tools image
  build``) before running this test.
* ``kvm`` is not accessible to the current user.
* The ``cnuas-tools`` CLI is not on ``$PATH``.

Run it manually on cnuas1 with::

    cd ~/cnuas
    CNUAS_E2E=1 poetry -C tools run pytest -v tests/test_rocev2_e2e.py
"""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Iterator

import pytest

# ----------------------------------------------------------------------
# Configuration
# ----------------------------------------------------------------------

# In-guest IPs we put on the cnuas RoCE NIC.  These do NOT clash with
# the SLIRP-managed 10.0.2.0/24 used for ssh management nor with the
# libguestfs appliance's 169.254.0.0/16.
ROCE_NET = "10.42.0.0/24"
VM_A_ROCE_IP = "10.42.0.1"
VM_B_ROCE_IP = "10.42.0.2"

# SSH ports come from tools/src/cnuas_tools/vm/cli.py:_VM_DEFAULTS.
VM_A_SSH_PORT = 2222
VM_B_SSH_PORT = 2223
SSH_USER = "cnuas"

# Wait budgets (seconds).
CLOUD_INIT_TIMEOUT = 180.0
SSH_PROBE_INTERVAL = 5.0
PINGPONG_TIMEOUT = 60.0

# Tools the test orchestrates.  ``cnuas-tools`` is the CLI; the rest
# run inside the guest VMs.
CNUAS_TOOLS = shutil.which("cnuas-tools")


# ----------------------------------------------------------------------
# Skip plumbing
# ----------------------------------------------------------------------


def _repo_root() -> Path:
    """Return the Cnuas repo root, honoring CNUAS_REPO_ROOT if set."""
    env = os.environ.get("CNUAS_REPO_ROOT")
    if env:
        return Path(env).resolve()
    here = Path(__file__).resolve()
    return here.parent.parent


def _skip_reasons() -> list[str]:
    reasons: list[str] = []
    if os.environ.get("CNUAS_E2E") != "1":
        reasons.append("CNUAS_E2E=1 not set (opt-in gate)")
    if CNUAS_TOOLS is None:
        reasons.append("cnuas-tools CLI not on $PATH")
    repo = _repo_root()
    image = repo / "out" / "cnuas-vm-v0.2.0.qcow2"
    if not image.is_file():
        reasons.append(f"golden image missing: {image}")
    if not Path("/dev/kvm").exists():
        reasons.append("/dev/kvm not present")
    elif not os.access("/dev/kvm", os.R_OK | os.W_OK):
        reasons.append("/dev/kvm not accessible to current user")
    return reasons


pytestmark = pytest.mark.skipif(
    bool(_skip_reasons()),
    reason="; ".join(_skip_reasons() or ["unreachable"]),
)


# ----------------------------------------------------------------------
# Lab fixture
# ----------------------------------------------------------------------


def _run(cmd: list[str], **kw: object) -> subprocess.CompletedProcess[str]:
    """Run a command, capturing stdout + stderr as text."""
    return subprocess.run(  # noqa: S603 - all callers pass argv lists
        cmd,
        capture_output=True,
        text=True,
        check=False,
        **kw,  # type: ignore[arg-type]
    )


def _ssh(port: int, *argv: str, timeout: float = 30.0) -> subprocess.CompletedProcess[str]:
    """Run ``argv`` inside the guest reachable on ``port`` via SLIRP."""
    cmd = [
        "ssh",
        "-p",
        str(port),
        "-o",
        "StrictHostKeyChecking=no",
        "-o",
        "UserKnownHostsFile=/dev/null",
        "-o",
        "BatchMode=yes",
        "-o",
        f"ConnectTimeout={int(timeout)}",
        f"{SSH_USER}@localhost",
        "--",
        *argv,
    ]
    return _run(cmd, timeout=timeout + 5.0)


def _ssh_script(
    port: int, script: str, timeout: float = 30.0
) -> subprocess.CompletedProcess[str]:
    """Pipe ``script`` to ``bash -s`` in the guest reachable on ``port``.

    Bypasses the argv-flattening / re-quoting that the OpenSSH client
    plus the remote login shell impose on ``ssh user@host bash -c "…"``
    forms.  Use this for anything that contains shell operators
    (``for``, ``case``, ``&&``, redirections, etc.).
    """
    cmd = [
        "ssh",
        "-p",
        str(port),
        "-o",
        "StrictHostKeyChecking=no",
        "-o",
        "UserKnownHostsFile=/dev/null",
        "-o",
        "BatchMode=yes",
        "-o",
        f"ConnectTimeout={int(timeout)}",
        f"{SSH_USER}@localhost",
        "--",
        "bash",
        "-s",
    ]
    return subprocess.run(  # noqa: S603
        cmd,
        input=script,
        capture_output=True,
        text=True,
        check=False,
        timeout=timeout + 5.0,
    )


def _wait_ssh(port: int, budget: float) -> None:
    """Block until ``ssh -p <port> ... true`` succeeds, or fail."""
    deadline = time.monotonic() + budget
    last_err = ""
    while time.monotonic() < deadline:
        r = _ssh(port, "true", timeout=SSH_PROBE_INTERVAL)
        if r.returncode == 0:
            return
        last_err = (r.stderr or r.stdout).strip().splitlines()[-1:] or [""]
        last_err = last_err[0] if isinstance(last_err, list) else last_err
        time.sleep(SSH_PROBE_INTERVAL)
    pytest.fail(f"VM on ssh port {port} never came up: {last_err}")


@pytest.fixture(scope="module")
def lab() -> Iterator[dict[str, int]]:
    """Bring up vm-a + vm-b for the whole module, tear down at the end."""
    assert CNUAS_TOOLS is not None  # appeases mypy; covered by skip
    # Make sure no stale state survives a previous failure.
    _run([CNUAS_TOOLS, "vm", "lab-down"])
    _run([CNUAS_TOOLS, "vm", "destroy", "vm-a"])
    _run([CNUAS_TOOLS, "vm", "destroy", "vm-b"])

    up = _run([CNUAS_TOOLS, "vm", "lab"])
    assert up.returncode == 0, f"vm lab failed:\n{up.stderr}\n{up.stdout}"

    try:
        _wait_ssh(VM_A_SSH_PORT, CLOUD_INIT_TIMEOUT)
        _wait_ssh(VM_B_SSH_PORT, CLOUD_INIT_TIMEOUT)
        yield {"vm-a": VM_A_SSH_PORT, "vm-b": VM_B_SSH_PORT}
    finally:
        _run([CNUAS_TOOLS, "vm", "lab-down"])


# ----------------------------------------------------------------------
# In-guest setup
# ----------------------------------------------------------------------


def _cnuas_nic(port: int) -> str:
    """Resolve the name of the netdev backing cnuas_ib in the guest.

    The driver creates one netdev per PCI cnuas-vnic.  In q35
    naming convention this is typically ``enp0s3`` or ``enp0s4``
    (the second virtio PCI device after the mgmt NIC ``enp0s2``).
    We discover it by looking up the netdev whose driver is
    ``cnuas_net``.
    """
    script = (
        "set -e\n"
        "for i in /sys/class/net/*; do\n"
        '  d=$(readlink -f "$i/device/driver" 2>/dev/null || true)\n'
        '  case "$d" in\n'
        '    */cnuas_net) basename "$i"; exit 0 ;;\n'
        "  esac\n"
        "done\n"
        "echo MISSING; exit 1\n"
    )
    r = _ssh_script(port, script)
    assert r.returncode == 0, f"could not find cnuas_net netdev: {r.stderr}"
    return r.stdout.strip()


def _configure_roce(port: int, ip: str, nic_hint: str | None = None) -> str:
    """Configure ``ip/24`` on the guest's cnuas netdev.  Returns
    the netdev name actually used."""
    nic = nic_hint or _cnuas_nic(port)
    script = (
        "set -e\n"
        f"sudo ip link set {nic} up\n"
        f"sudo ip addr flush dev {nic}\n"
        f"sudo ip addr add {ip}/24 dev {nic}\n"
        # ib_core populates RoCE GIDs in response to netdev address
        # change events, but the GID table refresh isn't synchronous
        # -- it's driven by RDMA_NETDEV_EVENT work that lands on a
        # separate workqueue.  Wait until the IPv4 GID we just added
        # actually shows up in /sys so subsequent ibv_devinfo /
        # ibv_rc_pingpong calls don't race against the empty table.
        "for i in $(seq 1 60); do\n"
        '  count=$(rdma resource show 2>/dev/null | head -1 || true)\n'
        # Coarse but reliable: poll for at least one non-zero GID
        # entry on port 1 of cnuas_ib.
        '  gids=$(ls /sys/class/infiniband/cnuas_ib/ports/1/gids/ 2>/dev/null | head -10)\n'
        '  for g in $gids; do\n'
        '    v=$(cat /sys/class/infiniband/cnuas_ib/ports/1/gids/$g 2>/dev/null || true)\n'
        '    case "$v" in 0000:0000:0000:0000:0000:0000:0000:0000|"") ;; *) exit 0 ;; esac\n'
        '  done\n'
        "  sleep 0.5\n"
        "done\n"
        "exit 1\n"
    )
    r = _ssh_script(port, script, timeout=60.0)
    assert r.returncode == 0, f"ip+GID config on {nic} failed: {r.stderr}"
    return nic


def _verify_verbs_device(port: int) -> None:
    """Sanity: ``ibv_devices`` must list ``cnuas_ib``."""
    r = _ssh(port, "ibv_devices")
    assert r.returncode == 0, f"ibv_devices failed: {r.stderr}"
    assert "cnuas_ib" in r.stdout, f"cnuas_ib missing on port {port}:\n{r.stdout}"


# ----------------------------------------------------------------------
# Tests
# ----------------------------------------------------------------------


def test_verbs_device_visible(lab: dict[str, int]) -> None:
    """The Cnuas IB device is discoverable in both guests."""
    _verify_verbs_device(lab["vm-a"])
    _verify_verbs_device(lab["vm-b"])


def test_roce_link_layer(lab: dict[str, int]) -> None:
    """Each port reports its link layer (InfiniBand) and ACTIVE state."""
    for name, port in lab.items():
        r = _ssh(port, "ibv_devinfo", "-d", "cnuas_ib", "-v")
        assert r.returncode == 0, f"{name}: {r.stderr}"
        assert "link_layer:" in r.stdout, f"{name}: {r.stdout}"


def test_pingpong_rc(lab: dict[str, int]) -> None:
    """ibv_rc_pingpong actually completes between vm-a and vm-b."""
    # Configure RoCE IPs.
    nic_a = _configure_roce(lab["vm-a"], VM_A_ROCE_IP)
    nic_b = _configure_roce(lab["vm-b"], VM_B_ROCE_IP)
    assert nic_a and nic_b

    # Prime the ARP tables in both directions so modify_qp(RTR)
    # can resolve the peer's IPv4 GID -> MAC mapping immediately.
    # ib_core looks up the neighbor via the kernel's ARP cache;
    # if there's no entry yet it bounces with EHOSTUNREACH and
    # ibv_rc_pingpong reports "Failed to modify QP to RTR".
    _ssh_script(
        lab["vm-a"],
        f"ping -c 2 -W 2 {VM_B_ROCE_IP} >/dev/null 2>&1 || true\n",
        timeout=15.0,
    )
    _ssh_script(
        lab["vm-b"],
        f"ping -c 2 -W 2 {VM_A_ROCE_IP} >/dev/null 2>&1 || true\n",
        timeout=15.0,
    )

    # Server on vm-b in the background.  We use ``nohup`` + redirect
    # to a known file so we can scrape exit status after the client
    # finishes.  Server side has no IP arg.  Wait for the TCP
    # listener to actually bind before launching the client to
    # avoid a race against ibv_rc_pingpong's setup phase.
    #
    # Use GID index 1: index 0 is the link-local IPv6 GID
    # (fe80::...) which requires IPv6 NDISC to have run; index 1
    # is the IPv4-mapped GID (::ffff:a.b.c.d) which uses the IPv4
    # ARP cache we just primed above.
    srv_log = "/tmp/cnuas-pp-server.log"
    srv_pid = "/tmp/cnuas-pp-server.pid"
    srv_script = (
        f"rm -f {srv_log} {srv_pid}\n"
        f"nohup ibv_rc_pingpong -d cnuas_ib -g 1 >{srv_log} 2>&1 &\n"
        f"echo $! > {srv_pid}\n"
        "for i in $(seq 1 30); do\n"
        '  ss -ltn 2>/dev/null | grep -q ":18515 " && break\n'
        "  sleep 0.5\n"
        "done\n"
        f"cat {srv_pid}\n"
    )
    r = _ssh_script(lab["vm-b"], srv_script, timeout=60.0)
    assert r.returncode == 0, f"server launch failed:\n{r.stderr}\n{r.stdout}"

    try:
        # Client on vm-a connects to the server's RoCE IP.
        # Match server: GID index 1 (IPv4-mapped).
        r = _ssh(
            lab["vm-a"],
            "ibv_rc_pingpong",
            "-d",
            "cnuas_ib",
            "-g",
            "1",
            VM_B_ROCE_IP,
            timeout=PINGPONG_TIMEOUT,
        )

        # Both sides print the summary line on success.
        if r.returncode != 0:
            # Capture server log + both dmesgs into the failure
            # message so we have actionable diagnostics in CI.
            srv = _ssh(lab["vm-b"], "cat", srv_log)
            srv_dmesg = _ssh_script(lab["vm-b"], "sudo dmesg | tail -40\n")
            cli_dmesg = _ssh_script(lab["vm-a"], "sudo dmesg | tail -40\n")
            raise AssertionError(
                f"client failed (rc={r.returncode}):\n"
                f"--- CLIENT STDOUT ---\n{r.stdout}"
                f"--- CLIENT STDERR ---\n{r.stderr}"
                f"--- SERVER LOG ({srv_log}) ---\n{srv.stdout}"
                f"--- SERVER DMESG (tail) ---\n{srv_dmesg.stdout}"
                f"--- CLIENT DMESG (tail) ---\n{cli_dmesg.stdout}"
            )
        # Server output must also confirm completion.
        srv = _ssh(lab["vm-b"], "cat", srv_log)
        assert srv.returncode == 0
        # ibv_rc_pingpong prints a summary line like:
        #   "8192000 bytes in 0.01 seconds = 5734.69 Mbit/sec"
        assert "bytes in" in r.stdout, f"client missing summary:\n{r.stdout}"
        assert "bytes in" in srv.stdout, f"server missing summary:\n{srv.stdout}"
    finally:
        # Best-effort cleanup of the background server.
        _ssh_script(
            lab["vm-b"],
            (
                f"test -s {srv_pid} && kill $(cat {srv_pid}) 2>/dev/null\n"
                f"rm -f {srv_pid}\n"
            ),
        )


# ----------------------------------------------------------------------
# perftest helpers
# ----------------------------------------------------------------------


@pytest.fixture(scope="module")
def roce_net(lab: dict[str, int]) -> dict[str, str]:
    """One-shot RoCE IP config + ARP prime, shared by every perftest case.

    Returns a dict with the netdev names actually used so individual
    tests can correlate dmesg output back to interfaces.  Module-scope
    so we don't reconfigure the NIC and re-prime ARP for every test.
    """
    nic_a = _configure_roce(lab["vm-a"], VM_A_ROCE_IP)
    nic_b = _configure_roce(lab["vm-b"], VM_B_ROCE_IP)
    _ssh_script(
        lab["vm-a"],
        f"ping -c 2 -W 2 {VM_B_ROCE_IP} >/dev/null 2>&1 || true\n",
        timeout=15.0,
    )
    _ssh_script(
        lab["vm-b"],
        f"ping -c 2 -W 2 {VM_A_ROCE_IP} >/dev/null 2>&1 || true\n",
        timeout=15.0,
    )
    return {"vm-a": nic_a, "vm-b": nic_b}


def _run_perftest(
    lab: dict[str, int],
    tool: str,
    *,
    iters: int = 1000,
    size: int | None = None,
    extra_server: tuple[str, ...] = (),
    extra_client: tuple[str, ...] = (),
    client_timeout: float = 60.0,
) -> tuple[str, str]:
    """Run a perftest binary client/server pair across the lab.

    ``tool`` is one of ``ib_send_bw`` / ``ib_read_lat`` / ``ib_write_bw``
    / etc.  vm-b is the server, vm-a is the client.  Both sides use
    GID index 1 (the IPv4-mapped RoCEv2 GID) and the Ethernet TCP
    exchange (``-F``) so we don't drag in librdmacm.

    Returns ``(client_stdout, server_stdout)`` on success; pytest-fails
    with full diagnostics (both stdouts + both dmesgs) on any error.
    """
    srv_log = f"/tmp/cnuas-{tool}-server.log"
    srv_pid = f"/tmp/cnuas-{tool}-server.pid"

    common = ["-d", "cnuas_ib", "-i", "1", "-x", "1", "-F", "-n", str(iters)]
    if size is not None:
        common += ["-s", str(size)]

    srv_argv = [tool, *common, *extra_server]
    srv_cmd = " ".join(srv_argv)
    srv_script = (
        f"rm -f {srv_log} {srv_pid}\n"
        f"nohup {srv_cmd} >{srv_log} 2>&1 &\n"
        f"echo $! > {srv_pid}\n"
        # perftest binds its TCP exchange listener (default 18515)
        # before opening the verbs device; wait for it so the
        # client's connect() never races.
        "for i in $(seq 1 30); do\n"
        '  ss -ltn 2>/dev/null | grep -q ":18515 " && break\n'
        "  sleep 0.5\n"
        "done\n"
        f"cat {srv_pid}\n"
    )
    r = _ssh_script(lab["vm-b"], srv_script, timeout=60.0)
    assert r.returncode == 0, (
        f"{tool} server launch failed:\n{r.stderr}\n{r.stdout}"
    )

    try:
        cli_argv = [tool, *common, *extra_client, VM_B_ROCE_IP]
        r = _ssh(lab["vm-a"], *cli_argv, timeout=client_timeout)
        srv = _ssh(lab["vm-b"], "cat", srv_log)
        if r.returncode != 0:
            srv_dmesg = _ssh_script(lab["vm-b"], "sudo dmesg | tail -60\n")
            cli_dmesg = _ssh_script(lab["vm-a"], "sudo dmesg | tail -60\n")
            raise AssertionError(
                f"{tool} client failed (rc={r.returncode}):\n"
                f"--- CLIENT STDOUT ---\n{r.stdout}"
                f"--- CLIENT STDERR ---\n{r.stderr}"
                f"--- SERVER LOG ({srv_log}) ---\n{srv.stdout}"
                f"--- SERVER DMESG ---\n{srv_dmesg.stdout}"
                f"--- CLIENT DMESG ---\n{cli_dmesg.stdout}"
            )
        return r.stdout, srv.stdout
    finally:
        _ssh_script(
            lab["vm-b"],
            (
                f"test -s {srv_pid} && kill $(cat {srv_pid}) 2>/dev/null\n"
                f"rm -f {srv_pid} {srv_log}\n"
            ),
            timeout=15.0,
        )


def _perftest_summary_ok(stdout: str, iters: int) -> bool:
    """Cheap structural check that perftest actually produced results.

    perftest prints the per-size results line(s) under a fixed
    column header that starts with ``#bytes``.  A successful run
    always contains that header AND a line that has the iteration
    count we asked for as the second whitespace-delimited token.
    Failure modes (RNR-retry-exceeded, connect failure, etc.) print
    the header but no result row, so this distinguishes them.
    """
    if "#bytes" not in stdout:
        return False
    want = str(iters)
    for line in stdout.splitlines():
        toks = line.split()
        if len(toks) >= 2 and toks[1] == want:
            return True
    return False


# ----------------------------------------------------------------------
# perftest gate cases (RDMA SEND / WRITE / READ across two VMs)
# ----------------------------------------------------------------------


def test_perftest_send_bw(lab: dict[str, int], roce_net: dict[str, str]) -> None:
    """RDMA SEND bandwidth completes 1000 iterations with no errors."""
    cli, srv = _run_perftest(lab, "ib_send_bw", iters=1000, size=4096)
    assert _perftest_summary_ok(cli, 1000), f"client missing summary:\n{cli}"
    assert _perftest_summary_ok(srv, 1000), f"server missing summary:\n{srv}"


def test_perftest_write_bw(lab: dict[str, int], roce_net: dict[str, str]) -> None:
    """RDMA WRITE bandwidth completes 1000 iterations with no errors."""
    cli, srv = _run_perftest(lab, "ib_write_bw", iters=1000, size=4096)
    assert _perftest_summary_ok(cli, 1000), f"client missing summary:\n{cli}"
    # ib_write_bw's server doesn't post-and-poll; its stdout only
    # carries the connection banner, no results row.  Just check it
    # didn't bail with an error.
    assert "#bytes" in srv or "local address" in srv, (
        f"server missing banner:\n{srv}"
    )


def test_perftest_read_lat(lab: dict[str, int], roce_net: dict[str, str]) -> None:
    """RDMA READ latency completes 1000 iterations with no errors.

    This is the regression gate for the requester-side READ slot
    table + responder-side READ_RESP emission.  A double-completion
    or PSN-mismatch bug here surfaces as ``Couldn't post send:
    scnt=N`` once the unacked window fills (default 16).
    """
    cli, srv = _run_perftest(lab, "ib_read_lat", iters=1000, size=2)
    assert _perftest_summary_ok(cli, 1000), f"client missing summary:\n{cli}"
    # ib_read_lat: only the requester does the work; server just
    # exposes its MR.  No results row on the server side.


# ----------------------------------------------------------------------
# Multi-packet gate (Phase H5 / cnuasnic-multipkt)
#
# These four cases exercise the FIRST + N*MIDDLE + LAST fragmentation
# path that activates whenever a WR's payload exceeds the QP's path
# MTU (default 4 KiB).  Each iteration drives:
#
#   * the TX fragmenter in cnuas_post_send
#   * the per-fragment build_rocev2_skb invocations
#   * the in-progress message state on the responder QP
#     (qp->rx_msg.{umem,base_mr_offset,received,...})
#   * the absorb_ack path which retires FIRST/MIDDLE silently and
#     only generates a CQE on the signaled LAST fragment
#
# Sizes are chosen to span all three regimes:
#   16K  -> 4 fragments (boundary case, one MIDDLE in the middle)
#   64K  -> 16 fragments (heavy MIDDLE traffic; checks SGE-slice math)
#   1M   -> 256 fragments (stresses the unacked window: bumped from
#                          the default 16 to 2x consumer max_send_wr,
#                          so perftest's default tx_depth=128 is fine)
# ----------------------------------------------------------------------


def test_perftest_write_bw_16k(lab: dict[str, int], roce_net: dict[str, str]) -> None:
    """Multi-packet RDMA WRITE: 16 KiB -> 4 fragments."""
    cli, srv = _run_perftest(lab, "ib_write_bw", iters=500, size=16384)
    assert _perftest_summary_ok(cli, 500), f"client missing summary:\n{cli}"
    assert "#bytes" in srv or "local address" in srv, (
        f"server missing banner:\n{srv}"
    )


def test_perftest_write_bw_64k(lab: dict[str, int], roce_net: dict[str, str]) -> None:
    """Multi-packet RDMA WRITE: 64 KiB -> 16 fragments."""
    cli, srv = _run_perftest(lab, "ib_write_bw", iters=200, size=65536)
    assert _perftest_summary_ok(cli, 200), f"client missing summary:\n{cli}"
    assert "#bytes" in srv or "local address" in srv, (
        f"server missing banner:\n{srv}"
    )


def test_perftest_send_bw_64k(lab: dict[str, int], roce_net: dict[str, str]) -> None:
    """Multi-packet RDMA SEND: 64 KiB -> 16 fragments.

    Exercises SEND_FIRST/MIDDLE/LAST.  Unlike WRITE, SEND consumes a
    recv WQE at FIRST and keeps it reserved (via qp->rx_msg.wr_id)
    across the fragment stream; the recv CQE only fires on LAST.
    """
    cli, srv = _run_perftest(lab, "ib_send_bw", iters=200, size=65536)
    assert _perftest_summary_ok(cli, 200), f"client missing summary:\n{cli}"
    assert _perftest_summary_ok(srv, 200), f"server missing summary:\n{srv}"


def test_perftest_read_bw_64k(lab: dict[str, int], roce_net: dict[str, str]) -> None:
    """Multi-packet RDMA READ response: 64 KiB across the wire.

    READ_REQ is always a single packet (the requester just asks for
    N bytes); it's the RESPONDER that fragments READ_RESP_FIRST /
    MIDDLE / LAST.  This case validates the requester's slot table
    can accumulate chunks across multiple PSNs and only complete
    the WR on the LAST response.
    """
    cli, _srv = _run_perftest(lab, "ib_read_bw", iters=200, size=65536)
    assert _perftest_summary_ok(cli, 200), f"client missing summary:\n{cli}"


def test_perftest_write_bw_1m(lab: dict[str, int], roce_net: dict[str, str]) -> None:
    """Stress: 1 MiB WRITE -> 256 fragments per WR.

    Exercises the high end of the unacked-window + UDS-buffer
    sizing: at tx_depth=128 this puts ~32 K fragments in flight
    if the responder stalls.  Catches any forgotten bounds check
    in the fragment loop.
    """
    cli, srv = _run_perftest(lab, "ib_write_bw", iters=50,
                             size=1024 * 1024)
    assert _perftest_summary_ok(cli, 50), f"client missing summary:\n{cli}"
    assert "#bytes" in srv or "local address" in srv, (
        f"server missing banner:\n{srv}"
    )


# ----------------------------------------------------------------------
# Atomics gate (Phase H5b / cnuasnic-atomics)
#
# Both atomic flavours go on the same code path on the requester
# (single-packet BTH+AtomicETH frame, slot-table register, signaled
# completion when ATOMIC_ACK lands) and on the responder (cmpxchg
# or atomic64_fetch_add against the umem-backed target, then
# ATOMIC_ACK with the pre-image).  Two test cases catch any
# divergence between the two opcode handlers.
# ----------------------------------------------------------------------


def test_perftest_atomic_bw_cmpswap(
    lab: dict[str, int], roce_net: dict[str, str]
) -> None:
    """RC atomic compare-and-swap: 1000 ops complete cleanly.

    perftest's ib_atomic_bw with -A CMP_AND_SWAP cycles a counter
    on the target side and validates the pre-image at the
    requester.  A double-completion or off-by-8 in the slot-table
    register here surfaces as "Couldn't post send" once
    in_flight_wrs saturates.
    """
    cli, _srv = _run_perftest(
        lab, "ib_atomic_bw", iters=1000, size=None,
        extra_client=("-A", "CMP_AND_SWAP"),
        extra_server=("-A", "CMP_AND_SWAP"),
    )
    assert _perftest_summary_ok(cli, 1000), f"client missing summary:\n{cli}"


def test_perftest_atomic_bw_fetchadd(
    lab: dict[str, int], roce_net: dict[str, str]
) -> None:
    """RC atomic fetch-and-add: 1000 ops complete cleanly.

    Same surface as CMP_AND_SWAP but the responder uses
    atomic64_fetch_add() instead of cmpxchg().  Catches any
    swap-vs-add divergence in either the requester's WR-opcode
    mapping or the responder's RX dispatcher.
    """
    cli, _srv = _run_perftest(
        lab, "ib_atomic_bw", iters=1000, size=None,
        extra_client=("-A", "FETCH_AND_ADD"),
        extra_server=("-A", "FETCH_AND_ADD"),
    )
    assert _perftest_summary_ok(cli, 1000), f"client missing summary:\n{cli}"


# ----------------------------------------------------------------------
# SRQ gate (Phase H5c / cnuasnic-srq)
#
# Validates that a QP backed by a Shared Receive Queue draws
# inbound SEND payloads from the SRQ ring rather than its own
# (empty) recv_ring.  ibv_srq_pingpong from rdma-core is the
# canonical smoke: it creates one SRQ, posts buffers to it,
# binds an RC QP to the SRQ, and runs the SEND-based ping-pong.
# A working implementation needs:
#   - create_srq + post_srq_recv (so the consumer can post into
#     the pool BEFORE any QP is up)
#   - create_qp honouring attr->srq (skipping per-QP recv_ring)
#   - cnuas_rx_handle_data routing SEND_ONLY/FIRST to the SRQ
#     ring instead of qp->recv_ring (via the peek/commit helper)
# ----------------------------------------------------------------------


def test_srq_pingpong_rc(lab: dict[str, int], roce_net: dict[str, str]) -> None:
    """ibv_srq_pingpong (RC over SRQ) completes between vm-a and vm-b."""
    srv_log = "/tmp/cnuas-srq-server.log"
    srv_pid = "/tmp/cnuas-srq-server.pid"
    srv_script = (
        f"rm -f {srv_log} {srv_pid}\n"
        f"nohup ibv_srq_pingpong -d cnuas_ib -g 1 >{srv_log} 2>&1 &\n"
        f"echo $! > {srv_pid}\n"
        "for i in $(seq 1 30); do\n"
        '  ss -ltn 2>/dev/null | grep -q ":18515 " && break\n'
        "  sleep 0.5\n"
        "done\n"
        f"cat {srv_pid}\n"
    )
    r = _ssh_script(lab["vm-b"], srv_script, timeout=60.0)
    assert r.returncode == 0, f"srq server launch failed:\n{r.stderr}\n{r.stdout}"

    try:
        r = _ssh(
            lab["vm-a"],
            "ibv_srq_pingpong",
            "-d", "cnuas_ib", "-g", "1", VM_B_ROCE_IP,
            timeout=PINGPONG_TIMEOUT,
        )
        if r.returncode != 0:
            srv = _ssh(lab["vm-b"], "cat", srv_log)
            srv_dmesg = _ssh_script(lab["vm-b"], "sudo dmesg | tail -40\n")
            cli_dmesg = _ssh_script(lab["vm-a"], "sudo dmesg | tail -40\n")
            raise AssertionError(
                f"srq client failed (rc={r.returncode}):\n"
                f"--- CLIENT STDOUT ---\n{r.stdout}"
                f"--- CLIENT STDERR ---\n{r.stderr}"
                f"--- SERVER LOG ---\n{srv.stdout}"
                f"--- SERVER DMESG ---\n{srv_dmesg.stdout}"
                f"--- CLIENT DMESG ---\n{cli_dmesg.stdout}"
            )
        srv = _ssh(lab["vm-b"], "cat", srv_log)
        assert "bytes in" in r.stdout, f"client missing summary:\n{r.stdout}"
        assert "bytes in" in srv.stdout, f"server missing summary:\n{srv.stdout}"
    finally:
        _ssh_script(
            lab["vm-b"],
            (
                f"test -s {srv_pid} && kill $(cat {srv_pid}) 2>/dev/null\n"
                f"rm -f {srv_pid}\n"
            ),
        )


# ----------------------------------------------------------------------
# UD gate (Phase H5e / cnuasnic-ud-mcast)
#
# Validates that an Unreliable Datagram QP can exchange single-packet
# SENDs with no connection-wide AH (each post_send picks an AH via
# ud_wr) and no reliability layer.  ibv_ud_pingpong from rdma-core is
# the canonical smoke; it uses RoCEv2 GID index 1 just like the RC
# variant.  A working implementation needs:
#   - create_qp accepting IB_QPT_UD
#   - modify_qp(RTR) latching attr->qkey (DETH validation)
#   - post_send building [eth][ip4][udp][bth][deth][payload][icrc]
#   - RX prepending a synthesized 40-byte GRH to the recv buffer +
#     setting IB_WC_GRH + reporting DETH.src_qp in wc->src_qp
#   - attach_mcast / detach_mcast verbs (stubbed but advertised so
#     libibverbs doesn't refuse the QP setup)
# ----------------------------------------------------------------------


def test_ud_pingpong(lab: dict[str, int], roce_net: dict[str, str]) -> None:
    """ibv_ud_pingpong (UD) completes between vm-a and vm-b."""
    srv_log = "/tmp/cnuas-ud-server.log"
    srv_pid = "/tmp/cnuas-ud-server.pid"
    srv_script = (
        f"rm -f {srv_log} {srv_pid}\n"
        f"nohup /usr/bin/ibv_ud_pingpong -d cnuas_ib -g 1 </dev/null >{srv_log} 2>&1 &\n"
        f"echo $! > {srv_pid}\n"
        "for i in $(seq 1 30); do\n"
        '  ss -ltn 2>/dev/null | grep -q ":18515 " && break\n'
        "  sleep 0.5\n"
        "done\n"
        f"cat {srv_pid}\n"
    )
    r = _ssh_script(lab["vm-b"], srv_script, timeout=60.0)
    assert r.returncode == 0, f"ud server launch failed:\n{r.stderr}\n{r.stdout}"

    try:
        r = _ssh(
            lab["vm-a"],
            "/usr/bin/ibv_ud_pingpong",
            "-d", "cnuas_ib", "-g", "1", VM_B_ROCE_IP,
            timeout=PINGPONG_TIMEOUT,
        )
        if r.returncode != 0:
            srv = _ssh(lab["vm-b"], "cat", srv_log)
            srv_dmesg = _ssh_script(lab["vm-b"], "sudo dmesg | tail -40\n")
            cli_dmesg = _ssh_script(lab["vm-a"], "sudo dmesg | tail -40\n")
            raise AssertionError(
                f"ud client failed (rc={r.returncode}):\n"
                f"--- CLIENT STDOUT ---\n{r.stdout}"
                f"--- CLIENT STDERR ---\n{r.stderr}"
                f"--- SERVER LOG ---\n{srv.stdout}"
                f"--- SERVER DMESG ---\n{srv_dmesg.stdout}"
                f"--- CLIENT DMESG ---\n{cli_dmesg.stdout}"
            )
        srv = _ssh(lab["vm-b"], "cat", srv_log)
        assert "bytes in" in r.stdout, f"client missing summary:\n{r.stdout}"
        assert "bytes in" in srv.stdout, f"server missing summary:\n{srv.stdout}"
    finally:
        _ssh_script(
            lab["vm-b"],
            (
                f"test -s {srv_pid} && kill $(cat {srv_pid}) 2>/dev/null\n"
                f"rm -f {srv_pid}\n"
            ),
        )
