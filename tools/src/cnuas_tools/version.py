"""Version string for ``cnuas-tools``.

Single source of truth used by the CLI ``--version`` flag and by anywhere
that needs to stamp produced artefacts. Kept in sync with ``pyproject.toml``
by hand for now; future work could read it via ``importlib.metadata``.
"""

__version__ = "0.2.0"
