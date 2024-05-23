"""CnuasSwitch (``cnuas-vswitchd``) management adapter.

Wraps the JSON-over-UNIX-socket protocol exposed by the switch daemon and
surfaces all 18 management commands as typed Python methods.
"""

from __future__ import annotations

from typing import Any, Optional

from ..config import Settings
from ..jsonsock import request

COMPONENT = "cnuasswitch"


class SwitchAdapter:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def _cmd(self, payload: dict[str, Any]) -> dict[str, Any]:
        return request(
            self._settings.switch_socket,
            payload,
            component=COMPONENT,
            newline=True,
            timeout=self._settings.timeout,
        )

    # -- ports ---------------------------------------------------------------
    def port_status(self, port: Optional[int] = None) -> dict[str, Any]:
        payload: dict[str, Any] = {"cmd": "port_status"}
        if port is not None:
            payload["port"] = port
        return self._cmd(payload)

    def set_port_mode(self, port: int, mode: str) -> dict[str, Any]:
        return self._cmd({"cmd": "set_port_mode", "port": port, "mode": mode})

    def set_link_state(self, port: int, enabled: bool) -> dict[str, Any]:
        return self._cmd(
            {"cmd": "set_link_state", "port": port, "enabled": enabled}
        )

    # -- DCB -----------------------------------------------------------------
    def set_pfc(
        self, port: int, enabled: bool, priorities: Optional[list[int]] = None
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "cmd": "set_pfc",
            "port": port,
            "enabled": enabled,
        }
        if priorities is not None:
            payload["priorities"] = priorities
        return self._cmd(payload)

    def set_ecn(
        self,
        port: int,
        enabled: bool,
        marking_threshold: Optional[int] = None,
        marking_probability: Optional[int] = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "cmd": "set_ecn",
            "port": port,
            "enabled": enabled,
        }
        if marking_threshold is not None:
            payload["marking_threshold"] = marking_threshold
        if marking_probability is not None:
            payload["marking_probability"] = marking_probability
        return self._cmd(payload)

    def set_ets(self, port: int, bandwidth: list[int]) -> dict[str, Any]:
        return self._cmd(
            {"cmd": "set_ets", "port": port, "bandwidth": bandwidth}
        )

    # -- forwarding tables ---------------------------------------------------
    def fdb_add(self, mac: str, vlan: int, port: int) -> dict[str, Any]:
        return self._cmd(
            {"cmd": "fdb_add", "mac": mac, "vlan": vlan, "port": port}
        )

    def fdb_del(self, mac: str, vlan: int) -> dict[str, Any]:
        return self._cmd({"cmd": "fdb_del", "mac": mac, "vlan": vlan})

    def fdb_dump(self) -> dict[str, Any]:
        return self._cmd({"cmd": "fdb_dump"})

    def lft_add(self, dlid: int, port: int) -> dict[str, Any]:
        return self._cmd({"cmd": "lft_add", "dlid": dlid, "port": port})

    def lft_del(self, dlid: int) -> dict[str, Any]:
        return self._cmd({"cmd": "lft_del", "dlid": dlid})

    def lft_dump(self) -> dict[str, Any]:
        return self._cmd({"cmd": "lft_dump"})

    # -- subnet manager ------------------------------------------------------
    def sm_enable(self) -> dict[str, Any]:
        return self._cmd({"cmd": "sm_enable"})

    def sm_disable(self) -> dict[str, Any]:
        return self._cmd({"cmd": "sm_disable"})

    def sm_trigger(self) -> dict[str, Any]:
        return self._cmd({"cmd": "sm_trigger"})

    def sm_status(self) -> dict[str, Any]:
        return self._cmd({"cmd": "sm_status"})

    # -- telemetry -----------------------------------------------------------
    def telemetry_dump(self) -> dict[str, Any]:
        return self._cmd({"cmd": "telemetry_dump"})

    def telemetry_clear(self) -> dict[str, Any]:
        return self._cmd({"cmd": "telemetry_clear"})
