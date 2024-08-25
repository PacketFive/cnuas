"""``cnuas-nccl-tests`` -- NVIDIA NCCL collective-tests binaries.

L1 gate package for ``cnuasnic-nccl``: builds the upstream
``NVIDIA/nccl-tests`` suite (all_reduce_perf, all_gather_perf,
reduce_scatter_perf, ...) against the system NCCL + CUDA toolkit
and packages them as ``cnuas-nccl-tests_<ver>_amd64.deb``.

Why an L1 gate and not a runtime gate:

* NCCL's reductions are CUDA kernels.  Without a real GPU + CUDA
  driver each ``all_reduce`` would either hang at ``cudaSetDevice``
  or produce garbage.  cnuas1 has a real NVIDIA GPU; the lightweight
  vm-a/vm-b guests do not.  See ``cnuasnic-nccl`` todo for the
  L2/L3 plan once GPU passthrough is wired.
* For L1 we only verify that NCCL builds, links the libraries we
  ship via ``cnuas-libcnuas-provider``, and at run time can
  resolve the libibverbs surface NCCL pokes at (``ibv_open_device``,
  ``ibv_reg_mr``, ``ibv_create_qp``, ``ibv_modify_qp``,
  ``ibv_post_send/recv``, ``ibv_poll_cq``, ...) through our
  provider.

Build deps (the recipe surfaces friendly errors if any are missing):

* ``CUDA_HOME=/usr/local/cuda`` with ``nvcc`` on PATH
* ``libnccl-dev`` (provides ``/usr/include/nccl.h`` +
  ``/usr/lib/x86_64-linux-gnu/libnccl.so``)
* ``libibverbs-dev`` (already required by ``cnuas-libcnuas-provider``)

The recipe pins to upstream tag ``v2.13.10`` for reproducibility;
override with ``CNUAS_NCCL_TESTS_REF`` if you need a newer cut.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

from cnuas_tools.log import get_logger
from cnuas_tools.pkg.binary import BinaryDebSpec, assemble_binary_deb
from cnuas_tools.pkg.targets import BuildContext, BuildResult, Target, register
from cnuas_tools.run import run

log = get_logger(__name__)

NCCL_TESTS_REPO = "https://github.com/NVIDIA/nccl-tests.git"
NCCL_TESTS_REF = os.environ.get("CNUAS_NCCL_TESTS_REF", "v2.13.10")

BIN_DIR = "/usr/lib/cnuas-nccl-tests"
LINK_DIR = "/usr/bin"

# The subset of upstream test binaries we ship.  All eight are tiny
# (~10 MiB each statically-linked) and cover every collective our
# verbs surface will see in a real NCCL run.
TEST_BINARIES = (
    "all_reduce_perf",
    "all_gather_perf",
    "reduce_scatter_perf",
    "reduce_perf",
    "broadcast_perf",
    "sendrecv_perf",
    "alltoall_perf",
    "hypercube_perf",
)


class NcclTestsTarget(Target):
    name = "cnuas-nccl-tests"
    description = "NVIDIA nccl-tests binaries built against system NCCL+CUDA"

    @property
    def version(self) -> str:
        # Strip leading 'v' from the pinned tag so deb version is
        # plain SemVer.  Allow override for local experiments.
        ref = NCCL_TESTS_REF
        return ref.lstrip("v") if ref.startswith("v") else ref

    @property
    def architecture(self) -> str:
        return "amd64"

    # ------------------------------------------------------------ deps

    def _preflight(self, ctx: BuildContext) -> Path:
        """Validate host build env; return CUDA_HOME."""
        cuda_home = Path(os.environ.get("CUDA_HOME", "/usr/local/cuda"))
        nvcc = cuda_home / "bin" / "nvcc"
        if not nvcc.is_file():
            raise FileNotFoundError(
                f"missing nvcc at {nvcc}\n"
                "    sudo apt-get install -y cuda-toolkit\n"
                "or set CUDA_HOME to a working CUDA install.\n"
            )
        if not Path("/usr/include/nccl.h").is_file():
            raise FileNotFoundError(
                "missing /usr/include/nccl.h\n"
                "    sudo apt-get install -y libnccl-dev\n"
            )
        if not Path("/usr/include/infiniband/verbs.h").is_file():
            raise FileNotFoundError(
                "missing /usr/include/infiniband/verbs.h\n"
                "    sudo apt-get install -y libibverbs-dev\n"
            )
        tools = ("git", "make", "g++")
        missing = [t for t in tools if shutil.which(t) is None]
        if missing:
            raise FileNotFoundError(
                "missing build-host tools: " + ", ".join(missing) + "\n"
                "    sudo apt-get install -y build-essential git make\n"
            )
        return cuda_home

    # ----------------------------------------------------------- clone

    def _src_dir(self, ctx: BuildContext) -> Path:
        return ctx.paths.cache_dir / f"nccl-tests-{NCCL_TESTS_REF}"

    def _ensure_sources(self, ctx: BuildContext) -> Path:
        src = self._src_dir(ctx)
        if (src / "Makefile").is_file():
            log.debug("nccl-tests %s already cached at %s", NCCL_TESTS_REF, src)
            return src
        src.parent.mkdir(parents=True, exist_ok=True)
        log.info("cloning nccl-tests %s -> %s", NCCL_TESTS_REF, src)
        run(
            [
                "git",
                "clone",
                "--depth=1",
                "--branch",
                NCCL_TESTS_REF,
                NCCL_TESTS_REPO,
                str(src),
            ]
        )
        return src

    # ----------------------------------------------------------- build

    def _build_tests(self, src: Path, cuda_home: Path) -> Path:
        build = src / "build"
        marker = build / TEST_BINARIES[0]
        if marker.is_file():
            log.debug("nccl-tests already built at %s", build)
            return build
        log.info("building nccl-tests in %s", build)
        env = {
            **os.environ,
            "PATH": f"{cuda_home}/bin:" + os.environ.get("PATH", ""),
            "CUDA_HOME": str(cuda_home),
            # System NCCL.  Ubuntu ships nccl.h under /usr/include and
            # libnccl.so under /usr/lib/x86_64-linux-gnu, so passing
            # NCCL_HOME=/usr is the canonical recipe.
            "NCCL_HOME": "/usr",
        }
        run(
            ["make", "-j", "-C", str(src)],
            env=env,
        )
        # nccl-tests's Makefile writes binaries into <src>/build/.
        for name in TEST_BINARIES:
            built = build / name
            if not built.is_file():
                raise FileNotFoundError(
                    f"expected nccl-tests binary not produced: {built}\n"
                    "  check the build log above for compile errors."
                )
        return build

    # ----------------------------------------------------------- pkg

    def build(self, ctx: BuildContext) -> BuildResult:
        cuda_home = self._preflight(ctx)
        src = self._ensure_sources(ctx)
        build = self._build_tests(src, cuda_home)

        files: list[tuple[Path, str]] = [
            (build / name, f"{BIN_DIR}/{name}") for name in TEST_BINARIES
        ]
        # Make each binary discoverable on PATH via a symlink under
        # /usr/bin.  Symlinks (not copies) keep the package size flat
        # and let `cnuas-tools deploy` rsync incremental changes.
        symlinks: list[tuple[str, str]] = [
            (f"{BIN_DIR}/{name}", f"{LINK_DIR}/{name}") for name in TEST_BINARIES
        ]

        spec = BinaryDebSpec(
            name=self.name,
            version=self.version,
            architecture=self.architecture,
            section="devel",
            # NCCL pulls in libcuda/libcudart at runtime; libnccl2 is
            # the runtime; libibverbs1 is the verbs surface that our
            # cnuas-libcnuas-provider populates.
            depends=(
                "libc6 (>= 2.34), libnccl2 (>= 2.13), "
                "libibverbs1 (>= 50.0), libcudart12 | libcudart-13-0"
            ),
            description="NVIDIA nccl-tests binaries (Cnuas L1 gate)",
            long_description=(
                "Upstream NVIDIA/nccl-tests collective performance "
                "binaries (all_reduce_perf, all_gather_perf, ...) "
                "built against the system NCCL and CUDA toolkit.\n"
                "\n"
                "Pairs with cnuas-libcnuas-provider: at run time, "
                "NCCL's IB transport opens our cnuas_ib device "
                "through libibverbs, which dlopens our provider .so. "
                "This package is the L1 gate proving NCCL builds "
                "and links cleanly against our verbs surface.\n"
                "\n"
                "Running the actual collectives requires real "
                "NVIDIA hardware (a CUDA-capable GPU); the "
                "lightweight Cnuas VMs only validate the link.\n"
                "Built from " + NCCL_TESTS_REPO + " @ " + NCCL_TESTS_REF + "."
            ),
            files=tuple(files),
            symlinks=tuple(symlinks),
            postinst_body="ldconfig",
            prerm_body="ldconfig",
        )
        deb = assemble_binary_deb(spec, ctx.staging_root, ctx.out_dir)
        return BuildResult(self.name, self.version, (deb,))


register(NcclTestsTarget())
