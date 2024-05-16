"""CnuasLink (``cnuasgpu-link-switchd``) GPU-fabric management adapter.

The CnuasLink daemon uses the same JSON-over-UNIX-socket idea as CnuasSwitch but
expects a bare JSON object with no trailing newline. It exposes 6 commands.
"""

from __future__ import annotations

from typing import Any

from ..config import Settings
from ..jsonsock import request

COMPONENT = "cnuaslink"


class CnuasLinkAdapter:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def _cmd(self, payload: dict[str, Any]) -> dict[str, Any]:
        return request(
            self._settings.cnuaslink_socket,
            payload,
            component=COMPONENT,
            newline=False,
            timeout=self._settings.timeout,
        )

    def port_status(self) -> dict[str, Any]:
        return self._cmd({"cmd": "port_status"})

    def gpu_fdb_dump(self) -> dict[str, Any]:
        return self._cmd({"cmd": "gpu_fdb_dump"})

    def telemetry_dump(self) -> dict[str, Any]:
        return self._cmd({"cmd": "telemetry_dump"})

    def telemetry_clear(self) -> dict[str, Any]:
        return self._cmd({"cmd": "telemetry_clear"})

    def set_link_state(self, port: int, enabled: bool) -> dict[str, Any]:
        return self._cmd(
            {"cmd": "set_link_state", "port": port, "enabled": enabled}
        )

    def version(self) -> dict[str, Any]:
        return self._cmd({"cmd": "version"})
