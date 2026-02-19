"""``cnuas-libcnuas-provider`` - userspace rdma-core provider for Cnuas.

Ships:
  - ``/usr/lib/x86_64-linux-gnu/libibverbs/libcnuas-rdmav34.so``
  - ``/etc/libibverbs.d/cnuas.driver``

The provider source (``src/cnuasnic/rdma-core/cnuas.c``) uses
``VERBS_DRIVER_ID(RDMA_DRIVER_CNUAS)`` so libibverbs matches it
against the kernel device by driver_id (the RDMA-canonical way).
That requires:

* The provider-internal ABI header ``<infiniband/driver.h>`` (not
  shipped by Debian's ``libibverbs-dev``).
* The enum value ``RDMA_DRIVER_CNUAS`` from our patched kernel
  uAPI header.

We don't add rdma-core as a Cnuas git submodule because:

* It's a build-time dependency only; the produced .deb depends on
  ``libibverbs1`` (runtime), not rdma-core sources.
* Every contributor would have to clone ~14 MB of rdma-core sources
  even if they never touch the userspace provider.

Instead we cache rdma-core sources under ``$CNUAS_CACHE_DIR``
(``~/.cache/cnuas/rdma-core-v50.0/`` by default), cloning on first
build and reusing thereafter.  Pinned to ``v50.0`` to match Ubuntu
24.04's libibverbs1 runtime ABI.

Before running cmake we overlay our patched kernel uAPI header
(``linux/include/uapi/rdma/ib_user_ioctl_verbs.h`` from the Cnuas
``linux/`` submodule) on top of rdma-core's bundled copy so the
generated headers expose ``RDMA_DRIVER_CNUAS``.  That's the same
synchronisation problem rdma-core itself solves with periodic
kernel-header refresh PRs; we just do it eagerly at build time.
"""

from __future__ import annotations

import shutil
from pathlib import Path

from cnuas_tools.log import get_logger
from cnuas_tools.pkg.binary import BinaryDebSpec, assemble_binary_deb
from cnuas_tools.pkg.targets import BuildContext, BuildResult, Target, register
from cnuas_tools.run import run

log = get_logger(__name__)

LIBIBVERBS_DIR = "/usr/lib/x86_64-linux-gnu/libibverbs"
DRIVERS_D = "/etc/libibverbs.d"
RDMA_CORE_VERSION = "v50.0"
RDMA_CORE_REPO = "https://github.com/linux-rdma/rdma-core.git"
KERNEL_UAPI_HEADER = "kernel-headers/rdma/ib_user_ioctl_verbs.h"


