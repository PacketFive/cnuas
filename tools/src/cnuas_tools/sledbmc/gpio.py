"""Reading and driving the sled BMC's GPIO pins.

QEMU's ``aspeed_gpio`` model registers one QOM boolean property per pin, named
``gpio<GROUP><INDEX>`` (``gpioE0``, ``gpioV4``, ...), on the GPIO controller
object. Reading the property gives the pin's current level and writing it
drives the pin as if something external had. That is the whole mechanism the
bridge stands on: the BMC's firmware sees ordinary GPIO, and the host sees
ordinary QMP.

Only pins present in the SoC's input/output masks get a property. On the
AST2600 that is 208 of them, which covers every group the sled uses; a
mistyped pin name surfaces as a :class:`QmpError` on first access rather than
silently reading as low, which is the failure mode worth having.
"""

from __future__ import annotations

import logging
import re
from abc import ABC, abstractmethod
from pathlib import Path

from .qmp import QmpClient, QmpError

log = logging.getLogger(__name__)

#: Default QOM path of the AST2600 GPIO controller.
ASPEED_GPIO_PATH = "/machine/soc/gpio"

_PIN_RE = re.compile(r"^gpio[A-Z]{1,2}[0-7]$")


def validate_pin(name: str) -> str:
    """Return *name* if it looks like an aspeed pin property, else raise."""
    if not _PIN_RE.match(name):
        raise ValueError(
            f"{name!r} is not an aspeed GPIO property name " "(expected e.g. 'gpioE0' or 'gpioAA3')"
        )
    return name


class GpioBackend(ABC):
    """The pins the bridge can see, abstracted for testing."""

    @abstractmethod
    def get(self, pin: str) -> bool:
        """Read a pin's level."""

    @abstractmethod
    def set(self, pin: str, level: bool) -> None:
        """Drive a pin to *level*."""


class QmpGpio(GpioBackend):
    """GPIO access to a running BMC through its QMP monitor.

    The connection is made lazily and re-made on failure. A BMC that is
    restarted underneath the bridge should cost a poll interval, not a
    crashed daemon.
    """

    def __init__(
        self,
        socket_path: str | Path,
        *,
        qom_path: str = ASPEED_GPIO_PATH,
        timeout: float = 5.0,
    ) -> None:
        self._socket_path = str(socket_path)
        self._qom_path = qom_path
        self._timeout = timeout
        self._client: QmpClient | None = None

    def _connected(self) -> QmpClient:
        if self._client is None:
            client = QmpClient(self._socket_path, timeout=self._timeout)
            client.connect()
            self._client = client
            log.debug("connected to BMC QMP at %s", self._socket_path)
        return self._client

    def _drop(self) -> None:
        if self._client is not None:
            self._client.close()
            self._client = None

    def get(self, pin: str) -> bool:
        try:
            return bool(self._connected().qom_get(self._qom_path, pin))
        except QmpError:
            self._drop()
            raise

    def set(self, pin: str, level: bool) -> None:
        try:
            self._connected().qom_set(self._qom_path, pin, bool(level))
        except QmpError:
            self._drop()
            raise

    def close(self) -> None:
        self._drop()
