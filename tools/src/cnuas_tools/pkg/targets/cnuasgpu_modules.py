"""``cnuas-gpu-modules`` - pre-built CnuasGPU modules for 6.12.0-cnuas.

Replaces the deprecated ``cnuas-gpu-dkms`` target. The PCI module is
auto-loaded in the guest image. The optional host character-device module is
packaged but loaded explicitly so its memory and queue policy can be selected
through module parameters.
"""

from __future__ import annotations

from cnuas_tools.pkg.kmod import KModSpec, build_kmod_deb, find_built_kernel
from cnuas_tools.pkg.targets import BuildContext, BuildResult, Target, register


class CnuasGpuModulesTarget(Target):
    name = "cnuas-gpu-modules"
    description = "CnuasGPU PCI and host kernel modules (6.12.0-cnuas)"

    @property
    def version(self) -> str:
        return "0.2.0"

    @property
    def architecture(self) -> str:
        return "amd64"

    def build(self, ctx: BuildContext) -> BuildResult:
        spec = KModSpec(
            deb_name=self.name,
            version=self.version,
            description="CnuasGPU PCIe and host character-device drivers (pre-built)",
            long_description=(
                "PacketFive CnuasGPU kernel drivers, compiled against "
                "the matching Cnuas-pinned Linux 6.12.0-cnuas kernel.\n"
                "\n"
                "cnuasgpu.ko provides /dev/cnuasgpuN for QEMU PCIe devices. "
                "cnuasgpu_host.ko optionally provides /dev/cnuasgpu_hostN "
                "without QEMU, with configurable zero-copy mappings, pinned "
                "allocations, DMA-BUF sharing, and asynchronous queues."
            ),
            source_dir=ctx.repo_root / "src" / "cnuasgpu" / "driver",
            modules=("cnuasgpu", "cnuasgpu_host"),
            load_at_boot=("cnuasgpu",),
        )
        kernel_dir = find_built_kernel(ctx.repo_root)
        deb = build_kmod_deb(spec, kernel_dir, ctx.staging_root, ctx.out_dir)
        return BuildResult(self.name, self.version, (deb,))


register(CnuasGpuModulesTarget())
