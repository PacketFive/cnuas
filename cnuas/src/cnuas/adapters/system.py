"""System-level adapter, cross-component inventory, health, and versions."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

from ..config import Settings

COMPONENT = "system"

# Git repositories that carry a component version tag, resolved with
# ``git describe`` relative to the superproject root.
_VERSION_REPOS = {
    "cnuas": ".",
    "cnuasnic": "src/cnuasnic",
    "cnuasswitch": "src/cnuasswitch",
    "cnuasgpu": "src/cnuasgpu",
    "cnuaslink": "src/cnuaslink",
    "kernel": "linux",
    "qemu": "qemu",
}


def _repo_root() -> Path:
    # cnuas/src/cnuas/adapters/system.py -> repo root is parents[4].
    return Path(__file__).resolve().parents[4]


class SystemAdapter:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def versions(self) -> dict[str, str]:
        root = _repo_root()
        out: dict[str, str] = {}
        for name, rel in _VERSION_REPOS.items():
            path = root / rel
            if not (path / ".git").exists() and not (root / ".git").exists():
                out[name] = "unknown"
                continue
            try:
                result = subprocess.run(
                    ["git", "-C", str(path), "describe", "--tags", "--always", "--dirty"],
                    capture_output=True,
                    text=True,
                    timeout=self._settings.timeout,
                )
                out[name] = result.stdout.strip() if result.returncode == 0 else "unknown"
            except (OSError, subprocess.TimeoutExpired):
                out[name] = "unknown"
        return out

    def inventory(self, service: "Any") -> dict[str, Any]:
        """Best-effort snapshot of every reachable component."""
        inv: dict[str, Any] = {"switch": None, "cnuaslink": None, "gpus": [], "nics": [], "vms": []}
        try:
            inv["switch"] = service.switch.port_status()
        except Exception as exc:  # noqa: BLE001 - inventory is best-effort
            inv["switch"] = {"available": False, "detail": str(exc)}
        try:
            inv["cnuaslink"] = service.cnuaslink.port_status()
        except Exception as exc:  # noqa: BLE001
            inv["cnuaslink"] = {"available": False, "detail": str(exc)}
        try:
            inv["gpus"] = service.gpu.list()
        except Exception as exc:  # noqa: BLE001
            inv["gpus"] = {"available": False, "detail": str(exc)}
        try:
            inv["nics"] = service.nic.list()
        except Exception as exc:  # noqa: BLE001
            inv["nics"] = {"available": False, "detail": str(exc)}
        try:
            inv["vms"] = service.vm.list()
        except Exception as exc:  # noqa: BLE001
            inv["vms"] = {"available": False, "detail": str(exc)}
        inv["versions"] = self.versions()
        return inv
