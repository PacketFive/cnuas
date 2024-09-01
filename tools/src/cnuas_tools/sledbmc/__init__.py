"""Sled BMC integration.

A real DC-SCM BMC controls its host through pins: it pulses the power button,
it pulses reset, and it reads back power-good and POST-complete. Cnuas keeps
that shape rather than short-circuiting it, because the point of running real
OpenBMC is that the management path is the real one. What changes is only what
sits on the other side of the pins: a QEMU blade instead of a socket.

The AST2600 GPIO controller in QEMU exposes every pin as a QOM property, so the
host can read what the BMC drives and drive what the BMC reads, both over QMP.
:mod:`cnuas_tools.sledbmc.bridge` sits in that gap and turns pin activity into
blade lifecycle commands.
"""

from __future__ import annotations

from .bridge import BridgeConfig, PinMap, PowerBridge
from .gpio import GpioBackend, QmpGpio
from .qmp import QmpClient, QmpError

__all__ = [
    "BridgeConfig",
    "GpioBackend",
    "PinMap",
    "PowerBridge",
    "QmpClient",
    "QmpError",
    "QmpGpio",
]
