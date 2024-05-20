"""CnuasGPU adapter, reads device inventory from sysfs and ``CNUASGPU_IOC_INFO``.

Device enumeration works from ``/sys/class/cnuasgpu/cnuasgpuN`` sysfs attributes,
which is safe to call from an unprivileged control plane. When the character
device ``/dev/cnuasgpuN`` is openable, a real ``CNUASGPU_IOC_INFO`` ioctl is issued to
fetch the full device descriptor.
"""

from __future__ import annotations

import ctypes
import fcntl
import os
import struct
from pathlib import Path
from typing import Any

from ..config import Settings
from ..errors import ComponentUnavailable, NotFoundError

COMPONENT = "cnuasgpu"

# _IOC(dir, type, nr, size) for the asm-generic ABI used on x86-64.
_IOC_NRBITS = 8
_IOC_TYPEBITS = 8
_IOC_SIZEBITS = 14
_IOC_NRSHIFT = 0
_IOC_TYPESHIFT = _IOC_NRSHIFT + _IOC_NRBITS
_IOC_SIZESHIFT = _IOC_TYPESHIFT + _IOC_TYPEBITS
_IOC_DIRSHIFT = _IOC_SIZESHIFT + _IOC_SIZEBITS
_IOC_READ = 2

# struct cnuasgpu_info: u32 gpu_id, sm_count, lanes_per_sm, tensor_size;
#                    u64 devmem_size, devmem_used; u32 fw_version, revision;
_INFO_FMT = "<IIIIQQII"
_INFO_SIZE = struct.calcsize(_INFO_FMT)
_CNUASGPU_IOCTL_BASE = ord("H")


def _ior(nr: int, size: int) -> int:
    return (
        (_IOC_READ << _IOC_DIRSHIFT)
        | (_CNUASGPU_IOCTL_BASE << _IOC_TYPESHIFT)
        | (nr << _IOC_NRSHIFT)
        | (size << _IOC_SIZESHIFT)
    )


CNUASGPU_IOC_INFO = _ior(0, _INFO_SIZE)


class GpuAdapter:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def _sysfs_root(self) -> Path:
        return Path(self._settings.gpu_sysfs_root)

    def _read_attr(self, dev_dir: Path, name: str) -> int | None:
        try:
            return int((dev_dir / name).read_text().strip())
        except (FileNotFoundError, ValueError, OSError):
            return None

    def device_ids(self) -> list[int]:
        root = self._sysfs_root()
        if not root.exists():
            return []
        ids: list[int] = []
        for entry in sorted(root.iterdir()):
            name = entry.name
            if name.startswith(COMPONENT) and name[len(COMPONENT):].isdigit():
                ids.append(int(name[len(COMPONENT):]))
        return sorted(ids)

    def _ioctl_info(self, gpu_id: int) -> dict[str, Any] | None:
        dev = Path(self._settings.gpu_dev_dir) / f"cnuasgpu{gpu_id}"
        if not dev.exists():
            return None
        try:
            fd = os.open(str(dev), os.O_RDWR)
        except OSError:
            return None
        try:
            buf = ctypes.create_string_buffer(_INFO_SIZE)
            fcntl.ioctl(fd, CNUASGPU_IOC_INFO, buf, True)
            (
                gid,
                sm_count,
                lanes_per_sm,
                tensor_size,
                devmem_size,
                devmem_used,
                fw_version,
                revision,
            ) = struct.unpack(_INFO_FMT, buf.raw)
            return {
                "gpu_id": gid,
                "sm_count": sm_count,
                "lanes_per_sm": lanes_per_sm,
                "tensor_size": tensor_size,
                "devmem_size": devmem_size,
                "devmem_used": devmem_used,
                "fw_version": fw_version,
                "revision": revision,
            }
        except OSError:
            return None
        finally:
            os.close(fd)

    def info(self, gpu_id: int) -> dict[str, Any]:
        root = self._sysfs_root()
        dev_dir = root / f"cnuasgpu{gpu_id}"
        if not root.exists():
            raise ComponentUnavailable(
                COMPONENT, f"sysfs root {root} not present"
            )
        if not dev_dir.exists():
            raise NotFoundError(f"gpu {gpu_id} not found")
        record: dict[str, Any] = {"gpu_id": gpu_id}
        ioctl_info = self._ioctl_info(gpu_id)
        if ioctl_info:
            record.update(ioctl_info)
            record["source"] = "ioctl"
        else:
            record["source"] = "sysfs"
        # sysfs attributes are always merged in as the live counters.
        for attr in ("devmem_used", "link_up", "link_rx_ready"):
            value = self._read_attr(dev_dir, attr)
            if value is not None:
                record[attr] = value
        return record

    def list(self) -> list[dict[str, Any]]:
        return [self.info(i) for i in self.device_ids()]

    def link_status(self, gpu_id: int) -> dict[str, Any]:
        record = self.info(gpu_id)
        return {
            "gpu_id": gpu_id,
            "link_up": record.get("link_up", 0),
            "link_rx_ready": record.get("link_rx_ready", 0),
        }
