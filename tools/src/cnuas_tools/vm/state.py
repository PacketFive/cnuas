"""Per-VM persistent state on disk.

Each managed VM has a directory under :func:`Paths.vms_dir`:

    <data_dir>/vms/<name>/
        state.json        # this module's serialization
        disk.qcow2        # overlay over the golden image
        seed.iso          # cloud-init NoCloud seed
        domain.xml        # rendered libvirt domain (when libvirt engine used)
        qemu.pid          # PID of the qemu-system process (qemu-direct engine)
        serial.log        # serial console log

The state file is the single source of truth between ``vm`` subcommand
invocations. It is rewritten atomically.
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any


@dataclass
class VmState:
    """Persistent state for one VM."""

    name: str
    image_path: str  # golden image path
    disk_path: str  # overlay disk
    seed_iso_path: str
    ssh_port: int
    fabric_socket: str
    gpu_ids: tuple[int, ...] = ()
    mac: str = ""
    pid: int | None = None
    domain_name: str | None = None  # libvirt domain name when applicable

    # Engine that created this VM ("qemu_direct" or "libvirt").
    engine: str = "qemu_direct"

    # Mutable extras.
    notes: dict[str, str] = field(default_factory=dict)

    # ---- (de)serialisation -------------------------------------------------

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        # Tuples become lists in JSON.
        d["gpu_ids"] = list(self.gpu_ids)
        return d

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> VmState:
        kwargs = {f.name: d.get(f.name) for f in fields(cls) if f.name in d}
        if "gpu_ids" in kwargs and kwargs["gpu_ids"] is not None:
            kwargs["gpu_ids"] = tuple(kwargs["gpu_ids"])
        return cls(**kwargs)  # type: ignore[arg-type]

    # ---- disk I/O ----------------------------------------------------------

    @staticmethod
    def path_for(vm_dir: Path) -> Path:
        return vm_dir / "state.json"

    def save(self, vm_dir: Path) -> None:
        vm_dir.mkdir(parents=True, exist_ok=True)
        path = self.path_for(vm_dir)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(self.to_dict(), indent=2, sort_keys=True) + "\n")
        os.replace(tmp, path)

    @classmethod
    def load(cls, vm_dir: Path) -> VmState | None:
        path = cls.path_for(vm_dir)
        if not path.is_file():
            return None
        return cls.from_dict(json.loads(path.read_text()))


def vm_dir(data_dir: Path, name: str) -> Path:
    """Return the per-VM state directory."""
    return data_dir / "vms" / name


def is_running(state: VmState) -> bool:
    """Return True if the recorded PID is still a live process."""
    if state.pid is None:
        return False
    try:
        os.kill(state.pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        # Process exists but is owned by someone else; treat as running.
        return True
    return True
