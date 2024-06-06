"""Low-level JSON-over-UNIX-socket transport.

Matches the framing used by the existing ``cnuas-cli`` and ``cnuaslink-cli``
clients so this transport talks to the unmodified daemons:

* ``cnuas-vswitchd`` expects one JSON object terminated by a newline.
* ``cnuasgpu-link-switchd`` expects a bare JSON object (no trailing newline).

Both reply with a single JSON object terminated by a newline.
"""

from __future__ import annotations

import json
import socket
from typing import Any

from .errors import CommandError, ComponentUnavailable


def request(
    socket_path: str,
    payload: dict[str, Any],
    *,
    component: str,
    newline: bool = True,
    timeout: float = 5.0,
) -> dict[str, Any]:
    """Send ``payload`` to ``socket_path`` and return the decoded response.

    Raises :class:`ComponentUnavailable` if the socket cannot be reached and
    :class:`CommandError` if the daemon replies with ``status != "ok"`` or an
    undecodable response.
    """

    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        try:
            sock.connect(socket_path)
        except (FileNotFoundError, ConnectionRefusedError, OSError) as exc:
            raise ComponentUnavailable(
                component, f"cannot connect to {socket_path} ({exc})"
            ) from exc

        data = json.dumps(payload)
        if newline:
            data += "\n"
        sock.sendall(data.encode())

        buf = b""
        while b"\n" not in buf:
            chunk = sock.recv(8192)
            if not chunk:
                break
            buf += chunk
    finally:
        sock.close()

    try:
        response = json.loads(buf.decode().strip())
    except (ValueError, UnicodeDecodeError) as exc:
        raise CommandError(component, f"invalid response ({exc})") from exc

    if isinstance(response, dict) and response.get("status") == "error":
        raise CommandError(component, str(response.get("message", "unknown error")))
    return response
