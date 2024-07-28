"""Rich-based logging helpers.

Centralised so every subcommand has consistent output: timestamps off
(noisy in a CLI), but level + module name on. ``log.warning`` and above
go to stderr; ``log.info`` and ``log.debug`` go to stdout when verbose.

Usage:
    from cnuas_tools.log import get_logger
    log = get_logger(__name__)
    log.info("doing the thing")
"""

from __future__ import annotations

import logging
from typing import Final

from rich.logging import RichHandler

_DEFAULT_FORMAT: Final[str] = "%(message)s"
_configured: bool = False


def configure(verbose: bool = False) -> None:
    """Install the Rich handler once.

    Idempotent: safe to call from multiple subcommands.
    """
    global _configured
    if _configured:
        return
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format=_DEFAULT_FORMAT,
        datefmt="[%X]",
        handlers=[RichHandler(rich_tracebacks=True, show_path=False, show_time=False)],
    )
    _configured = True


def get_logger(name: str) -> logging.Logger:
    """Return a logger; auto-configures with default settings if needed."""
    if not _configured:
        configure(verbose=False)
    return logging.getLogger(name)
