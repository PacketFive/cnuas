"""QEMU-direct VM engine - spawn qemu-system-x86_64 in the background.

This is the v1 engine for Phase 6.2e. It exists because:

  - The Cnuas-patched QEMU exposes ``-device cnuas-vnic`` and
    ``-device cnuasgpu`` which libvirt does not yet have first-class XML
    support for (we'd have to inject them via <qemu:commandline>).
    Direct invocation matches what scripts/vm-manager.sh did and is
    well-understood.
  - Phase 6.3 will add :class:`LibvirtEngine` using python3-libvirt
    once we have the time to author proper machine XML with QEMU
    namespace extensions.

Lifecycle:
  - ``up``: creates the overlay disk if missing, mints the cloud-init
    seed if missing, then spawns qemu daemonised via systemd-run
    --scope --user. The PID is captured into the VmState.
  - ``down``: sends SIGTERM via the QEMU monitor (QMP not used here;
    we just sigkill the PID for v1).
  - ``is_running``: kill -0 the PID.
"""

from __future__ import annotations

import os
import secrets
import signal
import time
from pathlib import Path

from cnuas_tools.config import load_paths
from cnuas_tools.log import get_logger
from cnuas_tools.run import RunError, require, run, which
from cnuas_tools.vm.cloud_init import SeedSpec, build_seed_iso, collect_default_ssh_keys
from cnuas_tools.vm.engine import UpRequest, UpResult, VmEngine
from cnuas_tools.vm.state import VmState, is_running, vm_dir

log = get_logger(__name__)


