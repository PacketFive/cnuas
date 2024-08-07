"""Target subpackage - one module per Debian package we produce.

The :mod:`._core` module holds the abstract base, registry, and stubs.
This package's ``__init__`` re-exports them so callers can write::

    from cnuas_tools.pkg.targets import Target, register, BuildContext, ...

without caring about the internal layout.
"""

from cnuas_tools.pkg.targets._core import (
    BuildContext,
    BuildResult,
    StubTarget,
    Target,
    available_targets,
    get_target,
    names,
    register,
)

__all__ = [
    "BuildContext",
    "BuildResult",
    "StubTarget",
    "Target",
    "available_targets",
    "get_target",
    "names",
    "register",
]
