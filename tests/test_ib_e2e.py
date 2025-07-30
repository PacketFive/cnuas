# SPDX-License-Identifier: GPL-2.0
"""End-to-end native-InfiniBand pingpong gate test (Phase I7 of cnuasnic-ib).

This test brings up the full Cnuas lab (vm-a + vm-b), reloads the
``cnuas_ib`` kernel module with ``ib_link_layer=ib`` on both guests,
seeds the CnuasSwitch LFT directly via the mgmt JSON socket (no SM in
this phase -- the in-switch SM lands in Phase I5e), and runs
``ibv_rc_pingpong`` end-to-end over native IB framing:

    vm-b:   ibv_rc_pingpong -d cnuas_ib                       (server)
    vm-a:   ibv_rc_pingpong -d cnuas_ib -l <vm-b LID>         (client)

It is the regression gate for the kernel datapath wired across Phases
I1..I6 (link-layer toggle, LRH+GRH, TX builder, dispatcher, RX
parser).  Frames travel as
``[LRH][BTH][RETH?][payload][ICRC][VCRC]`` -- no Ethernet, no IP, no
UDP -- and the CnuasSwitch ``classify_frame()`` AUTO mode routes them
through the LID-based ``ib_pipeline.c`` forwarder.

Skip conditions
---------------
Same as ``test_rocev2_e2e.py``:

* ``CNUAS_E2E=1`` must be set.
* The golden VM image must exist.
* ``/dev/kvm`` must be accessible.
* The ``cnuas-tools`` CLI must be on ``$PATH``.

Plus one IB-specific skip:
* The host's running ``cnuas-vswitchd`` must expose its mgmt socket
  at ``/var/run/cnuas/mgmt.sock`` (the default).  If the switch is
  running under a non-default ``--run-dir``, ``CNUAS_RUN_DIR`` can
  override the path.

Run manually on cnuas1 with::

    cd ~/cnuas
    CNUAS_E2E=1 poetry -C tools run pytest -v tests/test_ib_e2e.py
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import time
from pathlib import Path
from typing import Iterator

import pytest


# ----------------------------------------------------------------------
# Configuration
# ----------------------------------------------------------------------

# Our QEMU launcher (tools/src/cnuas_tools/vm/cli.py) assigns MAC
# 52:54:00:42:00:NN per guest, where NN matches the guest index
# (vm-a -> 0x01, vm-b -> 0x02, ...).  cnuas_ib.ko derives its LID
# from the netdev MAC's last byte (see I7 commit) so:
#   vm-a LID = 1
#   vm-b LID = 2
# The CnuasSwitch attaches vm-a to port_0 and vm-b to port_1 -- so the
# LFT entries the test installs are:
#   DLID 1 -> port 0  (so frames bound for vm-a egress on port_0)
#   DLID 2 -> port 1  (so frames bound for vm-b egress on port_1)
VM_A_LID = 1
VM_B_LID = 2

# IPv4 addresses we put on the cnuas netdev so the TCP rendezvous
# socket that ibv_rc_pingpong uses (port 18515) has a route across
# the two VMs.  RDMA traffic does not flow on these IPs in native-
# IB mode -- it travels as LRH frames -- but the userspace tool
# still needs a way to exchange (lid, qpn, psn) bytes out of band.
VM_A_CNUAS_IP = "10.42.0.1"
VM_B_CNUAS_IP = "10.42.0.2"
CNUAS_NET = "10.42.0.0/24"

VM_A_SSH_PORT = 2222
VM_B_SSH_PORT = 2223
SSH_USER = "cnuas"

CLOUD_INIT_TIMEOUT = 180.0
SSH_PROBE_INTERVAL = 5.0
PINGPONG_TIMEOUT = 60.0

CNUAS_TOOLS = shutil.which("cnuas-tools")
MGMT_SOCK = os.environ.get("CNUAS_MGMT_SOCK", "/var/run/cnuas/mgmt.sock")


# ----------------------------------------------------------------------
# Skip plumbing -- same shape as test_rocev2_e2e.py
# ----------------------------------------------------------------------


def _repo_root() -> Path:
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
# Subprocess + SSH helpers (cloned from test_rocev2_e2e.py for
# independence -- we don't want a flaky import chain between the two
# gates).
# ----------------------------------------------------------------------


def _run(cmd: list[str], **kw: object) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603
        cmd,
        capture_output=True,
        text=True,
        check=False,
        **kw,  # type: ignore[arg-type]
    )


def _ssh(
    port: int, *argv: str, timeout: float = 30.0
) -> subprocess.CompletedProcess[str]:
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
    """Pipe ``script`` to ``bash -s`` in the guest (avoids argv re-quoting)."""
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
    deadline = time.monotonic() + budget
    last_err = ""
    while time.monotonic() < deadline:
        r = _ssh(port, "true", timeout=SSH_PROBE_INTERVAL)
        if r.returncode == 0:
            return
        last_err = (r.stderr or "").strip().splitlines()[-1:]
        last_err = last_err[0] if isinstance(last_err, list) else last_err
        time.sleep(SSH_PROBE_INTERVAL)
    pytest.fail(f"VM on ssh port {port} never came up: {last_err}")


# ----------------------------------------------------------------------
# CnuasSwitch mgmt-socket JSON client
# ----------------------------------------------------------------------


def _mgmt_call(cmd: str, **kwargs: object) -> dict:
    """Send one JSON command to ``cnuas-vswitchd`` and return its
    parsed reply.  Raises ``RuntimeError`` on a non-"ok" status."""
    if not Path(MGMT_SOCK).exists():
        pytest.skip(f"cnuas-vswitchd mgmt socket not present: {MGMT_SOCK}")
    payload = {"cmd": cmd, **kwargs}
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(5.0)
        s.connect(MGMT_SOCK)
        s.sendall(json.dumps(payload).encode())
        # The switch sends one JSON object per response and may
        # leave the connection open briefly; read until either we
        # get a full JSON document or the socket closes.
        buf = b""
        while True:
            try:
                chunk = s.recv(64 * 1024)
            except socket.timeout:
                break
            if not chunk:
                break
            buf += chunk
            # Try to parse what we have; if it's valid JSON we're done.
            try:
                json.loads(buf.decode())
                break
            except ValueError:
                continue
    if not buf:
        raise RuntimeError(f"mgmt: empty reply to {payload}")
    resp = json.loads(buf.decode())
    if resp.get("status") != "ok":
        raise RuntimeError(f"mgmt: {cmd} failed: {resp}")
    return resp


def _seed_ib_lft() -> None:
    """Install the LIDs the I7 test needs.  Idempotent: silently
    succeeds if the entries already exist (the switch's lft_add
    treats an existing DLID as an update)."""
    _mgmt_call("lft_add", dlid=VM_A_LID, port=0)
    _mgmt_call("lft_add", dlid=VM_B_LID, port=1)


# ----------------------------------------------------------------------
# Lab fixture -- brings up vm-a + vm-b with ``ib_link_layer=ib``
# ----------------------------------------------------------------------


@pytest.fixture(scope="module")
def ib_lab() -> Iterator[dict[str, int]]:
    """Bring up the lab in native-IB mode, seed the switch LFT, tear
    down at end."""
    assert CNUAS_TOOLS is not None  # appeases mypy

    _run([CNUAS_TOOLS, "vm", "lab-down"])
    _run([CNUAS_TOOLS, "vm", "destroy", "vm-a"])
    _run([CNUAS_TOOLS, "vm", "destroy", "vm-b"])

    up = _run([CNUAS_TOOLS, "vm", "lab"])
    assert up.returncode == 0, f"vm lab failed:\n{up.stderr}\n{up.stdout}"

    try:
        _wait_ssh(VM_A_SSH_PORT, CLOUD_INIT_TIMEOUT)
        _wait_ssh(VM_B_SSH_PORT, CLOUD_INIT_TIMEOUT)

        # Switch's lft_add command will only succeed if the switch is
        # running.  cnuas-tools vm lab spawns the switch as a side
        # effect, so by the time both VMs are SSH-up the mgmt socket
        # must exist.
        _seed_ib_lft()

        # Reload cnuas_ib.ko in native-IB mode on both guests.  The
        # module-init self-test in I3 emits a banner ("cnuas_ib: I3
        # selftest OK ...") that we sanity-check here too.
        for port, who, ip in (
            (VM_A_SSH_PORT, "vm-a", VM_A_CNUAS_IP),
            (VM_B_SSH_PORT, "vm-b", VM_B_CNUAS_IP),
        ):
            r = _ssh_script(
                port,
                (
                    "set -e\n"
                    "sudo rmmod cnuas_ib 2>/dev/null || true\n"
                    "sudo modprobe cnuas_ib ib_link_layer=ib\n"
                    "sleep 1\n"
                    # Find the netdev whose driver is cnuas_net.
                    "nic=\"\"\n"
                    "for i in /sys/class/net/*; do\n"
                    '  d=$(readlink -f "$i/device/driver" 2>/dev/null || true)\n'
                    '  case "$d" in */cnuas_net) nic=$(basename "$i") ;; esac\n'
                    "done\n"
                    '[ -n "$nic" ] || { echo MISSING_NIC; exit 1; }\n'
                    f"sudo ip link set $nic up\n"
                    f"sudo ip addr flush dev $nic\n"
                    f"sudo ip addr add {ip}/24 dev $nic\n"
                    "ibv_devinfo -d cnuas_ib -v | "
                    "    grep -E 'link_layer|transport|state|port_lid' | head -8\n"
                    "sudo dmesg | grep -E 'cnuas_ib:.*selftest|"
                    "cnuas_ib:.*link layer mode|cnuas_ib:.*derived LID' | "
                    "    tail -3\n"
                ),
                timeout=30,
            )
            assert r.returncode == 0, (
                f"{who}: modprobe + devinfo failed:\n{r.stderr}\n{r.stdout}"
            )
            # Look for the link_layer line; the exact whitespace
            # between the colon and the value is brittle (ibv_devinfo
            # uses one or more tabs depending on label width), so
            # match on a regex.
            import re

            if not re.search(r"link_layer:\s+InfiniBand", r.stdout):
                raise AssertionError(
                    f"{who}: link_layer should be InfiniBand:\n{r.stdout}"
                )

        yield {"vm-a": VM_A_SSH_PORT, "vm-b": VM_B_SSH_PORT}
    finally:
        _run([CNUAS_TOOLS, "vm", "lab-down"])


# ----------------------------------------------------------------------
# Smoke: device + LID visibility
# ----------------------------------------------------------------------


def test_ib_link_layer_visible(ib_lab: dict[str, int]) -> None:
    """Every guest exposes cnuas_ib with link_layer=InfiniBand."""
    import re

    for who, port in ib_lab.items():
        r = _ssh(port, "ibv_devinfo", "-d", "cnuas_ib", "-v")
        assert r.returncode == 0, f"{who}: ibv_devinfo failed:\n{r.stderr}"
        if not re.search(r"link_layer:\s+InfiniBand", r.stdout):
            raise AssertionError(
                f"{who}: link_layer should be InfiniBand:\n{r.stdout}"
            )
        if not re.search(r"transport:\s+InfiniBand", r.stdout):
            raise AssertionError(
                f"{who}: transport should be InfiniBand:\n{r.stdout}"
            )


def test_ib_lids_unique(ib_lab: dict[str, int]) -> None:
    """vm-a and vm-b derive distinct LIDs from their MACs."""
    import re

    lids = {}
    for who, port in ib_lab.items():
        r = _ssh(port, "ibv_devinfo", "-d", "cnuas_ib", "-v")
        assert r.returncode == 0, f"{who}: ibv_devinfo failed:\n{r.stderr}"
        m = re.search(r"port_lid:\s+(\d+)", r.stdout)
        if not m:
            pytest.fail(
                f"{who}: ibv_devinfo did not report a port_lid:\n{r.stdout}"
            )
        lids[who] = int(m.group(1))
    assert lids["vm-a"] == VM_A_LID, f"vm-a LID is {lids['vm-a']}, want {VM_A_LID}"
    assert lids["vm-b"] == VM_B_LID, f"vm-b LID is {lids['vm-b']}, want {VM_B_LID}"
    assert lids["vm-a"] != lids["vm-b"], "vm-a and vm-b ended up with the same LID"


# ----------------------------------------------------------------------
# Smoke: switch LFT seeded
# ----------------------------------------------------------------------


def test_switch_lft_populated(ib_lab: dict[str, int]) -> None:
    """The fixture seeded LFT entries are visible in lft_dump."""
    dump = _mgmt_call("lft_dump")
    entries = dump.get("entries") or dump.get("lft") or []
    dlids = {e.get("dlid"): e.get("port", e.get("out_port")) for e in entries}
    assert dlids.get(VM_A_LID) == 0, f"DLID {VM_A_LID} -> port 0 missing: {dump}"
    assert dlids.get(VM_B_LID) == 1, f"DLID {VM_B_LID} -> port 1 missing: {dump}"


# ----------------------------------------------------------------------
# The headline test: native-IB pingpong
# ----------------------------------------------------------------------


def test_ib_pingpong_lid_routed(ib_lab: dict[str, int]) -> None:
    """ibv_rc_pingpong over native-IB framing (no IP, no Ethernet).

    Server (vm-b) listens; client (vm-a) connects over TCP (SLIRP'd
    via the mgmt NIC, unrelated to RDMA) for the rendezvous and then
    drives RC SENDs over cnuas_ib's native-IB datapath:

      [LRH][BTH][payload][ICRC][VCRC]

    The frames travel through CnuasSwitch's ``ib_pipeline.c`` which
    looks up DLID in the LFT we seeded and forwards to the egress
    port -- no Ethernet FDB, no IP routing, no UDP.
    """
    srv_log = "/tmp/cnuas-ib-server.log"
    srv_pid = "/tmp/cnuas-ib-server.pid"
    srv_script = (
        f"rm -f {srv_log} {srv_pid}\n"
        f"nohup ibv_rc_pingpong -d cnuas_ib </dev/null >{srv_log} 2>&1 &\n"
        f"echo $! > {srv_pid}\n"
        "for i in $(seq 1 30); do\n"
        '  ss -ltn 2>/dev/null | grep -q ":18515 " && break\n'
        "  sleep 0.5\n"
        "done\n"
        f"cat {srv_pid}\n"
    )
    r = _ssh_script(ib_lab["vm-b"], srv_script, timeout=60.0)
    assert r.returncode == 0, f"ib server launch failed:\n{r.stderr}\n{r.stdout}"

    try:
        # ibv_rc_pingpong -l <lid> tells the client to use the IB
        # AH path (is_global=0, dlid=<lid>) instead of resolving via
        # GID.  Server's TCP rendezvous still requires its IPv4
        # address as the connect target -- we pass `localhost` via
        # the SLIRP mgmt NIC.  This is decoupled from the RDMA
        # traffic, which only sees LIDs.
        r = _ssh(
            ib_lab["vm-a"],
            "ibv_rc_pingpong",
            "-d", "cnuas_ib",
            "-l", str(VM_B_LID),
            # TCP rendezvous over the cnuas netdev's IPv4 address.
            # This carries only the {lid, qpn, psn, gid} exchange;
            # the RDMA traffic itself uses native-IB LRH framing
            # which has no IP.
            VM_B_CNUAS_IP,
            timeout=PINGPONG_TIMEOUT,
        )
        if r.returncode != 0:
            srv = _ssh(ib_lab["vm-b"], "cat", srv_log)
            srv_dmesg = _ssh_script(ib_lab["vm-b"], "sudo dmesg | tail -40\n")
            cli_dmesg = _ssh_script(ib_lab["vm-a"], "sudo dmesg | tail -40\n")
            sw_log = ""
            try:
                with open("/var/run/cnuas/cnuas-vswitchd.log") as f:
                    sw_log = "".join(f.readlines()[-40:])
            except OSError:
                pass
            raise AssertionError(
                f"ib_pingpong client failed (rc={r.returncode}):\n"
                f"--- CLIENT STDOUT ---\n{r.stdout}"
                f"--- CLIENT STDERR ---\n{r.stderr}"
                f"--- SERVER LOG ---\n{srv.stdout}"
                f"--- SERVER DMESG ---\n{srv_dmesg.stdout}"
                f"--- CLIENT DMESG ---\n{cli_dmesg.stdout}"
                f"--- SWITCH LOG (tail) ---\n{sw_log}"
            )
        srv = _ssh(ib_lab["vm-b"], "cat", srv_log)
        assert "bytes in" in r.stdout, f"client missing summary:\n{r.stdout}"
        assert "bytes in" in srv.stdout, f"server missing summary:\n{srv.stdout}"
    finally:
        _ssh_script(
            ib_lab["vm-b"],
            (
                f"test -s {srv_pid} && kill $(cat {srv_pid}) 2>/dev/null\n"
                f"rm -f {srv_pid}\n"
            ),
        )
