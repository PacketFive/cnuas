"""Global configuration and well-known paths.

We intentionally do not read a user config file in v1; everything is
either CLI flags, environment, or hard-coded sensible defaults. A future
``~/.config/cnuas/config.toml`` can be added later behind the same API.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _xdg_data_home() -> Path:
    xdg = os.environ.get("XDG_DATA_HOME")
    if xdg:
        return Path(xdg)
    return Path.home() / ".local" / "share"


def _xdg_cache_home() -> Path:
    xdg = os.environ.get("XDG_CACHE_HOME")
    if xdg:
        return Path(xdg)
    return Path.home() / ".cache"


def _default_run_dir() -> Path:
    """Runtime directory for sockets and pid files.

    ``/run/cnuas`` is right for the packaged daemons, which run as root, but
    an unprivileged developer cannot create it and every caller that needs a
    socket dies with EACCES before doing any work. Fall back to the session's
    own runtime directory in that case.
    """
    if os.geteuid() == 0:
        return Path("/run/cnuas")
    xdg = os.environ.get("XDG_RUNTIME_DIR")
    if xdg:
        return Path(xdg) / "cnuas"
    return _xdg_cache_home() / "cnuas" / "run"


@dataclass(frozen=True)
class Paths:
    """Centralised filesystem layout for cnuas-tools state.

    All paths default to XDG-compliant user-level locations. They can be
    overridden via environment variables for tests and CI.

    Env overrides:
        CNUAS_DATA_DIR   - root for VMs, images, etc.
        CNUAS_CACHE_DIR  - root for downloads (base images).
        CNUAS_RUN_DIR    - runtime sockets (switch fabric).
        CNUAS_REPO_ROOT  - Cnuas repo root; auto-detected if unset.

    repo_root may be None when cnuas-tools is installed from a wheel
    on a host that doesn't carry the Cnuas source tree (the typical
    end-user deployment case).  Callers that need it must guard:

        if paths.repo_root is None:
            raise RuntimeError("This subcommand needs the Cnuas source "
                               "tree (set CNUAS_REPO_ROOT or run "
                               "from within a clone).")
    """

    data_dir: Path
    cache_dir: Path
    run_dir: Path
    repo_root: Path | None

    @property
    def images_dir(self) -> Path:
        return self.data_dir / "images"

    @property
    def vms_dir(self) -> Path:
        return self.data_dir / "vms"

    @property
    def out_dir(self) -> Path:
        """``cnuas/out/`` -- only valid in source-tree mode.

        Returns the data_dir as a sensible-but-bogus fallback when
        repo_root is None so callers that pass this to globs don't
        crash; the glob will simply find nothing and they'll fall
        through to the images_dir lookup.
        """
        if self.repo_root is None:
            return self.data_dir / "out"  # placeholder; nothing's there
        return self.repo_root / "out"

    @property
    def base_images_cache(self) -> Path:
        return self.cache_dir / "base-images"


def _find_repo_root(start: Path | None = None) -> Path | None:
    """Walk upwards from ``start`` to find the Cnuas repo root.

    Repo root is the directory containing ``MODULE.bazel`` and the
    ``tools/pyproject.toml`` package marker.  Returns None when not running from inside a
    Cnuas clone -- this is the normal case for ``pip install
    cnuas-tools`` end users and the deploy CLI must work without
    blowing up there.
    """
    here = (start or Path(__file__).resolve()).parent
    for parent in [here, *here.parents]:
        if (parent / "MODULE.bazel").is_file() and (parent / "tools" / "pyproject.toml").is_file():
            return parent
    return None


def load_paths() -> Paths:
    """Build the :class:`Paths` instance from env + defaults."""
    data_dir = Path(os.environ.get("CNUAS_DATA_DIR", _xdg_data_home() / "cnuas"))
    cache_dir = Path(os.environ.get("CNUAS_CACHE_DIR", _xdg_cache_home() / "cnuas"))
    run_dir = Path(os.environ.get("CNUAS_RUN_DIR", _default_run_dir()))
    repo_env = os.environ.get("CNUAS_REPO_ROOT")
    repo_root: Path | None
    if repo_env:
        repo_root = Path(repo_env)
    else:
        repo_root = _find_repo_root()
    return Paths(
        data_dir=data_dir,
        cache_dir=cache_dir,
        run_dir=run_dir,
        repo_root=repo_root,
    )


def require_repo_root(paths: Paths | None = None) -> Path:
    """Return ``paths.repo_root`` or raise a CLI-friendly error.

    Use this in commands that only make sense inside a Cnuas clone
    (anything that touches src/, builds .debs, or generates a
    Release manifest).  The deploy CLI calls ``load_paths()``
    directly and tolerates a None repo_root because the wheel-only
    end-user case is the whole point.
    """
    p = paths or load_paths()
    if p.repo_root is None:
        raise FileNotFoundError(
            "this command needs the Cnuas source tree; set CNUAS_REPO_ROOT "
            "or run from within a clone."
        )
    return p.repo_root
