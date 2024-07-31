"""Plain binary Debian package assembly (non-DKMS).

For shared libraries, daemons, and headers shipped from a staging tree
into ``/usr/...``. Produces a ``<name>_<version>_<arch>.deb`` via
``dpkg-deb -b``. Same conventions as :mod:`cnuas_tools.pkg.dkms` for
the DEBIAN/ control directory.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from cnuas_tools.log import get_logger
from cnuas_tools.run import run

log = get_logger(__name__)


@dataclass(frozen=True)
class BinaryDebSpec:
    """Description of a plain binary Debian package."""

    #: Package name (e.g. ``cnuas-libcnuasrt``).
    name: str
    #: Version (semver).
    version: str
    #: ``amd64``, ``arm64``, ``all``, ...
    architecture: str
    #: One-line short description.
    description: str
    #: Multi-line long description (raw; we indent for policy).
    long_description: str
    #: Maintainer.
    maintainer: str = "PacketFive <cnuas@packetfive.io>"
    #: Section.
    section: str = "libs"
    #: Priority.
    priority: str = "optional"
    #: Comma-separated runtime Depends. Optional - leave empty if none.
    depends: str = ""
    #: Files to install: list of (host_path, target_path_in_package).
    files: tuple[tuple[Path, str], ...] = field(default_factory=tuple)
    #: Symlinks to create: list of (link_target_in_package, link_path_in_package).
    symlinks: tuple[tuple[str, str], ...] = field(default_factory=tuple)
    #: Optional postinst body (without shebang or set -e); we add wrapping.
    postinst_body: str = ""
    #: Optional prerm body.
    prerm_body: str = ""


_CONTROL_TEMPLATE = """\
Package: {name}
Version: {version}
Section: {section}
Priority: {priority}
Architecture: {architecture}
Maintainer: {maintainer}
{depends_line}\
Description: {description}
{long_description_indented}
"""


def _indent_long_description(text: str) -> str:
    """Same logic as the DKMS helper; duplicated to keep them independent."""
    lines = text.rstrip().splitlines()
    out: list[str] = []
    for line in lines:
        if not line.strip():
            out.append(" .")
        else:
            out.append(f" {line}")
    return "\n".join(out)


def _maintainer_script(body: str) -> str:
    return "#!/bin/sh\nset -e\n\n" + body.strip() + "\n\n#DEBHELPER#\nexit 0\n"


def assemble_binary_deb(spec: BinaryDebSpec, staging: Path, out_dir: Path) -> Path:
    """Build a binary .deb at ``out_dir``. Returns its path."""
    out_dir.mkdir(parents=True, exist_ok=True)
    root = staging / spec.name
    if root.exists():
        from shutil import rmtree

        rmtree(root)
    root.mkdir(parents=True)
    debian = root / "DEBIAN"
    debian.mkdir()

    # 1. Files
    for src, dst in spec.files:
        if not src.is_file():
            raise FileNotFoundError(f"Missing file for {spec.name}: {src}")
        target = root / dst.lstrip("/")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(src.read_bytes())
        target.chmod(src.stat().st_mode & 0o7777)

    # 2. Symlinks
    for link_target, link_path in spec.symlinks:
        full = root / link_path.lstrip("/")
        full.parent.mkdir(parents=True, exist_ok=True)
        if full.exists() or full.is_symlink():
            full.unlink()
        full.symlink_to(link_target)

    # 3. Control
    depends_line = f"Depends: {spec.depends}\n" if spec.depends else ""
    (debian / "control").write_text(
        _CONTROL_TEMPLATE.format(
            name=spec.name,
            version=spec.version,
            section=spec.section,
            priority=spec.priority,
            architecture=spec.architecture,
            maintainer=spec.maintainer,
            depends_line=depends_line,
            description=spec.description,
            long_description_indented=_indent_long_description(spec.long_description),
        )
    )

    # 4. Maintainer scripts
    if spec.postinst_body:
        p = debian / "postinst"
        p.write_text(_maintainer_script(spec.postinst_body))
        p.chmod(0o755)
    if spec.prerm_body:
        p = debian / "prerm"
        p.write_text(_maintainer_script(spec.prerm_body))
        p.chmod(0o755)

    # 5. Build
    deb = out_dir / f"{spec.name}_{spec.version}_{spec.architecture}.deb"
    log.info("packaging %s -> %s", spec.name, deb)
    run(["dpkg-deb", "--root-owner-group", "-b", str(root), str(deb)])
    return deb
