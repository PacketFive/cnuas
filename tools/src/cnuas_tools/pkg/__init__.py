"""Package-build subcommand group.

Implements ``cnuas-tools pkg list/build/clean``. The actual per-target
logic lives in :mod:`cnuas_tools.pkg.targets`.
"""

from cnuas_tools.pkg.targets import (
    BuildContext,
    BuildResult,
    StubTarget,
    Target,
    available_targets,
    get_target,
)

__all__ = [
    "BuildContext",
    "BuildResult",
    "StubTarget",
    "Target",
    "available_targets",
    "get_target",
]
