"""Build a ``compat.json`` for a Release from ``out/`` artefacts.

Used by ``cnuas-tools release publish`` so the publisher doesn't
have to hand-author the manifest each tag.  The compat.json is the
fingerprint that ``cnuas-tools deploy install`` relies on for both
sha256 verification and kernel coherence; we generate it from real
file contents so it can't drift from the actual assets.
"""

from __future__ import annotations

import hashlib
import logging
import platform
import re
from pathlib import Path

from cnuas_tools.deploy.compat import (
    AssetSpec,
    CompatBundle,
    CompatComponent,
)

log = logging.getLogger(__name__)


def _sha256_of(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        while True:
            chunk = f.read(1 << 20)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _asset(p: Path) -> AssetSpec:
    return AssetSpec(name=p.name, sha256=_sha256_of(p), size=p.stat().st_size)


_DEB_RE = re.compile(
    r"^(?P<name>[a-z0-9.+-]+)_(?P<ver>[A-Za-z0-9.+~:-]+)_(?P<arch>[a-z0-9]+)\.deb$"
)


def _deb_pkgname(p: Path) -> str | None:
    """Extract the package name from a Debian filename."""
    m = _DEB_RE.match(p.name)
    return m.group("name") if m else None


def _deb_version(p: Path) -> str | None:
    m = _DEB_RE.match(p.name)
    return m.group("ver") if m else None


def detect_qemu_tag(repo_root: Path) -> str:
    """Read the qemu submodule's current tag (if any).

    Falls back to the short SHA so the field is never empty.
    """
    import subprocess
    qemu_dir = repo_root / "qemu"
    if not qemu_dir.is_dir():
        return "unknown"
    try:
        r = subprocess.run(
            ["git", "-C", str(qemu_dir), "describe", "--tags", "--always"],
            capture_output=True, text=True, check=True,
        )
        return r.stdout.strip() or "unknown"
    except (FileNotFoundError, subprocess.CalledProcessError):
        return "unknown"


def detect_kernel_version(repo_root: Path) -> str:
    """Pick a kernel-release string the .debs were built against.

    Preference order:
      1. ``linux/include/config/kernel.release``: the canonical
         "uname -r" the kernel build wrote out.  Always correct
         when the kernel has been built at least once.
      2. ``uname -r`` of the running host (typical build = run host).
    """
    rel_file = repo_root / "linux" / "include" / "config" / "kernel.release"
    if rel_file.is_file():
        try:
            text = rel_file.read_text(encoding="utf-8").strip()
            if text:
                return text
        except OSError:
            pass
    return platform.release()


def build_bundle_compat(
    release_tag: str,
    out_dir: Path,
    repo_root: Path,
) -> tuple[CompatBundle, list[Path]]:
    """Scan ``out_dir`` and assemble a bundle compat.json + asset list.

    Returns (compat, [paths]) where paths is every file that should
    be uploaded to the Release (debs + qcow2 + the wheel, not the
    compat.json itself -- the caller writes that separately).
    """
    debs = sorted(out_dir.glob("*.deb"))
    images = sorted(out_dir.glob("cnuas-vm-v*.qcow2"))
    if not debs:
        raise FileNotFoundError(f"no .deb files in {out_dir}")

    kernel = detect_kernel_version(repo_root)
    qemu = detect_qemu_tag(repo_root)

    asset_specs = [_asset(p) for p in debs]

    # Map .deb name -> component for the components{} field.  We
    # use the deb's package name prefix (everything before the
    # first underscore) so this stays robust to new prefixes.
    components: dict[str, str] = {}
    name_to_component = {
        "cnuas-nic-modules": "cnuasnic",
        "cnuas-libcnuas-provider": "cnuasnic",
        "cnuas-gpu-modules": "cnuasgpu",
        "cnuas-libcnuasrt": "cnuasgpu",
        "cnuas-vswitchd": "cnuasswitch",
        "cnuas-cli": "cnuasswitch",
        "cnuas-link-cli": "cnuaslink",
    }
    for p in debs:
        pkg = _deb_pkgname(p)
        if not pkg:
            continue
        comp = name_to_component.get(pkg)
        if comp and comp not in components:
            ver = _deb_version(p) or "0"
            components[comp] = ver

    image_spec: AssetSpec | None = None
    if images:
        image_spec = _asset(images[-1])

    compat = CompatBundle(
        release=release_tag,
        kernel_version=kernel,
        qemu_tag=qemu,
        components=components,
        assets=asset_specs,
        image=image_spec,
    )

    paths_to_upload = list(debs)
    if images:
        paths_to_upload.append(images[-1])
    # Also upload the cnuas-tools wheel if present so end users can
    # bootstrap with a single `pip install` once the URL is known.
    wheels = sorted((repo_root / "tools" / "dist").glob("cnuas_tools-*.whl"))
    if wheels:
        paths_to_upload.append(wheels[-1])
    return compat, paths_to_upload


def build_component_compat(
    component: str,
    release_tag: str,
    out_dir: Path,
    repo_root: Path,
    cnuas_min: str = "0.3.0",
) -> tuple[CompatComponent, list[Path]]:
    """Same as build_bundle_compat but for a per-component Release.

    ``component`` selects which .debs are included (everything whose
    package name maps to that component in the bundle table).  The
    qcow2 is NOT included -- per-component releases share the image
    that ships with the Cnuas Release.
    """
    from cnuas_tools.deploy.components import get
    comp = get(component)
    if comp.name == "cnuas":
        raise ValueError("use build_bundle_compat for the cnuas target")

    name_to_component = {
        "cnuas-nic-modules": "cnuasnic",
        "cnuas-libcnuas-provider": "cnuasnic",
        "cnuas-gpu-modules": "cnuasgpu",
        "cnuas-libcnuasrt": "cnuasgpu",
        "cnuas-vswitchd": "cnuasswitch",
        "cnuas-cli": "cnuasswitch",
        "cnuas-link-cli": "cnuaslink",
    }
    debs: list[Path] = []
    version = ""
    for p in sorted(out_dir.glob("*.deb")):
        pkg = _deb_pkgname(p)
        if pkg and name_to_component.get(pkg) == component:
            debs.append(p)
            v = _deb_version(p)
            if v and not version:
                version = v
    if not debs:
        raise FileNotFoundError(
            f"no .deb files in {out_dir} belong to component {component!r}"
        )

    kernel = detect_kernel_version(repo_root)
    qemu = detect_qemu_tag(repo_root)
    compat = CompatComponent(
        component=component,
        version=version or release_tag.lstrip("v"),
        kernel_version=kernel,
        qemu_tag=qemu,
        cnuas_min=cnuas_min,
        assets=[_asset(p) for p in debs],
    )
    return compat, list(debs)
