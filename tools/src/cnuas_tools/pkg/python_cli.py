"""Common helpers for Python-CLI Debian packages.

We don't install Python wheels system-wide (Debian's PEP 668 makes that
fail; pip refuses on externally-managed environments). Instead we:

  - ``poetry build`` produces a wheel under the source repo's ``dist/``;
  - we copy the wheel into ``/opt/cnuas/wheels/<pkg>/`` inside the .deb;
  - ``postinst`` creates a per-package venv at ``/opt/cnuas/venvs/<pkg>``
    using ``python3 -m venv``, pip-installs the wheel offline, and writes
    a tiny launcher into ``/usr/bin/<cli>`` that exec's the venv's
    console_script.

This keeps the python world cleanly separated from the system Python and
survives Python minor-version upgrades on the host (the postinst can be
re-run by ``dpkg-reconfigure`` if needed).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from cnuas_tools.log import get_logger
from cnuas_tools.pkg.binary import BinaryDebSpec, assemble_binary_deb
from cnuas_tools.run import run

log = get_logger(__name__)


@dataclass(frozen=True)
class PyCliSpec:
    """Description of a Python-CLI Debian package."""

    #: Debian package name (e.g. ``cnuas-cli``).
    deb_name: str
    #: Python package / venv name (e.g. ``cnuas_cli``).
    py_name: str
    #: Console-script name to expose at /usr/bin/<cli_name>.
    cli_name: str
    #: Version (semver).
    version: str
    #: One-line Debian description.
    description: str
    #: Multi-line long description.
    long_description: str
    #: Source repo (directory containing pyproject.toml).
    source_dir: Path
    #: Additional Depends beyond python3 / python3-venv.
    extra_depends: str = ""
    #: Maintainer string.
    maintainer: str = "PacketFive <cnuas@packetfive.io>"
    #: Section.
    section: str = "python"


def _make_postinst(spec: PyCliSpec) -> str:
    return f"""\
PKG={spec.py_name}
VENV=/opt/cnuas/venvs/$PKG
WHEELS=/opt/cnuas/wheels/$PKG

if [ "$1" = "configure" ]; then
    rm -rf "$VENV"
    python3 -m venv --upgrade-deps "$VENV"
    "$VENV"/bin/pip install --quiet --no-cache-dir --no-index \\
        --find-links "$WHEELS" {spec.py_name}
    cat > /usr/bin/{spec.cli_name} <<EOF
#!/bin/sh
exec "$VENV"/bin/{spec.cli_name} "\\$@"
EOF
    chmod 0755 /usr/bin/{spec.cli_name}
fi
"""


def _make_prerm(spec: PyCliSpec) -> str:
    return f"""\
PKG={spec.py_name}
VENV=/opt/cnuas/venvs/$PKG

if [ "$1" = "remove" ] || [ "$1" = "deconfigure" ]; then
    rm -f /usr/bin/{spec.cli_name}
    rm -rf "$VENV"
fi
"""


def build_py_cli_deb(spec: PyCliSpec, staging: Path, out_dir: Path) -> Path:
    """Build a Python-CLI .deb.

    Steps:
      1. ``poetry build`` produces the source-tree wheel in ``dist/``.
      2. ``pip wheel`` resolves transitive deps and dumps them as wheels
         into a wheelhouse (so postinst can ``pip install --no-index``).
      3. Stage wheels under ``/opt/cnuas/wheels/<pkg>/`` and assemble
         the .deb.
    """
    log.info("poetry build -C %s", spec.source_dir)
    dist = spec.source_dir / "dist"
    if dist.exists():
        from shutil import rmtree

        rmtree(dist)
    run(["poetry", "build", "-f", "wheel"], cwd=spec.source_dir)
    wheels = sorted(dist.glob("*.whl"))
    if not wheels:
        raise FileNotFoundError(f"No wheel produced under {dist}")
    if len(wheels) > 1:
        log.warning("multiple wheels in %s; using %s", dist, wheels[-1])
    main_wheel = wheels[-1]
    log.debug("main wheel: %s", main_wheel)

    # 2. Collect transitive deps into a wheelhouse.
    wheelhouse = staging / f"{spec.deb_name}-wheelhouse"
    if wheelhouse.exists():
        from shutil import rmtree

        rmtree(wheelhouse)
    wheelhouse.mkdir(parents=True)
    log.info("pip wheel -> %s", wheelhouse)
    run(
        [
            "pip",
            "wheel",
            "--no-cache-dir",
            "-w",
            str(wheelhouse),
            str(main_wheel),
        ]
    )

    files: list[tuple[Path, str]] = []
    for w in sorted(wheelhouse.glob("*.whl")):
        files.append((w, f"/opt/cnuas/wheels/{spec.py_name}/{w.name}"))

    depends = "python3 (>= 3.10), python3-venv"
    if spec.extra_depends:
        depends = depends + ", " + spec.extra_depends

    deb_spec = BinaryDebSpec(
        name=spec.deb_name,
        version=spec.version,
        architecture="all",
        section=spec.section,
        depends=depends,
        description=spec.description,
        long_description=spec.long_description,
        files=tuple(files),
        postinst_body=_make_postinst(spec),
        prerm_body=_make_prerm(spec),
        maintainer=spec.maintainer,
    )
    return assemble_binary_deb(deb_spec, staging, out_dir)


__all__ = ["PyCliSpec", "build_py_cli_deb"]
