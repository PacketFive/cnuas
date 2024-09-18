"""Abstract VM-lifecycle engine.

The CLI calls into a ``VmEngine`` instance; the concrete subclass
decides how to actually bring the guest up.

v1 (Phase 6.2e) ships :class:`QemuDirectEngine` (subprocess-spawn of
``qemu-system-x86_64``), which matches what the legacy
``scripts/vm-manager.sh`` did and lets us reuse the working Cnuas
QEMU device wiring (``-device cnuas-vnic`` + ``-device cnuasgpu,gpu_id=N``).

Phase 6.3 will add :class:`LibvirtEngine` using ``python3-libvirt``;
the abstract surface below stays the same.

The engine is stateless across CLI invocations; persistent per-VM
state lives in :class:`cnuas_tools.vm.state.VmState` on disk.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class UpRequest:
    """Inputs to bring up a single VM."""

    name: str
    image_path: Path  # golden-image qcow2 path
    overlay_disk: Path  # per-VM qcow2 overlay path
    seed_iso: Path  # cloud-init seed ISO
    ssh_port: int  # host port forwarded to guest :22
    fabric_socket: Path  # UNIX socket of the Cnuas switch port
    gpu_ids: Sequence[int] = ()
    vcpus: int = 4
    ram_gb: int = 4
    mac: str = ""
    qemu_binary: Path | None = None  # override qemu-system-x86_64 path
    sol_socket: Path | None = None  # BMC-side UNIX socket for the guest console


@dataclass(frozen=True)
class UpResult:
    """Outcome of bringing up a VM."""

    pid: int | None
    ssh_port: int
    domain_name: str | None = None


class VmEngine(ABC):
    """ABC for VM-lifecycle backends."""

    name: str = ""

    @abstractmethod
    def up(self, req: UpRequest) -> UpResult:
        """Start the VM. Idempotent: if it's already running, return
        the existing state without disrupting the running domain."""

    @abstractmethod
    def down(self, name: str, *, force: bool = False) -> None:
        """Stop the VM. ACPI shutdown by default; ``force=True`` kills
        it instead."""

    @abstractmethod
    def is_running(self, name: str) -> bool:
        """Return True iff the VM is alive on this host."""
