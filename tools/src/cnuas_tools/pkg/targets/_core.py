"""Build-target registry and Target abstract base.

Each Debian package we produce is a Target. A Target is a small class
with three responsibilities:

  - tell us its identity (name, version, arch),
  - assemble its sources into a staging directory,
  - hand control to a packager (DKMS .deb or plain .deb).

Targets are registered at import time so the CLI can list them without
running any build. Discovery is explicit - we import the submodules from
:func:`available_targets` to populate the registry. (We don't use
entry points or pkg-resources scanning because we want the list of
targets to be obvious from one file.)
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

from cnuas_tools.config import Paths
from cnuas_tools.log import get_logger

log = get_logger(__name__)


@dataclass(frozen=True)
class BuildResult:
    """Outcome of a single target build."""

    target: str
    version: str
    artefacts: tuple[Path, ...]  # produced files (typically one .deb each)


@dataclass(frozen=True)
class BuildContext:
    """Read-only context handed to ``Target.build``.

    Captures the paths the target may write to and the global
    configuration. Targets must not write outside ``staging`` and
    ``out``.

    ``paths.repo_root`` may legitimately be None when cnuas-tools
    runs from a wheel-only install, but no pkg-build target can
    work in that mode (they all read source files from the tree).
    Targets should reach for ``self.repo_root`` instead of
    ``self.paths.repo_root`` so the None case fails cleanly with
    a typed error at the call site rather than mypy complaints
    everywhere.
    """

    paths: Paths
    staging_root: Path  # ephemeral; cleaned per-target by the runner
    out_dir: Path  # where finished .deb files land

    @property
    def repo_root(self) -> Path:
        """Source-tree root; raises if running wheel-only."""
        from cnuas_tools.config import require_repo_root
        return require_repo_root(self.paths)


class Target(ABC):
    """Abstract base for a build target.

    Concrete subclasses set ``name`` and ``description`` as class attributes
    and override ``version``, ``architecture``, and ``build`` as properties /
    methods. :class:`StubTarget` is the exception - it stores everything per
    instance and overrides ``name`` / ``description`` as instance properties.
    """

    #: Public target name. Used as the ``cnuas-tools pkg build NAME``
    #: argument and as the Debian package name (sometimes with a suffix
    #: like ``-dkms``).
    name: str = ""

    #: Short human-readable description.
    description: str = ""

    @property
    @abstractmethod
    def version(self) -> str:
        """Semver string used in the produced .deb filename."""

    @property
    @abstractmethod
    def architecture(self) -> str:
        """Debian architecture: ``amd64``, ``arm64``, or ``all``."""

    @abstractmethod
    def build(self, ctx: BuildContext) -> BuildResult:
        """Assemble sources, produce one or more .debs into ``ctx.out_dir``."""

    # ----- common helpers ------------------------------------------------

    @property
    def deb_filename(self) -> str:
        """Debian filename convention: ``<name>_<version>_<arch>.deb``."""
        return f"{self.name}_{self.version}_{self.architecture}.deb"

    def __repr__(self) -> str:  # pragma: no cover
        return f"<Target {self.name} {self.version} {self.architecture}>"


# ---------- Registry ---------------------------------------------------------

_REGISTRY: dict[str, Target] = {}


def register(target: Target) -> Target:
    """Register a target instance under its ``name``."""
    if target.name in _REGISTRY:
        raise ValueError(f"Duplicate target name: {target.name!r}")
    _REGISTRY[target.name] = target
    log.debug("registered target %s", target.name)
    return target


def _load_targets() -> None:
    """Import the modules that register targets.

    We do this lazily on the first registry query so that tests can
    monkey-patch :data:`_REGISTRY` directly without import side effects.
    """
    # Real targets (each module calls ``register(...)`` at import time).
    from cnuas_tools.pkg.targets import (  # noqa: F401
        cnuas_cli,
        cnuas_linux_image,
        cnuas_vswitchd,
        cnuasgpu_modules,
        cnuaslink_cli,
        cnuasnic_modules,
        libcnuas_provider,
        libcnuasrt,
        nccl_tests,
    )


def available_targets() -> list[Target]:
    """Return all registered targets in registration order."""
    if not _REGISTRY:
        _load_targets()
    return list(_REGISTRY.values())


def get_target(name: str) -> Target:
    """Look up a target by name; raise KeyError if unknown."""
    if not _REGISTRY:
        _load_targets()
    if name not in _REGISTRY:
        raise KeyError(f"Unknown target: {name!r}. Run `cnuas-tools pkg list`.")
    return _REGISTRY[name]


# ---------- Stub helpers -----------------------------------------------------


class StubTarget(Target):
    """Placeholder target for groups not yet implemented.

    Listed by ``pkg list`` so users see the full plan; ``build`` raises
    ``NotImplementedError`` with the phase that will deliver it.
    """

    def __init__(
        self,
        name: str,
        description: str,
        version: str,
        architecture: str,
        phase: str,
    ) -> None:
        self.name = name
        self.description = description
        self._version = version
        self._architecture = architecture
        self._phase = phase

    @property
    def version(self) -> str:
        return self._version

    @property
    def architecture(self) -> str:
        return self._architecture

    def build(self, ctx: BuildContext) -> BuildResult:
        raise NotImplementedError(f"target {self.name!r} is not yet implemented ({self._phase})")


def names(targets: Iterable[Target]) -> Sequence[str]:
    """Return the names of an iterable of targets."""
    return [t.name for t in targets]
