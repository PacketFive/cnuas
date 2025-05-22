# SPDX-License-Identifier: Apache-2.0
"""How much host a given number of emulated racks needs.

The facility model in :mod:`cnuas_facility.power` answers what a datacentre
draws. This module answers the other question: what it takes to run the
emulation of one on real machines.

The costs here are the marginal cost of adding a rack, measured on a running
Cnuas deployment rather than estimated:

===========================  ========  ==================================
Component                    Resident  Note
===========================  ========  ==================================
``cnuas-vswitchd``             8 MiB   one per rack, 8 fabric ports
``cnuasgpu-link-switchd``      2 MiB   one per rack
``orv3_shelfd``                3 MiB   one per deployment, all racks
Rack UI                       45 MiB   one per deployment
Service processor            1.5 GiB   QEMU AST2600 declared at 1 GiB
===========================  ========  ==================================

The dominant cost is the sleds. A sled is a QEMU guest carrying an emulated
CnuasGPU whose device memory is backed by host RAM, so the host holds the
guest RAM and the device memory at the same time, plus the emulator's own
working set.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

# --- Measured costs --------------------------------------------------------

VSWITCHD_GIB = 8 / 1024.0
CNUASLINK_GIB = 2 / 1024.0
SHELFD_GIB = 3 / 1024.0
RACKUI_GIB = 45 / 1024.0

#: QEMU's own working set on top of what a guest declares. An emulated AST2600
#: declared at 1 GiB is resident at about 1.5 GiB.
VM_OVERHEAD_GIB = 0.5

#: A service processor image is 64 MiB of flash and the machine is declared at
#: 1 GiB of RAM.
BMC_RAM_GIB = 1.0
BMC_DISK_GIB = 0.0625

#: Left for the operating system, the page cache and the tooling.
HOST_RESERVE_GIB = 4.0

#: The golden sled image and the build products a deployment needs before any
#: rack exists.
BASE_DISK_GIB = 30.0

#: Fabric ports on one Cnuas virtual switch, which is what caps a rack at
#: eight sleds. See ``CNUAS_NUM_FABRIC_PORTS`` in ``cnuas_common.h``.
SLEDS_PER_RACK_MAX = 8


@dataclass(frozen=True)
class HostSpec:
    """A machine that is available to run emulation."""

    cores: int = 16
    ram_gib: float = 64.0
    disk_gib: float = 500.0
    kvm: bool = True
    label: str = "host"

    def usable_ram_gib(self) -> float:
        return max(0.0, self.ram_gib - HOST_RESERVE_GIB)


@dataclass(frozen=True)
class SledSpec:
    """One emulated blade."""

    guest_ram_gib: float = 4.0
    devmem_gib: float = 0.25
    vcpus: int = 4
    disk_gib: float = 12.0

    def ram_gib(self) -> float:
        return self.guest_ram_gib + self.devmem_gib + VM_OVERHEAD_GIB


@dataclass(frozen=True)
class RackShape:
    """What one emulated rack is made of."""

    sleds: int = 8
    sled: SledSpec = field(default_factory=SledSpec)
    #: Run OpenBMC on each sled as well as the rack management controller.
    #: Off by default, because the firmware is only needed when the
    #: demonstration or the test is about the firmware.
    sled_bmcs: bool = False

    def effective_sleds(self) -> int:
        return min(self.sleds, SLEDS_PER_RACK_MAX)

    def ram_gib(self) -> float:
        n = self.effective_sleds()
        ram = n * self.sled.ram_gib() + VSWITCHD_GIB + CNUASLINK_GIB
        if self.sled_bmcs:
            ram += n * (BMC_RAM_GIB + VM_OVERHEAD_GIB)
        return ram

    def vcpus(self) -> int:
        return self.effective_sleds() * self.sled.vcpus

    def disk_gib(self) -> float:
        n = self.effective_sleds()
        disk = n * self.sled.disk_gib
        if self.sled_bmcs:
            disk += n * BMC_DISK_GIB
        return disk


@dataclass(frozen=True)
class Deployment:
    """Fixed cost of a Cnuas instance, before any rack is added."""

    #: One rack management controller per instance, reading the power shelf.
    rmc: bool = True

    def ram_gib(self) -> float:
        ram = SHELFD_GIB + RACKUI_GIB
        if self.rmc:
            ram += BMC_RAM_GIB + VM_OVERHEAD_GIB
        return ram

    def disk_gib(self) -> float:
        return BASE_DISK_GIB + (BMC_DISK_GIB if self.rmc else 0.0)

    def vcpus(self) -> int:
        return 1


@dataclass(frozen=True)
class Capacity:
    """What one host can carry, and what stops it carrying more."""

    racks: int
    limited_by: str
    ram_gib_per_rack: float
    vcpus_per_rack: int
    disk_gib_per_rack: float
    ram_headroom_gib: float
    cpu_oversubscription: float

    def as_dict(self) -> dict[str, Any]:
        return {
            "racks": self.racks,
            "limited_by": self.limited_by,
            "ram_gib_per_rack": round(self.ram_gib_per_rack, 2),
            "vcpus_per_rack": self.vcpus_per_rack,
            "disk_gib_per_rack": round(self.disk_gib_per_rack, 2),
            "ram_headroom_gib": round(self.ram_headroom_gib, 2),
            "cpu_oversubscription": round(self.cpu_oversubscription, 2),
        }


def host_capacity(
    host: HostSpec,
    rack: RackShape | None = None,
    deployment: Deployment | None = None,
    *,
    cpu_oversubscription: float = 4.0,
) -> Capacity:
    """Racks one host can carry, and the resource that runs out first.

    ``cpu_oversubscription`` is how many guest vCPUs are allowed per host
    core. Emulated sleds spend most of their time idle, so a ratio above one
    is normal. Drive it to 1.0 when every sled is expected to be busy at the
    same time.
    """
    rack = rack or RackShape()
    deployment = deployment or Deployment()

    ram_per_rack = rack.ram_gib()
    vcpus_per_rack = rack.vcpus()
    disk_per_rack = rack.disk_gib()

    ram_left = host.usable_ram_gib() - deployment.ram_gib()
    disk_left = host.disk_gib - deployment.disk_gib()
    cores_left = host.cores - deployment.vcpus() / cpu_oversubscription

    by_ram = int(ram_left // ram_per_rack) if ram_per_rack > 0 else 0
    by_disk = int(disk_left // disk_per_rack) if disk_per_rack > 0 else 0
    by_cpu = (
        int((cores_left * cpu_oversubscription) // vcpus_per_rack)
        if vcpus_per_rack > 0
        else 0
    )

    limits = {"memory": by_ram, "disk": by_disk, "cpu": by_cpu}
    racks = max(0, min(limits.values()))
    limited_by = min(limits, key=lambda k: limits[k])

    return Capacity(
        racks=racks,
        limited_by=limited_by,
        ram_gib_per_rack=ram_per_rack,
        vcpus_per_rack=vcpus_per_rack,
        disk_gib_per_rack=disk_per_rack,
        ram_headroom_gib=max(0.0, ram_left - racks * ram_per_rack),
        cpu_oversubscription=cpu_oversubscription,
    )


@dataclass(frozen=True)
class Fleet:
    """What it takes to reach a target rack count."""

    target_racks: int
    racks_per_host: int
    hosts: int
    racks_delivered: int
    limited_by: str
    total_ram_gib: float
    total_cores: int
    total_disk_gib: float

    def as_dict(self) -> dict[str, Any]:
        return {
            "target_racks": self.target_racks,
            "racks_per_host": self.racks_per_host,
            "hosts": self.hosts,
            "racks_delivered": self.racks_delivered,
            "limited_by": self.limited_by,
            "total_ram_gib": round(self.total_ram_gib, 1),
            "total_cores": self.total_cores,
            "total_disk_gib": round(self.total_disk_gib, 1),
        }


def fleet_for_racks(
    target_racks: int,
    host: HostSpec,
    rack: RackShape | None = None,
    deployment: Deployment | None = None,
    *,
    cpu_oversubscription: float = 4.0,
) -> Fleet:
    """Hosts needed for ``target_racks``, each running its own Cnuas instance.

    Racks are not split across hosts, so every host carries the fixed cost of
    an instance. The instances are joined into one datacentre through their
    switch uplinks.
    """
    capacity = host_capacity(
        host, rack, deployment, cpu_oversubscription=cpu_oversubscription
    )
    per_host = capacity.racks
    if per_host <= 0:
        return Fleet(
            target_racks=target_racks,
            racks_per_host=0,
            hosts=0,
            racks_delivered=0,
            limited_by=capacity.limited_by,
            total_ram_gib=0.0,
            total_cores=0,
            total_disk_gib=0.0,
        )
    hosts = -(-target_racks // per_host)
    return Fleet(
        target_racks=target_racks,
        racks_per_host=per_host,
        hosts=hosts,
        racks_delivered=hosts * per_host,
        limited_by=capacity.limited_by,
        total_ram_gib=hosts * host.ram_gib,
        total_cores=hosts * host.cores,
        total_disk_gib=hosts * host.disk_gib,
    )


def model() -> dict[str, Any]:
    """The constants, for a client that does the arithmetic itself."""
    return {
        "vswitchd_gib": VSWITCHD_GIB,
        "cnuaslink_gib": CNUASLINK_GIB,
        "shelfd_gib": SHELFD_GIB,
        "rackui_gib": RACKUI_GIB,
        "vm_overhead_gib": VM_OVERHEAD_GIB,
        "bmc_ram_gib": BMC_RAM_GIB,
        "bmc_disk_gib": BMC_DISK_GIB,
        "host_reserve_gib": HOST_RESERVE_GIB,
        "base_disk_gib": BASE_DISK_GIB,
        "sleds_per_rack_max": SLEDS_PER_RACK_MAX,
        "sled_defaults": {
            "guest_ram_gib": SledSpec().guest_ram_gib,
            "devmem_gib": SledSpec().devmem_gib,
            "vcpus": SledSpec().vcpus,
            "disk_gib": SledSpec().disk_gib,
        },
    }