class QemuDirectEngine(VmEngine):
    """Spawn qemu-system-x86_64 directly, no libvirt."""

    name = "qemu_direct"

    def __init__(self, qemu_binary: Path | None = None) -> None:
        self._qemu = qemu_binary

    # ---- helpers -------------------------------------------------------

    def _qemu_path(self, override: Path | None = None) -> Path:
        """Locate qemu-system-x86_64. Preference order:
        1. UpRequest.qemu_binary explicit override.
        2. Constructor override.
        3. <repo>/qemu/build/qemu-system-x86_64 (Cnuas-patched local build).
        4. /usr/bin/qemu-system-x86_64 (system fallback).
        """
        if override is not None:
            return override
        if self._qemu is not None:
            return self._qemu
        paths = load_paths()
        if paths.repo_root is not None:
            local = (
                paths.repo_root / "qemu" / "build" / "qemu-system-x86_64"
            )
            if local.is_file():
                return local
        sysp = which("qemu-system-x86_64")
        if sysp is None:
            raise FileNotFoundError(
                "qemu-system-x86_64 not found. Build the Cnuas qemu submodule "
                "(`cd qemu && ./configure && make`) or install system qemu."
            )
        return Path(sysp)

    def _ensure_overlay(self, image: Path, overlay: Path) -> None:
        if overlay.is_file():
            return
        log.info("creating overlay disk %s -> %s", image, overlay)
        require("qemu-img")
        overlay.parent.mkdir(parents=True, exist_ok=True)
        run(
            [
                "qemu-img",
                "create",
                "-F",
                "qcow2",
                "-b",
                str(image.resolve()),
                "-f",
                "qcow2",
                str(overlay),
            ]
        )

    def _spawn(self, req: UpRequest, vmdir: Path) -> int:
        """Launch qemu-system-x86_64 daemonised. Return its PID."""
        qemu = self._qemu_path(req.qemu_binary)

        serial_log = vmdir / "serial.log"
        pid_file = vmdir / "qemu.pid"
        monitor_path = vmdir / "monitor.sock"
        if pid_file.exists():
            pid_file.unlink()

        argv: list[str] = [
            str(qemu),
            "-machine",
            "q35,accel=kvm",
            "-cpu",
            "host",
            "-m",
            f"{req.ram_gb}G",
            "-smp",
            str(req.vcpus),
            "-drive",
            f"file={req.overlay_disk},format=qcow2,if=virtio",
            "-drive",
            f"file={req.seed_iso},format=raw,if=virtio,media=cdrom",
            "-netdev",
            f"user,id=mgmt,hostfwd=tcp::{req.ssh_port}-:22",
            "-device",
            "virtio-net-pci,netdev=mgmt",
            # Cnuas vNIC + GPU devices - these require the patched QEMU.
            "-device",
            f"cnuas-vnic,socket_path={req.fabric_socket},mac={req.mac}",
        ]
        for gpu_id in req.gpu_ids:
            argv += ["-device", f"cnuasgpu,gpu_id={gpu_id}"]

        argv += [
            "-monitor",
            f"unix:{monitor_path},server,nowait",
        ]
        if req.sol_socket is not None:
            # The blade's console goes to the sled BMC, which publishes it as
            # Serial over LAN. The BMC owns the socket, so this end is a
            # client; reconnect-ms keeps the blade from dying if the BMC is
            # not up yet, or is restarted under it. logfile keeps serial.log
            # working, so `cnuas-tools vm console` still reads the same
            # stream that obmc-console-client shows.
            argv += [
                "-chardev",
                f"socket,id=sol,path={req.sol_socket},server=off,"
                f"reconnect-ms=1000,logfile={serial_log}",
                "-serial",
                "chardev:sol",
            ]
        else:
            argv += ["-serial", f"file:{serial_log}"]

        argv += [
            "-pidfile",
            str(pid_file),
            "-daemonize",
            "-display",
            "none",
        ]

        log.info("qemu: spawning %s for %s", qemu.name, req.name)
        log.debug("qemu argv: %s", argv)
        try:
            run(argv, capture=False)
        except RunError as e:
            raise RuntimeError(
                f"qemu-system-x86_64 failed to start: {e}\n"
                f"Check {serial_log} and {vmdir} for clues."
            ) from e

        # Read PID from the pidfile.
        for _ in range(20):
            if pid_file.is_file() and pid_file.stat().st_size > 0:
                break
            time.sleep(0.1)
        if not pid_file.is_file():
            raise RuntimeError(f"qemu PID file {pid_file} never appeared")
        try:
            pid = int(pid_file.read_text().strip())
        except ValueError as e:
            raise RuntimeError(f"unreadable qemu PID file {pid_file}: {e}") from e
        return pid

    # ---- VmEngine API --------------------------------------------------

    def up(self, req: UpRequest) -> UpResult:
        paths = load_paths()
        vmdir = vm_dir(paths.data_dir, req.name)
        vmdir.mkdir(parents=True, exist_ok=True)

        # Idempotent: if already running, return the existing state.
        existing = VmState.load(vmdir)
        if existing and is_running(existing):
            log.info(
                "%s already running (pid=%d, ssh_port=%d)",
                req.name,
                existing.pid,
                existing.ssh_port,
            )
            return UpResult(
                pid=existing.pid,
                ssh_port=existing.ssh_port,
                domain_name=existing.domain_name,
            )

        # Stale state cleanup.
        if existing and existing.pid is not None and not is_running(existing):
            log.info(
                "%s had stale state (pid %d gone); refreshing",
                req.name,
                existing.pid,
            )

        # Ensure inputs exist.
        if not req.image_path.is_file():
            raise FileNotFoundError(
                f"golden image not found: {req.image_path}\n"
                f"Run `cnuas-tools image build` first."
            )
        self._ensure_overlay(req.image_path, req.overlay_disk)

        # Generate cloud-init seed once per VM (re-use across restarts).
        if not req.seed_iso.is_file():
            spec = SeedSpec(
                vm_name=req.name,
                instance_id=f"{req.name}-{secrets.token_hex(4)}",
                ssh_authorized_keys=collect_default_ssh_keys(),
            )
            build_seed_iso(spec, vmdir)
            # build_seed_iso writes to <vmdir>/seed.iso by convention.
            # If req.seed_iso is elsewhere, copy it.
            default_iso = vmdir / "seed.iso"
            if default_iso != req.seed_iso:
                import shutil

                req.seed_iso.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(default_iso, req.seed_iso)

        pid = self._spawn(req, vmdir)

        state = VmState(
            name=req.name,
            image_path=str(req.image_path),
            disk_path=str(req.overlay_disk),
            seed_iso_path=str(req.seed_iso),
            ssh_port=req.ssh_port,
            fabric_socket=str(req.fabric_socket),
            gpu_ids=tuple(req.gpu_ids),
            mac=req.mac,
            pid=pid,
            engine=self.name,
        )
        state.save(vmdir)
        log.info("%s up: pid=%d ssh_port=%d", req.name, pid, req.ssh_port)
        return UpResult(pid=pid, ssh_port=req.ssh_port)

    def down(self, name: str, *, force: bool = False) -> None:
        paths = load_paths()
        vmdir = vm_dir(paths.data_dir, name)
        state = VmState.load(vmdir)
        if state is None:
            log.warning("vm %s has no state; nothing to do", name)
            return
        if state.pid is None:
            log.warning("vm %s has no recorded PID", name)
            return
        if not is_running(state):
            log.info("vm %s already stopped", name)
            state.pid = None
            state.save(vmdir)
            return

        sig = signal.SIGKILL if force else signal.SIGTERM
        log.info(
            "sending %s to %s (pid=%d)",
            "SIGKILL" if force else "SIGTERM",
            name,
            state.pid,
        )
        try:
            os.kill(state.pid, sig)
        except ProcessLookupError:
            pass
        # Wait up to 30 s for graceful shutdown when SIGTERM was used.
        if not force:
            for _ in range(60):
                if not is_running(state):
                    break
                time.sleep(0.5)
            else:
                log.warning("vm %s didn't stop in 30 s; sending SIGKILL", name)
                try:
                    os.kill(state.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
        state.pid = None
        state.save(vmdir)

    def is_running(self, name: str) -> bool:
        paths = load_paths()
        vmdir = vm_dir(paths.data_dir, name)
        state = VmState.load(vmdir)
        if state is None:
            return False
        return is_running(state)
