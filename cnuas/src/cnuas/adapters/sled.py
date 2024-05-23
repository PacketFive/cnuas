"""Sled BMC adapter: host power through Redfish rather than around it.

A Cnuas blade is managed by a sled BMC running real OpenBMC firmware, and that
firmware owns the host's power state machine. Starting the blade's QEMU
process directly still produces a running blade, but it produces one the BMC
never asked for: ``x86-power-control`` did not pulse ``POWER_OUT``, so its
state machine stays at ``Off`` while ``PS_PWROK`` reads high, and the next
thing that reconciles the two kills the blade. Anything that owns a blade
therefore has to go through its BMC.

The transport is deliberately ``urllib``. A BMC exposes one small Redfish
action and one property, both of which fit in the standard library, and the
control plane is not worth a new runtime dependency for that. TLS
verification is off by default because a BMC ships a self-signed certificate
it generated on first boot; set ``CNUAS_SLED_VERIFY_TLS=1`` where a real chain
has been installed.
"""

from __future__ import annotations

import base64
import json
import ssl
import urllib.error
import urllib.request
from typing import Any

from ..config import Settings
from ..errors import CommandError, ComponentUnavailable, InvalidRequest, NotFoundError

COMPONENT = "sled"

#: Redfish ``ResetType`` values a Cnuas sled BMC implements. ``GracefulShutdown``
#: is the short press the firmware turns into an ACPI request; ``ForceOff`` is
#: the long hold. ``On`` is rejected by the firmware when the host is already
#: on, so callers should check state first rather than relying on idempotence.
RESET_TYPES = (
    "On",
    "ForceOff",
    "GracefulShutdown",
    "ForceRestart",
    "GracefulRestart",
    "PowerCycle",
)

_SYSTEM_PATH = "/redfish/v1/Systems/system"
_RESET_PATH = f"{_SYSTEM_PATH}/Actions/ComputerSystem.Reset"


class SledAdapter:
    """Talks Redfish to the sled BMC that manages a given blade."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    # -- wiring --------------------------------------------------------------

    def manages(self, vm: str) -> bool:
        """True when a sled BMC is configured for this blade."""
        return vm in self._settings.sled_bmcs

    def endpoint(self, vm: str) -> str:
        try:
            return self._settings.sled_bmcs[vm]
        except KeyError:
            raise NotFoundError(f"no sled BMC configured for vm {vm}") from None

    def list(self) -> list[dict[str, str]]:
        return [
            {"vm": vm, "endpoint": url}
            for vm, url in sorted(self._settings.sled_bmcs.items())
        ]

    # -- transport -----------------------------------------------------------

    def _context(self) -> ssl.SSLContext | None:
        if self._settings.sled_verify_tls:
            return None
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        return ctx

    def _request(
        self, vm: str, path: str, payload: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        url = self.endpoint(vm).rstrip("/") + path
        body = json.dumps(payload).encode() if payload is not None else None
        req = urllib.request.Request(  # noqa: S310 - scheme is operator-supplied config
            url,
            data=body,
            method="POST" if payload is not None else "GET",
        )
        token = base64.b64encode(
            f"{self._settings.sled_user}:{self._settings.sled_password}".encode()
        ).decode()
        req.add_header("Authorization", f"Basic {token}")
        if body is not None:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(  # noqa: S310 - as above
                req, timeout=max(self._settings.timeout, 30.0), context=self._context()
            ) as resp:
                raw = resp.read()
        except urllib.error.HTTPError as exc:
            detail = (exc.read() or b"").decode(errors="replace").strip()
            raise CommandError(
                COMPONENT, f"{url} returned {exc.code}: {detail}"
            ) from exc
        except (urllib.error.URLError, OSError, ssl.SSLError) as exc:
            raise ComponentUnavailable(COMPONENT, f"{url}: {exc}") from exc
        if not raw:
            return {}
        try:
            parsed = json.loads(raw)
        except ValueError:
            return {}
        return parsed if isinstance(parsed, dict) else {}

    # -- operations ----------------------------------------------------------

    def power_state(self, vm: str) -> str:
        """The BMC's view of the host: ``On``, ``Off`` or ``Unknown``."""
        return str(self._request(vm, _SYSTEM_PATH).get("PowerState") or "Unknown")

    def reset(self, vm: str, reset_type: str) -> dict[str, Any]:
        """Ask the BMC to move the host, the way an operator would."""
        if reset_type not in RESET_TYPES:
            raise InvalidRequest(
                f"unsupported ResetType {reset_type!r}; "
                f"expected one of {', '.join(RESET_TYPES)}"
            )
        self._request(vm, _RESET_PATH, {"ResetType": reset_type})
        return {
            "vm": vm,
            "action": "reset",
            "reset_type": reset_type,
            "endpoint": self.endpoint(vm),
            "ok": True,
        }
