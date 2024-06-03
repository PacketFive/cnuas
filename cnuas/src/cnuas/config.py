"""Runtime configuration for the Cnuas control plane.

All settings are environment-driven so the same code runs unchanged on a
developer workstation, a CI agent, or inside a lab VM. Defaults match the paths
used by the existing Cnuas daemons and tools.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _env(name: str, default: str) -> str:
    return os.environ.get(name, default)


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _parse_sleds(raw: str) -> dict[str, str]:
    """Parse ``vm-a=https://host:2444,vm-b=https://host:2445``.

    Entries that are not ``name=url`` are dropped rather than raising, so a
    typo in one machine's entry cannot stop the control plane from starting
    and reporting on every other machine.
    """
    mapping: dict[str, str] = {}
    for item in raw.split(","):
        item = item.strip()
        if not item or "=" not in item:
            continue
        name, _, url = item.partition("=")
        name, url = name.strip(), url.strip()
        if name and url:
            mapping[name] = url
    return mapping


@dataclass
class Settings:
    """Resolved control-plane settings.

    Construct via :meth:`from_env` to honour environment overrides, or pass
    explicit values in tests.
    """

    # CnuasSwitch management socket (JSON + newline framing).
    switch_socket: str = "/var/run/cnuas/mgmt.sock"
    # CnuasLink (GPU fabric) management socket (JSON, no newline on request).
    cnuaslink_socket: str = "/var/run/cnuaslink/mgmt.sock"
    # CnuasGPU sysfs class root and device-node directory.
    gpu_sysfs_root: str = "/sys/class/cnuasgpu"
    gpu_dev_dir: str = "/dev"
    # CnuasNIC / RDMA sysfs class root.
    nic_sysfs_root: str = "/sys/class/infiniband"
    # Command used to drive the VM lifecycle (existing Typer tool).
    vm_tool: list[str] = field(default_factory=lambda: ["cnuas-tools", "vm"])
    # Directory holding per-VM state (``<data_dir>/vms/<name>/state.json``).
    vms_dir: str = ""
    # REST API bind address.
    api_host: str = "0.0.0.0"
    api_port: int = 8080
    # Socket / subprocess timeout in seconds.
    timeout: float = 5.0
    # Blades managed by a sled BMC, as ``vm name -> Redfish base URL``. A blade
    # listed here is powered through its BMC and never started behind its back.
    sled_bmcs: dict[str, str] = field(default_factory=dict)
    sled_user: str = "root"
    sled_password: str = "0penBmc"
    # BMCs ship a self-signed certificate generated on first boot, so the
    # default is not to verify. Turn this on where a real chain is installed.
    sled_verify_tls: bool = False

    @classmethod
    def from_env(cls) -> "Settings":
        run_dir = _env("CNUAS_RUN_DIR", "/var/run/cnuas")
        cnuaslink_run = _env("CNUASLINK_RUN_DIR", "/var/run/cnuaslink")
        vm_tool_env = os.environ.get("CNUAS_VM_TOOL")
        vm_tool = vm_tool_env.split() if vm_tool_env else ["cnuas-tools", "vm"]
        data_dir = os.environ.get("CNUAS_DATA_DIR") or str(
            Path(
                os.environ.get("XDG_DATA_HOME", str(Path.home() / ".local" / "share"))
            )
            / "cnuas"
        )
        return cls(
            switch_socket=_env(
                "CNUAS_SWITCH_SOCKET", str(Path(run_dir) / "mgmt.sock")
            ),
            cnuaslink_socket=_env(
                "CNUAS_CNUASLINK_SOCKET", str(Path(cnuaslink_run) / "mgmt.sock")
            ),
            gpu_sysfs_root=_env("CNUAS_GPU_SYSFS", "/sys/class/cnuasgpu"),
            gpu_dev_dir=_env("CNUAS_GPU_DEV_DIR", "/dev"),
            nic_sysfs_root=_env("CNUAS_NIC_SYSFS", "/sys/class/infiniband"),
            vm_tool=vm_tool,
            vms_dir=_env("CNUAS_VMS_DIR", str(Path(data_dir) / "vms")),
            api_host=_env("CNUAS_API_HOST", "0.0.0.0"),
            api_port=int(_env("CNUAS_API_PORT", "8080")),
            timeout=float(_env("CNUAS_TIMEOUT", "5.0")),
            sled_bmcs=_parse_sleds(_env("CNUAS_SLEDS", "")),
            sled_user=_env("CNUAS_SLED_USER", "root"),
            sled_password=_env("CNUAS_SLED_PASSWORD", "0penBmc"),
            sled_verify_tls=_env_bool("CNUAS_SLED_VERIFY_TLS", False),
        )
