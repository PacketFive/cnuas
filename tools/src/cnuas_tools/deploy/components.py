"""Component registry.

The deploy CLI knows about a small fixed set of components. Each
component is identified by a short name (``cnuasnic``, ``cnuasgpu``,
``cnuasswitch``, ``cnuaslink``) and points to its upstream GitHub repo.

The bundle target (Tier 1) is modelled as the synthetic component
``cnuas``.

This module intentionally has no I/O so it can be unit-tested without
network access.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Component:
    """One installable component.

    Attributes:
        name:     short identifier, used on the command line.
        repo:     ``owner/name`` slug on GitHub.
        debs:     filename patterns (glob-like) of .deb assets the
                  Release is expected to ship.  The deploy CLI
                  selects the highest-versioned match per pattern.
        provides: human-readable list of kernel modules + user-space
                  binaries this component installs; surfaced by
                  ``cnuas-tools deploy list``.
        depends:  other components that must be present first.
                  Currently only the bundle target carries deps; all
                  individual components are kernel-version-coupled
                  but not component-coupled.
    """

    name: str
    repo: str
    debs: tuple[str, ...]
    provides: tuple[str, ...]
    depends: tuple[str, ...] = field(default_factory=tuple)
    description: str = ""


CNUAS = Component(
    name="cnuas",
    repo="PacketFive/cnuas",
    debs=(
        "cnuas-nic-modules_*_amd64.deb",
        "cnuas-gpu-modules_*_amd64.deb",
        "cnuas-vswitchd_*_amd64.deb",
        "cnuas-cli_*_all.deb",
        "cnuas-link-cli_*_all.deb",
        "cnuas-libcnuas-provider_*_amd64.deb",
        "cnuas-libcnuasrt_*_amd64.deb",
    ),
    provides=(
        "cnuas_net.ko",
        "cnuas_ib.ko",
        "cnuasgpu.ko",
        "cnuasgpu_host.ko",
        "cnuas-vswitchd",
        "cnuas-cli",
        "cnuaslink-cli",
        "libcnuas-rdmav34.so",
        "libcnuasrt.so",
        "cnuas-vm-vX.Y.Z.qcow2",
    ),
    description="Full Cnuas bundle: kernel + qemu + every component, "
                "all built coherent.",
)


COMPONENTS: dict[str, Component] = {
    "cnuasnic": Component(
        name="cnuasnic",
        repo="PacketFive/CnuasNIC",
        debs=(
            "cnuas-nic-modules_*_amd64.deb",
            "cnuas-libcnuas-provider_*_amd64.deb",
        ),
        provides=("cnuas_net.ko", "cnuas_ib.ko", "libcnuas-rdmav34.so"),
        description="Cnuas RoCE/IB virtual NIC drivers + rdma-core provider.",
    ),
    "cnuasgpu": Component(
        name="cnuasgpu",
        repo="PacketFive/CnuasGPU",
        debs=(
            "cnuas-gpu-modules_*_amd64.deb",
            "cnuas-libcnuasrt_*_amd64.deb",
        ),
        provides=(
            "cnuasgpu.ko",
            "cnuasgpu_host.ko",
            "libcnuasdev.so",
            "libcnuasrt.so",
            "cnuassmi",
        ),
        description="Cnuas virtual GPU: PCI/host drivers + libcnuasdev + libcnuasrt.",
    ),
    "cnuasswitch": Component(
        name="cnuasswitch",
        repo="PacketFive/CnuasSwitch",
        debs=(
            "cnuas-vswitchd_*_amd64.deb",
            "cnuas-cli_*_all.deb",
        ),
        provides=("cnuas-vswitchd", "cnuas-cli"),
        description="Cnuas virtual TOR switch daemon + management CLI.",
    ),
    "cnuaslink": Component(
        name="cnuaslink",
        repo="PacketFive/CnuasLink",
        debs=("cnuas-link-cli_*_all.deb",),
        provides=("cnuaslink-cli",),
        description="GPU interconnect (NVSwitch-equivalent) CLI.",
    ),
}


def get(name: str) -> Component:
    """Look up a component by name. Raises KeyError with a useful
    error message including the list of valid names."""
    if name == "cnuas":
        return CNUAS
    try:
        return COMPONENTS[name]
    except KeyError:
        valid = ", ".join(sorted([*COMPONENTS, "cnuas"]))
        raise KeyError(f"unknown component {name!r}; valid: {valid}") from None
