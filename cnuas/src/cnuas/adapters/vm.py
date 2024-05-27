"""VM lifecycle adapter.

Read operations (``list``/``status``) parse the on-disk VM state files written
by ``cnuas-tools vm`` directly, so they work without spawning a subprocess.
State-changing operations (``up``/``down``/``lab``/``destroy``) delegate to the
existing ``cnuas-tools vm`` command so there is a single implementation of the
qemu wiring.

A blade that a sled BMC manages is the exception: its power is the BMC's to
decide, so ``up`` and ``down`` become Redfish resets against that BMC rather
than a ``cnuas-tools vm`` call. Starting such a blade directly would leave
the firmware's state machine believing the host is off while it is plainly
running, and the next thing to reconcile the two would kill it.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

from ..config import Settings
from ..errors import CommandError, ComponentUnavailable, NotFoundError
from .sled import SledAdapter

COMPONENT = "vm"


def _pid_alive(pid: int | None) -> bool:
    if not pid:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


class VmAdapter:
    def __init__(self, settings: Settings, sled: SledAdapter | None = None) -> None:
        self._settings = settings
        self._sled = sled or SledAdapter(settings)

    def _vms_dir(self) -> Path:
        return Path(self._settings.vms_dir)

    def _read_state(self, vm_dir: Path) -> dict[str, Any] | None:
        state_file = vm_dir / "state.json"
        if not state_file.is_file():
            return None
        try:
            return json.loads(state_file.read_text())
        except (ValueError, OSError):
            return None

    def _record(self, state: dict[str, Any]) -> dict[str, Any]:
        pid = state.get("pid")
        return {
            "name": state.get("name"),
            "state": "running" if _pid_alive(pid) else "stopped",
            "pid": pid,
            "ssh_port": state.get("ssh_port"),
            "fabric_socket": state.get("fabric_socket"),
            "gpu_ids": list(state.get("gpu_ids", [])),
            "engine": state.get("engine"),
            # Named, not queried: list() must stay a pure read of local state.
            # Ask the BMC for its own view with the sled endpoints.
            "sled_bmc": self._settings.sled_bmcs.get(str(state.get("name") or "")),
        }

    def list(self) -> list[dict[str, Any]]:
        base = self._vms_dir()
        if not base.is_dir():
            return []
        out: list[dict[str, Any]] = []
        for d in sorted(base.iterdir()):
            if not d.is_dir():
                continue
            state = self._read_state(d)
            if state is not None:
                out.append(self._record(state))
        return out

    def status(self, name: str) -> dict[str, Any]:
        vm_dir = self._vms_dir() / name
        state = self._read_state(vm_dir)
        if state is None:
            raise NotFoundError(f"vm {name} not found")
        return self._record(state)

    # -- state changing, delegated to cnuas-tools ---------------------------
    def _run_tool(self, args: list[str]) -> dict[str, Any]:
        cmd = list(self._settings.vm_tool) + args
        if shutil.which(cmd[0]) is None:
            raise ComponentUnavailable(
                COMPONENT, f"{cmd[0]} not found on PATH"
            )
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=max(self._settings.timeout, 120.0),
            )
        except subprocess.TimeoutExpired as exc:
            raise CommandError(COMPONENT, f"timed out: {exc}") from exc
        if proc.returncode != 0:
            raise CommandError(
                COMPONENT, (proc.stderr or proc.stdout or "").strip()
            )
        return {"stdout": proc.stdout, "stderr": proc.stderr}

    def up(self, name: str, gpus: int = 1) -> dict[str, Any]:
        if self._sled.manages(name):
            # The BMC decides how many pins to pulse and for how long; gpus is
            # a property of the blade's definition, not of pressing its power
            # button, so it has nowhere to go here.
            self._sled.reset(name, "On")
            return {
                "name": name,
                "action": "up",
                "ok": True,
                "via": "sled-bmc",
                "detail": f"Redfish On to {self._sled.endpoint(name)}",
            }
        out = self._run_tool(["up", name, "--gpus", str(gpus)])
        return {"name": name, "action": "up", "ok": True, "detail": out["stdout"].strip()}

    def down(self, name: str, force: bool = False) -> dict[str, Any]:
        if self._sled.manages(name):
            reset_type = "ForceOff" if force else "GracefulShutdown"
            self._sled.reset(name, reset_type)
            return {
                "name": name,
                "action": "down",
                "ok": True,
                "via": "sled-bmc",
                "detail": f"Redfish {reset_type} to {self._sled.endpoint(name)}",
            }
        args = ["down", name]
        if force:
            args.append("--force")
        out = self._run_tool(args)
        return {"name": name, "action": "down", "ok": True, "detail": out["stdout"].strip()}

    def reset(self, name: str, reset_type: str = "ForceRestart") -> dict[str, Any]:
        """Issue a Redfish reset against the blade's sled BMC.

        This is the whole Redfish vocabulary rather than the two verbs ``up``
        and ``down`` cover, so a caller can ask for a graceful restart or a
        power cycle without the control plane inventing its own names for
        them.
        """
        result = self._sled.reset(name, reset_type)
        return {"name": name, **{k: v for k, v in result.items() if k != "vm"}}

    def lab(self) -> dict[str, Any]:
        out = self._run_tool(["lab"])
        return {"name": "lab", "action": "lab", "ok": True, "detail": out["stdout"].strip()}
