"""Thin subprocess wrapper.

Every external CLI invocation in ``cnuas-tools`` goes through this
helper so that:

  - errors carry full context (cmd, returncode, stdout, stderr),
  - tests can monkey-patch a single function instead of every call site,
  - a future native libvirt-python engine can drop in without touching
    the call sites that currently use ``virsh`` or ``qemu-img``.

No shell. No string-joining of arguments. The caller passes a list.
"""

from __future__ import annotations

import os
import shlex
import subprocess
from collections.abc import Mapping, Sequence

from cnuas_tools.log import get_logger

log = get_logger(__name__)


class RunError(RuntimeError):
    """Raised when an external command exits non-zero (and ``check`` is True)."""

    def __init__(
        self,
        cmd: Sequence[str],
        returncode: int,
        stdout: str,
        stderr: str,
    ) -> None:
        self.cmd = list(cmd)
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr
        super().__init__(
            f"Command failed ({returncode}): {shlex.join(self.cmd)}\n"
            f"---stdout---\n{stdout}\n"
            f"---stderr---\n{stderr}"
        )


def run(
    cmd: Sequence[str],
    *,
    capture: bool = True,
    check: bool = True,
    env: Mapping[str, str] | None = None,
    cwd: str | os.PathLike[str] | None = None,
    timeout: float | None = None,
    input_text: str | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run ``cmd`` and return the completed process.

    Args:
        cmd: argv list.
        capture: capture stdout+stderr (default True); set False to let
            output stream to the parent terminal (useful for ``virsh
            console`` and similar interactive commands).
        check: raise :class:`RunError` on non-zero exit (default True).
        env: full environment for the subprocess; None inherits.
        cwd: working directory.
        timeout: seconds.
        input_text: text piped to stdin.

    Returns:
        ``subprocess.CompletedProcess`` with text stdout/stderr.
    """
    log.debug("run: %s", shlex.join(list(cmd)))
    proc = subprocess.run(  # noqa: S603 - argv list, no shell
        list(cmd),
        capture_output=capture,
        text=True,
        env=dict(env) if env is not None else None,
        cwd=os.fspath(cwd) if cwd is not None else None,
        timeout=timeout,
        input=input_text,
        check=False,
    )
    if check and proc.returncode != 0:
        raise RunError(cmd, proc.returncode, proc.stdout or "", proc.stderr or "")
    return proc


def which(prog: str) -> str | None:
    """Return absolute path to ``prog`` on $PATH or None."""
    from shutil import which as _which

    return _which(prog)


def require(prog: str) -> str:
    """Return path to ``prog``; raise FileNotFoundError if not present."""
    p = which(prog)
    if p is None:
        raise FileNotFoundError(
            f"Required command not found: {prog!r}. Install it via apt or your "
            f"distribution's package manager."
        )
    return p
