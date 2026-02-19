"""``cnuas-linux-image`` - kernel package set built from the linux/ submodule.

Produces the standard Debian kernel triple:

  - linux-image-6.19.0-cnuas_*.deb           (kernel + modules, ~80 MB)
  - linux-headers-6.19.0-cnuas_*.deb         (headers for out-of-tree builds, ~15 MB)
  - linux-libc-dev_*.deb                       (uapi headers, ~5 MB)

The kernel itself is configured from `make x86_64_defconfig` overlaid with
`configs/cnuas.config` from this package. Local-version suffix is `-cnuas`
so the kernel release is `6.19.0-cnuas`. Built once per release.

Output lands in ``<repo>/out/kernel/`` (separate from the other component
.debs which live in ``<repo>/out/``) so users can keep them clearly
separated.
"""

from __future__ import annotations

import shutil
from pathlib import Path

from cnuas_tools.log import get_logger
from cnuas_tools.pkg.targets import BuildContext, BuildResult, Target, register
from cnuas_tools.run import run, which

log = get_logger(__name__)


#: Cnuas kernel local-version suffix. Result: 6.19.0-cnuas.
KERNEL_LOCALVERSION = "-cnuas"

#: Apt packages required on the build host. We don't auto-install them - the
#: target raises with a clear hint if they're missing.
KERNEL_BUILD_DEPS = (
    "bc",
    "bison",
    "flex",
    "libelf-dev",
    "libssl-dev",
    "rsync",
    "cpio",
    "kmod",
    "dpkg-dev",
    "debhelper-compat",  # debhelper-compat (= 12)
    "libdw-dev",
    "python3",
    "zstd",
)


class CnuasLinuxImageTarget(Target):
    """Build the kernel and ship it as Debian packages."""

    name = "cnuas-linux-image"
    description = "Cnuas-pinned Linux 6.19 kernel (image + headers + libc-dev)"

    @property
    def version(self) -> str:
        # Debian package version. Independent of upstream kernel SUBLEVEL
        # so we can rebuild with the same kernel sources.
        return "6.19.0-cnuas"

    @property
    def architecture(self) -> str:
        return "amd64"

    # ---- helpers --------------------------------------------------------

    def _check_build_deps(self) -> None:
        """Refuse early if essential build deps are missing on the host.

        We don't run apt-cache for every package - just spot-check a few
        and tell the user what to install.
        """
        missing: list[str] = []
        for prog in ("flex", "bison", "bc", "dpkg-buildpackage", "rsync"):
            if which(prog) is None:
                missing.append(prog)
        if missing:
            raise FileNotFoundError(
                "kernel build prerequisites missing: "
                + ", ".join(missing)
                + "\n\nOn Ubuntu/Debian install with:\n"
                + "    sudo apt-get install -y "
                + " ".join(KERNEL_BUILD_DEPS)
                + "\n"
            )

    def _kernel_dir(self, ctx: BuildContext) -> Path:
        d = ctx.repo_root / "linux"
        if not (d / "Makefile").is_file():
            raise FileNotFoundError(
                f"linux submodule not initialised at {d}; "
                f"run `git submodule update --init linux` first"
            )
        return d

    def _config_overlay(self) -> Path:
        # Lives alongside the recipes/ dir inside the cnuas_tools package.
        return Path(__file__).resolve().parents[2] / "image" / "configs" / "cnuas.config"

    def _configure_kernel(self, kdir: Path) -> None:
        """Produce .config = defconfig ∪ cnuas.config overlay."""
        overlay = self._config_overlay()
        if not overlay.is_file():
            raise FileNotFoundError(f"cnuas kernel config overlay not found at {overlay}")

        log.info("kernel: make x86_64_defconfig")
        run(["make", "-C", str(kdir), "x86_64_defconfig"])

        log.info("kernel: merging cnuas.config overlay")
        # merge_config.sh modifies .config in place.
        run(
            [
                "bash",
                str(kdir / "scripts" / "kconfig" / "merge_config.sh"),
                "-m",
                str(kdir / ".config"),
                str(overlay),
            ],
            cwd=kdir,
        )

        log.info("kernel: make olddefconfig (resolve any new symbols)")
        run(["make", "-C", str(kdir), "olddefconfig"])

    def _build_debs(self, kdir: Path) -> list[Path]:
        """Run `make bindeb-pkg`. The .debs land in the kdir's parent."""
        log.info(
            "kernel: building .deb packages (this takes 5-15 minutes; "
            "use ccache for ~10x speed-up on rebuilds)"
        )
        # Use ccache transparently if installed.
        env = None
        if which("ccache") is not None:
            import os

            env = dict(os.environ)
            env["CC"] = "ccache gcc"
            log.info("kernel: ccache enabled (CC=ccache gcc)")

        import multiprocessing

        jobs = multiprocessing.cpu_count()
        run(
            [
                "make",
                "-C",
                str(kdir),
                f"-j{jobs}",
                # KDEB_PKGVERSION sets the .deb's "version-revision".
                # We always tack on -cnuas<ver> so re-builds are clear.
                "KDEB_PKGVERSION=6.19.0-cnuas.1",
                "bindeb-pkg",
            ],
            env=env,
            capture=False,
        )

        # bindeb-pkg dumps .debs into the parent dir of kdir.
        parent = kdir.parent
        debs = sorted(parent.glob("linux-*_6.19.0-cnuas.1_*.deb"))
        if not debs:
            raise FileNotFoundError(
                f"no kernel .debs produced under {parent} "
                f"(expected linux-image-*, linux-headers-*, linux-libc-dev_*)."
            )
        return debs

    # ---- public ---------------------------------------------------------

    def build(self, ctx: BuildContext) -> BuildResult:
        self._check_build_deps()
        kdir = self._kernel_dir(ctx)

        # Kernel .debs land in out/kernel/ to keep them separate from
        # the smaller userspace packages.
        kout = ctx.out_dir / "kernel"
        kout.mkdir(parents=True, exist_ok=True)

        self._configure_kernel(kdir)
        produced = self._build_debs(kdir)

        # Move into out/kernel/ and copy the resolved .config there as well
        # so users can use it as a baseline for other kernels.
        moved: list[Path] = []
        for p in produced:
            dst = kout / p.name
            log.info("kernel: %s -> %s", p.name, dst)
            shutil.move(str(p), str(dst))
            moved.append(dst)

        # Also ship the resolved .config so users on other distros can use
        # it as a starting point.
        config_dst = kout / "config-6.19.0-cnuas"
        shutil.copy2(kdir / ".config", config_dst)
        log.info("kernel: shipped %s", config_dst)

        return BuildResult(self.name, self.version, tuple(moved + [config_dst]))


register(CnuasLinuxImageTarget())
