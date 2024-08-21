"""``cnuas-libcnuasrt`` - userspace runtime libraries for Cnuas.

Ships:
  - ``/usr/lib/x86_64-linux-gnu/libcnuasdev.so.0.1.0``     (+ symlinks)
  - ``/usr/lib/x86_64-linux-gnu/libcnuasrt.so.0.2.0`` (+ symlinks)
  - ``/usr/include/cnuas/cnuasdev.h``
  - ``/usr/include/cnuas/cnuasrt.h``
  - ``/usr/include/cnuas/cnuas_compute_ops.h``

Calls ``make -C src/cnuasgpu/lib`` to build the artefacts before staging
them. The compute backend static archive
(``compute/libcnuas_compute.a``) is **embedded** in libcnuasrt.so by the
existing libcnuasrt Makefile (it links the archive with
``-Wl,--whole-archive``); we do not ship the .a separately.
"""

from __future__ import annotations

from pathlib import Path

from cnuas_tools.log import get_logger
from cnuas_tools.pkg.binary import BinaryDebSpec, assemble_binary_deb
from cnuas_tools.pkg.targets import BuildContext, BuildResult, Target, register
from cnuas_tools.run import run

log = get_logger(__name__)

# Multiarch path used on amd64 Debian/Ubuntu.
LIBDIR = "/usr/lib/x86_64-linux-gnu"
INCDIR = "/usr/include/cnuas"


class LibcnuasrtTarget(Target):
    name = "cnuas-libcnuasrt"
    description = "Cnuas userspace runtime libraries (libcnuasdev, libcnuasrt)"

    @property
    def version(self) -> str:
        return "0.2.0"

    @property
    def architecture(self) -> str:
        return "amd64"

    def _make(self, lib_dir: Path) -> None:
        """Invoke the existing libcnuasrt Makefile."""
        log.info("building libcnuasrt via make -C %s", lib_dir)
        run(["make", "-C", str(lib_dir)])

    def build(self, ctx: BuildContext) -> BuildResult:
        lib_dir = ctx.repo_root / "src" / "cnuasgpu" / "lib"
        libcnuasdev = lib_dir / "libcnuasdev"
        libcnuasrt = lib_dir / "libcnuasrt"

        # 1. Make sure the artefacts are up to date.
        self._make(lib_dir)

        # 2. Resolve the actual .so files. Libhi is currently versioned
        #    independently (0.1.0); libcnuasrt is 0.2.0 after Phase 6.1.
        libcnuasdev_so = libcnuasdev / "libcnuasdev.so.0.1.0"
        libcnuasrt_so = libcnuasrt / "libcnuasrt.so.0.2.0"
        if not libcnuasdev_so.is_file() or not libcnuasrt_so.is_file():
            raise FileNotFoundError(
                f"Expected built libraries not found:\n  {libcnuasdev_so}\n  {libcnuasrt_so}"
            )

        # 3. Build the spec.
        files: list[tuple[Path, str]] = [
            (libcnuasdev_so, f"{LIBDIR}/libcnuasdev.so.0.1.0"),
            (libcnuasrt_so, f"{LIBDIR}/libcnuasrt.so.0.2.0"),
            (libcnuasdev / "cnuasdev.h", f"{INCDIR}/cnuasdev.h"),
            (libcnuasrt / "cnuasrt.h", f"{INCDIR}/cnuasrt.h"),
            (
                lib_dir / "compute" / "common" / "cnuas_compute_ops.h",
                f"{INCDIR}/cnuas_compute_ops.h",
            ),
        ]
        # SONAME and unversioned development symlinks.
        symlinks: list[tuple[str, str]] = [
            ("libcnuasdev.so.0.1.0", f"{LIBDIR}/libcnuasdev.so.0"),
            ("libcnuasdev.so.0", f"{LIBDIR}/libcnuasdev.so"),
            ("libcnuasrt.so.0.2.0", f"{LIBDIR}/libcnuasrt.so.0"),
            ("libcnuasrt.so.0", f"{LIBDIR}/libcnuasrt.so"),
        ]

        spec = BinaryDebSpec(
            name=self.name,
            version=self.version,
            architecture=self.architecture,
            section="libs",
            depends="libc6 (>= 2.34), libgomp1",
            description="Cnuas userspace compute runtime",
            long_description=(
                "Cnuas compute runtime libraries:\n"
                "  libcnuasdev.so - low-level character-device wrapper around "
                "/dev/cnuasgpuN\n"
                "  libcnuasrt.so - CUDA-runtime-like API (cnuasMalloc, cnuasMemcpy, "
                "cnuasSgemm, cnuasVectorAddF32, ...)\n"
                "\n"
                "Internally dispatches compute primitives to the highest-priority "
                "available CPU backend (AVX2/FMA today; AVX-512, Neon, SVE, RVV, "
                "and FPGA backends in later phases). Override the auto-selection "
                "via CNUAS_COMPUTE_BACKEND."
            ),
            files=tuple(files),
            symlinks=tuple(symlinks),
            postinst_body="ldconfig",
            prerm_body="ldconfig",
        )
        deb = assemble_binary_deb(spec, ctx.staging_root, ctx.out_dir)
        return BuildResult(self.name, self.version, (deb,))


register(LibcnuasrtTarget())