class LibcnuasProviderTarget(Target):
    name = "cnuas-libcnuas-provider"
    description = "Cnuas rdma-core userspace provider (libcnuas-rdmav34.so)"

    @property
    def version(self) -> str:
        return "0.2.0"

    @property
    def architecture(self) -> str:
        return "amd64"

    def _preflight(self, ctx: BuildContext) -> None:
        tools = ("cmake", "ninja", "gcc", "git", "make")
        missing = [t for t in tools if shutil.which(t) is None]
        if missing:
            raise FileNotFoundError(
                "missing build-host tools: "
                + ", ".join(missing)
                + "\n\nOn Ubuntu/Debian install them with:\n"
                + "    sudo apt-get install -y cmake ninja-build "
                + "libibverbs-dev gcc git make pkg-config\n"
            )
        if not Path("/usr/include/infiniband/verbs.h").is_file():
            raise FileNotFoundError(
                "missing /usr/include/infiniband/verbs.h\n"
                "    sudo apt-get install -y libibverbs-dev\n"
            )
        local_uapi = (
            ctx.repo_root / "linux" / "include" / "uapi" / "rdma" / "ib_user_ioctl_verbs.h"
        )
        if not local_uapi.is_file():
            raise FileNotFoundError(
                f"missing kernel uAPI header at {local_uapi}\n"
                "    git submodule update --init linux\n"
            )

    def _rdma_core_dir(self, ctx: BuildContext) -> Path:
        return ctx.paths.cache_dir / f"rdma-core-{RDMA_CORE_VERSION}"

    def _ensure_rdma_core(self, ctx: BuildContext) -> Path:
        src = self._rdma_core_dir(ctx)
        if (src / "CMakeLists.txt").is_file():
            log.debug("rdma-core %s already cached at %s", RDMA_CORE_VERSION, src)
            return src
        src.parent.mkdir(parents=True, exist_ok=True)
        log.info(
            "cloning rdma-core %s -> %s (one-time, ~14 MB)",
            RDMA_CORE_VERSION,
            src,
        )
        run(
            [
                "git",
                "clone",
                "--depth=1",
                "--branch",
                RDMA_CORE_VERSION,
                RDMA_CORE_REPO,
                str(src),
            ]
        )
        return src

    def _overlay_kernel_uapi(self, ctx: BuildContext, src: Path) -> None:
        """Replace rdma-core's bundled uAPI header with our patched copy.

        rdma-core v50.0 predates our RDMA_DRIVER_CNUAS addition; if
        we let cmake use the bundled header the resulting provider
        compiles against a non-existent enum value (silently treated
        as 0 = RDMA_DRIVER_UNKNOWN, so the netlink match fails at run
        time and ibv_devices reports an empty list).  Overlay our
        kernel-side copy so the regenerated headers expose
        RDMA_DRIVER_CNUAS with the same numeric value the kernel
        uses.
        """
        ours = ctx.repo_root / "linux" / "include" / "uapi" / "rdma" / "ib_user_ioctl_verbs.h"
        target = src / KERNEL_UAPI_HEADER
        if target.is_file() and target.read_bytes() == ours.read_bytes():
            log.debug("kernel uAPI header already overlaid in %s", target)
            return
        log.info("overlaying patched kernel uAPI header into rdma-core sources")
        target.write_bytes(ours.read_bytes())
        # Force regen of the cmake-generated tree by removing build/.
        build = src / "build"
        if build.exists():
            shutil.rmtree(build)

    def _configure_rdma_core(self, src: Path) -> Path:
        build = src / "build"
        marker = build / "include" / "kernel-abi" / "ib_user_verbs.h"
        if marker.is_file():
            log.debug("rdma-core build dir already populated: %s", build)
            return build
        build.mkdir(exist_ok=True)
        log.info("configuring rdma-core (cmake) -> %s", build)
        run(
            [
                "cmake",
                "-GNinja",
                "-S",
                str(src),
                "-B",
                str(build),
                "-DENABLE_STATIC=0",
            ],
        )
        log.info("generating rdma-core kernel-abi headers (ninja)")
        run(["ninja", "-C", str(build), "kern-abi"])
        return build

    def _compile_provider(
        self,
        ctx: BuildContext,
        rdma_core_src: Path,
        rdma_core_build: Path,
    ) -> Path:
        # The real provider lives under src/cnuasnic/rdma-core/.  The old
        # standalone src/cnuasnic/userspace/libcnuas.c is a deprecated
        # PCI-match stub; do not use it.
        src_dir = ctx.repo_root / "src" / "cnuasnic" / "rdma-core"
        provider_c = src_dir / "cnuas.c"
        if not provider_c.is_file():
            raise FileNotFoundError(f"provider source not found: {provider_c}")

        so_path = src_dir / "libcnuas-rdmav34.so"
        if so_path.exists():
            so_path.unlink()
        log.info(
            "compiling libcnuas-rdmav34.so against rdma-core %s",
            RDMA_CORE_VERSION,
        )
        run(
            [
                "gcc",
                "-shared",
                "-fPIC",
                "-Wall",
                "-O2",
                f"-I{src_dir}",
                f"-I{rdma_core_src}",
                f"-I{rdma_core_src}/libibverbs",
                f"-I{rdma_core_src}/util",
                f"-I{rdma_core_build}/include",
                "-o",
                str(so_path),
                str(provider_c),
                "-libverbs",
            ]
        )
        return so_path

    def build(self, ctx: BuildContext) -> BuildResult:
        driver_src = ctx.repo_root / "src" / "cnuasnic" / "userspace" / "cnuas.driver"

        self._preflight(ctx)
        rdma_core_src = self._ensure_rdma_core(ctx)
        self._overlay_kernel_uapi(ctx, rdma_core_src)
        rdma_core_build = self._configure_rdma_core(rdma_core_src)
        so_src = self._compile_provider(ctx, rdma_core_src, rdma_core_build)

        if not driver_src.is_file():
            raise FileNotFoundError(f"Expected libibverbs driver file not found: {driver_src}")

        files: list[tuple[Path, str]] = [
            (so_src, f"{LIBIBVERBS_DIR}/{so_src.name}"),
            (driver_src, f"{DRIVERS_D}/cnuas.driver"),
        ]

        spec = BinaryDebSpec(
            name=self.name,
            version=self.version,
            architecture=self.architecture,
            section="libs",
            depends="libc6 (>= 2.34), libibverbs1 (>= 50.0)",
            description="Cnuas libibverbs userspace provider",
            long_description=(
                "Userspace libibverbs provider for the Cnuas RoCE-IB virtual "
                "HCA.  libibverbs discovers this provider via "
                "/etc/libibverbs.d/cnuas.driver and dlopen()s it when a "
                "kernel verbs device reports driver_id == RDMA_DRIVER_CNUAS "
                "(see PacketFive/linux@cnuas-v6.19.0).\n"
                "\n"
                "Pairs with cnuas-nic-modules (kernel side).  Without "
                "this package ibv_devices reports an empty list even though "
                "cnuas_ib.ko is loaded."
            ),
            files=tuple(files),
            symlinks=(),
            postinst_body="ldconfig",
            prerm_body="ldconfig",
        )
        deb = assemble_binary_deb(spec, ctx.staging_root, ctx.out_dir)
        return BuildResult(self.name, self.version, (deb,))


register(LibcnuasProviderTarget())
