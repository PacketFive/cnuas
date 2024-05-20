"""CnuasNIC / RDMA adapter, reads InfiniBand device state from sysfs.

Uses the standard ``/sys/class/infiniband/<dev>`` tree that the kernel exposes
for every RDMA device, so it works for the CnuasNIC virtual NIC exactly as it does
for physical hardware, no privileged verbs calls required for read-only state.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..config import Settings
from ..errors import ComponentUnavailable, NotFoundError

COMPONENT = "cnuasnic"


class NicAdapter:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def _root(self) -> Path:
        return Path(self._settings.nic_sysfs_root)

    def _read(self, path: Path) -> str | None:
        try:
            return path.read_text().strip()
        except (FileNotFoundError, OSError):
            return None

    def device_names(self) -> list[str]:
        root = self._root()
        if not root.exists():
            return []
        return sorted(e.name for e in root.iterdir())

    def _port_info(self, dev_dir: Path, port: str) -> dict[str, Any]:
        pdir = dev_dir / "ports" / port
        info: dict[str, Any] = {"port": int(port) if port.isdigit() else port}
        for attr in ("state", "phys_state", "rate", "link_layer"):
            value = self._read(pdir / attr)
            if value is not None:
                info[attr] = value
        counters: dict[str, Any] = {}
        cdir = pdir / "counters"
        if cdir.exists():
            for cfile in sorted(cdir.iterdir()):
                value = self._read(cfile)
                if value is not None and value.isdigit():
                    counters[cfile.name] = int(value)
        if counters:
            info["counters"] = counters
        return info

    def info(self, dev: str) -> dict[str, Any]:
        root = self._root()
        if not root.exists():
            raise ComponentUnavailable(COMPONENT, f"sysfs root {root} not present")
        dev_dir = root / dev
        if not dev_dir.exists():
            raise NotFoundError(f"rdma device {dev} not found")
        record: dict[str, Any] = {"device": dev}
        for attr in ("node_guid", "sys_image_guid", "node_type", "fw_ver"):
            value = self._read(dev_dir / attr)
            if value is not None:
                record[attr] = value
        ports_dir = dev_dir / "ports"
        ports: list[dict[str, Any]] = []
        if ports_dir.exists():
            for port in sorted(p.name for p in ports_dir.iterdir()):
                ports.append(self._port_info(dev_dir, port))
        record["ports"] = ports
        return record

    def list(self) -> list[dict[str, Any]]:
        return [self.info(name) for name in self.device_names()]
