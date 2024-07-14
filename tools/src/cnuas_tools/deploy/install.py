"""Installation primitives.

Two destinations:

* ``.deb`` files: ``sudo apt-get install -y --no-install-recommends
  ./<deb>``.  We prefer apt over plain ``dpkg -i`` so that any
  transitive Recommends:/Depends: get resolved automatically; the
  ``./`` prefix is what tells apt to treat the path as a local
  archive rather than a package name.

* The ``cnuas-vm-vX.Y.Z.qcow2`` golden image: dropped into
  ``$CNUAS_DATA_DIR/images/`` (default ``~/.local/share/cnuas/
  images/``) and exposed via a ``current.qcow2`` symlink that the
  ``cnuas-tools vm`` group looks up at runtime.

Installation state is recorded in ``$CNUAS_DATA_DIR/state/deploy.
json`` so ``deploy list`` and ``deploy uninstall`` can do their job
without re-reading every dpkg database entry.
"""

from __future__ import annotations

import dataclasses
import json
import logging
import os
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from typing import Any

from cnuas_tools.config import load_paths
from cnuas_tools.deploy.compat import (
    CompatBundle,
    CompatComponent,
)

log = logging.getLogger(__name__)


class InstallError(RuntimeError):
    """Raised on install / uninstall failures (apt, dpkg, fs)."""


def _state_path() -> Path:
    paths = load_paths()
    return paths.data_dir / "state" / "deploy.json"


def _load_state() -> dict[str, Any]:
    p = _state_path()
    if not p.is_file():
        return {"schema": 1, "bundle": None, "components": {}}
    try:
        data: object = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
        return {"schema": 1, "bundle": None, "components": {}}
    except (OSError, json.JSONDecodeError):
        return {"schema": 1, "bundle": None, "components": {}}


def _save_state(state: dict[str, Any]) -> None:
    p = _state_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n",
                 encoding="utf-8")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _run_sudo(argv: list[str]) -> None:
    """Run ``argv`` under sudo if we aren't already root.

    Surfaces full stderr on failure -- apt complaints are usually
    actionable so swallowing them is hostile.
    """
    if os.geteuid() != 0:
        argv = ["sudo", "-E", *argv]
    log.info("running: %s", " ".join(argv))
    r = subprocess.run(argv, capture_output=True, text=True)
    if r.returncode != 0:
        raise InstallError(
            f"{argv[0]} failed (rc={r.returncode}):\n"
            f"stdout:\n{r.stdout}\nstderr:\n{r.stderr}"
        )


def apt_install_deb(deb: Path) -> None:
    """sudo apt-get install -y --no-install-recommends ./<deb>."""
    if not deb.is_file():
        raise InstallError(f"deb not found: {deb}")
    # apt insists on a leading ./ to recognise a local-file install.
    arg = str(deb.resolve())
    _run_sudo([
        "apt-get", "install", "-y", "--no-install-recommends", arg,
    ])


def apt_remove(pkg: str) -> None:
    """sudo apt-get remove -y <pkg>; ignored if absent."""
    r = subprocess.run(
        ["dpkg", "-s", pkg], capture_output=True, text=True
    )
    if r.returncode != 0:
        log.info("package %s not installed, skipping remove", pkg)
        return
    _run_sudo(["apt-get", "remove", "-y", pkg])


def install_image(src: Path) -> Path:
    """Move/copy ``src`` (an already-downloaded qcow2) into the
    XDG images dir and update the ``current.qcow2`` symlink.

    The qcow2 lives forever under its versioned name so a future
    install of a different version can roll back by re-pointing the
    symlink.  Old images are not GC'd automatically.
    """
    paths = load_paths()
    dst_dir = paths.data_dir / "images"
    dst_dir.mkdir(parents=True, exist_ok=True)
    dst = dst_dir / src.name
    if dst.resolve() != src.resolve():
        # If the user ran `deploy install` straight against a
        # network download we move the file in; if they re-deployed
        # the same version we already have it.
        if dst.is_file():
            log.info("image already present at %s; replacing", dst)
            dst.unlink()
        shutil.move(str(src), str(dst))
    # Idempotent symlink swap.
    current = dst_dir / "current.qcow2"
    if current.exists() or current.is_symlink():
        current.unlink()
    current.symlink_to(dst.name)
    log.info("installed image %s -> %s", dst, current)
    return dst


def record_bundle(compat: CompatBundle, debs: list[Path],
                  image: Path | None) -> None:
    """Persist a successful bundle install in deploy.json."""
    st = _load_state()
    st["bundle"] = {
        "release": compat.release,
        "kernel_version": compat.kernel_version,
        "qemu_tag": compat.qemu_tag,
        "installed_at": _now(),
        "debs": [str(p) for p in debs],
        "image": str(image) if image else None,
    }
    # Bundle install also seeds the per-component map so
    # `deploy list` can see component versions without re-parsing
    # the bundle compat.
    for name, ver in compat.components.items():
        st["components"][name] = {
            "version": ver,
            "source": "bundle",
            "release": compat.release,
            "installed_at": _now(),
        }
    _save_state(st)


def record_component(compat: CompatComponent, debs: list[Path]) -> None:
    """Persist a successful component install."""
    st = _load_state()
    st["components"][compat.component] = {
        "version": compat.version,
        "source": "component",
        "release": compat.version,
        "kernel_version": compat.kernel_version,
        "installed_at": _now(),
        "debs": [str(p) for p in debs],
    }
    _save_state(st)


@dataclasses.dataclass(frozen=True)
class InstalledState:
    bundle: dict[str, Any] | None
    components: dict[str, Any]


def get_state() -> InstalledState:
    """Read the on-disk install state."""
    st = _load_state()
    return InstalledState(
        bundle=st.get("bundle"),
        components=dict(st.get("components") or {}),
    )
