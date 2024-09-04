"""What sits on the far side of the sled BMC's pins.

The bridge does not care that the host is a QEMU guest; it cares that
something can be turned on, turned off, reset and asked whether it is running.
Keeping that behind a four-method interface is what makes the power state
machine testable without a hypervisor, and leaves room for a blade that is
later driven by libvirt or by a remote agent.
"""

from __future__ import annotations

import logging
import shutil
import subprocess
from abc import ABC, abstractmethod
from collections.abc import Sequence

log = logging.getLogger(__name__)


class Blade(ABC):
    """The host controlled by a sled BMC."""

    @abstractmethod
    def is_running(self) -> bool:
        """Return True iff the host is powered on."""

    @abstractmethod
    def power_on(self) -> None:
        """Bring the host up. Idempotent."""

    @abstractmethod
    def power_off(self, *, force: bool = False) -> None:
        """Take the host down: ACPI request, or a hard cut if *force*."""

    @abstractmethod
    def reset(self) -> None:
        """Restart the host without a graceful shutdown."""


class VmBlade(Blade):
    """A Cnuas QEMU blade, driven through ``cnuas-tools vm``.

    Status is answered in-process because the bridge asks on every poll;
    transitions shell out to the CLI so the blade is brought up with exactly
    the arguments an operator would get by hand, rather than a second,
    drifting copy of that logic here.
    """

    def __init__(
        self,
        name: str,
        *,
        cli: str | None = None,
        extra_up_args: Sequence[str] = (),
        timeout: float = 300.0,
    ) -> None:
        self.name = name
        self._cli = cli or shutil.which("cnuas-tools") or "cnuas-tools"
        self._extra_up_args = list(extra_up_args)
        self._timeout = timeout

    def _run(self, args: Sequence[str]) -> None:
        cmd = [self._cli, "vm", *args]
        log.info("blade %s: %s", self.name, " ".join(cmd))
        result = subprocess.run(  # fixed argv, never a shell
            cmd,
            capture_output=True,
            text=True,
            timeout=self._timeout,
            check=False,
        )
        if result.returncode != 0:
            log.error(
                "blade %s: %s exited %d: %s",
                self.name,
                " ".join(cmd),
                result.returncode,
                (result.stderr or result.stdout).strip(),
            )

    def is_running(self) -> bool:
        # Imported lazily: the engine reads on-disk paths at import time in
        # some configurations, and the bridge must stay importable for tests
        # on a host with no Cnuas data directory.
        from cnuas_tools.vm.engine_qemu_direct import QemuDirectEngine

        try:
            return QemuDirectEngine().is_running(self.name)
        except Exception as e:  # status must never kill the loop
            log.warning("blade %s: cannot read state: %s", self.name, e)
            return False

    def power_on(self) -> None:
        self._run(["up", self.name, *self._extra_up_args])

    def power_off(self, *, force: bool = False) -> None:
        self._run(["down", self.name, *(["--force"] if force else [])])

    def reset(self) -> None:
        self.power_off(force=True)
        self.power_on()
