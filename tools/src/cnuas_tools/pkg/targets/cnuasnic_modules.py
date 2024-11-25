"""``cnuas-nic-modules`` - pre-built cnuas_net.ko + cnuas_ib.ko.

Replaces the deprecated ``cnuas-nic-dkms`` target.
"""

from __future__ import annotations

from cnuas_tools.pkg.kmod import KModSpec, build_kmod_deb, find_built_kernel
from cnuas_tools.pkg.targets import BuildContext, BuildResult, Target, register


class CnuasNicModulesTarget(Target):
    name = "cnuas-nic-modules"
    description = "CnuasNIC kernel modules (cnuas_net + cnuas_ib, pre-built)"

    @property
    def version(self) -> str:
        return "0.1.0"

    @property
    def architecture(self) -> str:
        return "amd64"

    def build(self, ctx: BuildContext) -> BuildResult:
        spec = KModSpec(
            deb_name=self.name,
            version=self.version,
            description="CnuasNIC virtual NIC + IB driver (pre-built)",
            long_description=(
                "PacketFive CnuasNIC kernel modules, compiled against the "
                "matching Cnuas-pinned Linux 6.12.0-cnuas kernel.\n"
                "\n"
                "Provides:\n"
                "  cnuas_net.ko - Ethernet/RoCE virtual NIC bound to the "
                "Cnuas switch.\n"
                "  cnuas_ib.ko - InfiniBand verbs provider implementing "
                "the Cnuas-emulated HCA (RDMA_DRIVER_CNUAS).\n"
                "\n"
                "Both bind to the QEMU cnuas-vnic PCI device emitted by the "
                "patched QEMU build."
            ),
            source_dir=ctx.repo_root / "src" / "cnuasnic" / "kernel",
            modules=("cnuas_net", "cnuas_ib"),
            load_at_boot=("cnuas_net", "cnuas_ib"),
        )
        kernel_dir = find_built_kernel(ctx.repo_root)
        deb = build_kmod_deb(spec, kernel_dir, ctx.staging_root, ctx.out_dir)
        return BuildResult(self.name, self.version, (deb,))


register(CnuasNicModulesTarget())
