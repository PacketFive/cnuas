"""The Cnuas service facade.

A single object that owns every backend adapter. Both the CLI and the REST API
construct a :class:`CnuasService` and call the same methods, guaranteeing the
two front ends never drift apart.
"""

from __future__ import annotations

from typing import Any

from .adapters import (
    GpuAdapter,
    CnuasLinkAdapter,
    NicAdapter,
    SledAdapter,
    SwitchAdapter,
    SystemAdapter,
    VmAdapter,
)
from .config import Settings
from .errors import CnuasError


class CnuasService:
    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or Settings.from_env()
        self.switch = SwitchAdapter(self.settings)
        self.cnuaslink = CnuasLinkAdapter(self.settings)
        self.gpu = GpuAdapter(self.settings)
        self.nic = NicAdapter(self.settings)
        self.sled = SledAdapter(self.settings)
        self.vm = VmAdapter(self.settings, self.sled)
        self.system = SystemAdapter(self.settings)

    def health(self) -> dict[str, Any]:
        """Probe every component and report reachability."""
        components: list[dict[str, Any]] = []

        def probe(name: str, fn: Any) -> None:
            try:
                fn()
                components.append({"component": name, "available": True, "detail": ""})
            except CnuasError as exc:
                components.append(
                    {"component": name, "available": False, "detail": str(exc)}
                )
            except Exception as exc:  # noqa: BLE001
                components.append(
                    {"component": name, "available": False, "detail": str(exc)}
                )

        probe("cnuasswitch", lambda: self.switch.port_status())
        probe("cnuaslink", lambda: self.cnuaslink.version())
        probe("cnuasgpu", lambda: self.gpu.device_ids())
        probe("cnuasnic", lambda: self.nic.device_names())
        probe("vm", lambda: self.vm.list())

        overall = "ok" if all(c["available"] for c in components) else "degraded"
        return {"status": overall, "components": components}

    def inventory(self) -> dict[str, Any]:
        return self.system.inventory(self)

    def versions(self) -> dict[str, str]:
        return self.system.versions()
