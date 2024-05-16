"""Backend adapters wiring the Cnuas control plane to each component."""

from .gpu import GpuAdapter
from .cnuaslink import CnuasLinkAdapter
from .nic import NicAdapter
from .sled import SledAdapter
from .switch import SwitchAdapter
from .system import SystemAdapter
from .vm import VmAdapter

__all__ = [
    "GpuAdapter",
    "CnuasLinkAdapter",
    "NicAdapter",
    "SledAdapter",
    "SwitchAdapter",
    "SystemAdapter",
    "VmAdapter",
]
