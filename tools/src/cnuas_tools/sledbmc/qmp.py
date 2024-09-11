"""A small QMP client.

QEMU ships a Python QMP library, but it is not packaged with the emulator we
vendor and pulling it in would make the tools depend on a QEMU source tree.
The protocol needed here is three commands wide, so it is implemented directly.

QMP is line-delimited JSON. The server greets, the client negotiates
capabilities once, and after that every command gets exactly one reply, with
asynchronous events interleaved arbitrarily. Events are dropped rather than
queued: nothing here reacts to them, and keeping them would only grow without
bound.
"""

from __future__ import annotations

import json
import socket
from pathlib import Path
from typing import Any, cast


class QmpError(RuntimeError):
    """A QMP command returned an error, or the connection failed."""


class QmpClient:
    """A connected QMP monitor.

    Not thread safe: one request is in flight at a time, which is all the
    bridge needs and keeps the reply matching trivial.
    """

    def __init__(self, path: str | Path, *, timeout: float = 5.0) -> None:
        self._path = str(path)
        self._timeout = timeout
        self._sock: socket.socket | None = None
        self._file: Any = None

    # ---- connection ----------------------------------------------------

    def connect(self) -> None:
        if self._sock is not None:
            return
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(self._timeout)
        try:
            sock.connect(self._path)
        except OSError as e:
            sock.close()
            raise QmpError(f"cannot connect to QMP socket {self._path}: {e}") from e
        self._sock = sock
        self._file = sock.makefile("rw", encoding="utf-8", newline="\n")

        greeting = self._readline()
        if "QMP" not in greeting:
            raise QmpError(f"not a QMP socket: {greeting!r}")
        self.execute("qmp_capabilities")

    def close(self) -> None:
        if self._file is not None:
            try:
                self._file.close()
            except OSError:
                pass
            self._file = None
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None

    def __enter__(self) -> QmpClient:
        self.connect()
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # ---- protocol ------------------------------------------------------

    def _readline(self) -> dict[str, Any]:
        if self._file is None:
            raise QmpError("QMP client is not connected")
        line = self._file.readline()
        if not line:
            raise QmpError("QMP connection closed by the monitor")
        try:
            return cast("dict[str, Any]", json.loads(line))
        except ValueError as e:
            raise QmpError(f"malformed QMP message: {line!r}") from e

    def execute(self, command: str, **arguments: Any) -> Any:
        """Run one command and return its ``return`` value."""
        if self._file is None:
            raise QmpError("QMP client is not connected")

        request: dict[str, Any] = {"execute": command}
        if arguments:
            request["arguments"] = arguments

        try:
            self._file.write(json.dumps(request) + "\n")
            self._file.flush()
        except OSError as e:
            raise QmpError(f"QMP write failed: {e}") from e

        while True:
            message = self._readline()
            if "event" in message:
                continue
            if "error" in message:
                desc = message["error"].get("desc", message["error"])
                raise QmpError(f"{command} failed: {desc}")
            return message.get("return")

    # ---- QOM helpers ---------------------------------------------------

    def qom_get(self, path: str, property_: str) -> Any:
        return self.execute("qom-get", path=path, property=property_)

    def qom_set(self, path: str, property_: str, value: Any) -> None:
        self.execute("qom-set", path=path, property=property_, value=value)
