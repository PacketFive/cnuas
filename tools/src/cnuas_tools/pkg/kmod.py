"""Common helper for Cnuas binary kernel-module .debs.

For users who want a single-kernel, no-DKMS deployment (which is the
default Cnuas posture pre-USENIX), we ship pre-built .ko files as a
plain binary .deb that depends on the matching ``linux-image-6.12.0-cnuas``.

The .ko files live at ``/lib/modules/6.12.0-cnuas/extra/<module>.ko``.
A modules-load.d snippet wires them to load at boot. depmod runs in
postinst so modprobe picks them up immediately.

DKMS isn't shipped in this phase - a single supported kernel means
the dynamic rebuild infrastructure is unnecessary. If a future release
needs multi-kernel support, a parallel DKMS target can be added without
breaking this one.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from cnuas_tools.log import get_logger
from cnuas_tools.pkg.binary import BinaryDebSpec, assemble_binary_deb
from cnuas_tools.run import run

log = get_logger(__name__)


#: The Cnuas kernel release string. Must match what
#: scripts/setlocalversion produces for our linux/ submodule.
#:
#: Background on the `+` suffix:
#:   scripts/setlocalversion in mainline Linux appends a literal '+'
#:   when HEAD is NOT at an upstream "vX.Y" / "vX.Y.Z" tag. Our linux/
#:   submodule tip is the upstream v6.12 commit plus one Cnuas patch
#:   (RDMA_DRIVER_CNUAS), so by definition we're "past" v6.12 and the
#:   '+' is unavoidable without forking the script. We embrace it as
#:   the canonical "modified upstream tree" marker - `uname -r` inside
#:   the guest will read `6.12.0-cnuas+`.
CNUAS_KERNEL_RELEASE = "6.12.0-cnuas+"


@dataclass(frozen=True)
class KModSpec:
    """Description of a kernel-module .deb."""

    #: Debian package name (e.g. ``cnuas-gpu-modules``).
    deb_name: str
    #: Version (semver).
    version: str
    #: Description (one line).
    description: str
    #: Long description (multi-line).
    long_description: str
    #: Source directory containing the module Makefile.
    source_dir: Path
    #: List of .ko base names produced by the Makefile (without .ko suffix).
    modules: tuple[str, ...]
    #: Modules to add to modules-load.d (subset of ``modules``).
    load_at_boot: tuple[str, ...]


_POSTINST = """\
if [ "$1" = "configure" ]; then
    depmod -a {kver} || true
fi
"""

_PRERM = """\
if [ "$1" = "remove" ] || [ "$1" = "deconfigure" ]; then
    depmod -a {kver} || true
fi
"""


def build_kmod_deb(spec: KModSpec, kernel_source_dir: Path, staging: Path, out_dir: Path) -> Path:
    """Build the .ko files against ``kernel_source_dir`` and assemble a .deb.

    The kernel source must already have its ``.config`` produced
    (``modules_prepare`` will be re-run; we use the existing config).
    """
    log.info("building %s against %s", spec.deb_name, kernel_source_dir)
    if not (kernel_source_dir / "Module.symvers").is_file():
        # If the kernel was just configured but not built, run
        # modules_prepare; otherwise modpost would fail later.
        log.info("running modules_prepare in kernel tree")
        run(
            [
                "make",
                "-C",
                str(kernel_source_dir),
                "modules_prepare",
                f"-j{_jobs()}",
            ]
        )

    # Out-of-tree build.
    run(
        [
            "make",
            "-C",
            str(kernel_source_dir),
            "M=" + str(spec.source_dir),
            f"-j{_jobs()}",
            "modules",
        ]
    )

    kos: list[Path] = []
    for mod in spec.modules:
        ko = spec.source_dir / f"{mod}.ko"
        if not ko.is_file():
            raise FileNotFoundError(f"expected {ko} not produced by `make modules`")
        kos.append(ko)

    # Stage files for packaging.
    target_dir = f"/lib/modules/{CNUAS_KERNEL_RELEASE}/extra/cnuas"
    files: list[tuple[Path, str]] = []
    for ko in kos:
        files.append((ko, f"{target_dir}/{ko.name}"))

    # modules-load.d entry to autoload at boot.
    if spec.load_at_boot:
        modload_staging = staging / f"{spec.deb_name}-modload"
        modload_staging.mkdir(parents=True, exist_ok=True)
        modload_file = modload_staging / f"{spec.deb_name}.conf"
        modload_file.write_text("\n".join(spec.load_at_boot) + "\n")
        files.append((modload_file, f"/etc/modules-load.d/{spec.deb_name}.conf"))

    deb_spec = BinaryDebSpec(
        name=spec.deb_name,
        version=spec.version,
        architecture="amd64",
        section="kernel",
        # Depend on the matching kernel package; alternatives keep us
        # forward-compatible with rebuilds.
        depends=f"linux-image-{CNUAS_KERNEL_RELEASE} | linux-image-extra",
        description=spec.description,
        long_description=spec.long_description,
        files=tuple(files),
        postinst_body=_POSTINST.format(kver=CNUAS_KERNEL_RELEASE),
        prerm_body=_PRERM.format(kver=CNUAS_KERNEL_RELEASE),
    )
    return assemble_binary_deb(deb_spec, staging, out_dir)


def _jobs() -> int:
    import multiprocessing

    return multiprocessing.cpu_count()


def find_kernel_source(repo_root: Path) -> Path:
    """Return ``<repo>/linux`` and raise with a clear message if missing."""
    p = repo_root / "linux"
    if not (p / "Makefile").is_file():
        raise FileNotFoundError(
            f"linux submodule not initialised at {p}; "
            f"run `git submodule update --init linux` first"
        )
    return p


def find_built_kernel(repo_root: Path) -> Path:
    """Return ``<repo>/linux`` after verifying that it has Module.symvers
    (i.e. that the kernel has been built or at least prepared).

    If the kernel hasn't been built yet, the caller should run
    `cnuas-tools pkg build cnuas-linux-image` first.
    """
    p = find_kernel_source(repo_root)
    if not (p / "Module.symvers").is_file():
        raise FileNotFoundError(
            f"kernel source at {p} has no Module.symvers; "
            f"run `cnuas-tools pkg build cnuas-linux-image` first."
        )
    return p
