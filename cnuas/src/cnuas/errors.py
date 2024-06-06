"""Typed error hierarchy shared by the CLI and the REST API."""

from __future__ import annotations


class CnuasError(Exception):
    """Base class for every Cnuas control-plane error."""

    #: HTTP status the REST layer should map this error to.
    http_status = 500


class ComponentUnavailable(CnuasError):
    """A backend component (socket, device, daemon) could not be reached.

    Raised, for example, when the switch management socket does not exist
    because ``cnuas-vswitchd`` is not running on this host.
    """

    http_status = 503

    def __init__(self, component: str, detail: str) -> None:
        self.component = component
        self.detail = detail
        super().__init__(f"{component} unavailable, {detail}")


class CommandError(CnuasError):
    """A backend accepted the request but reported an error."""

    http_status = 502

    def __init__(self, component: str, message: str) -> None:
        self.component = component
        self.message = message
        super().__init__(f"{component} error, {message}")


class NotFoundError(CnuasError):
    """A requested resource (port, gpu, vm, device) does not exist."""

    http_status = 404


class InvalidRequest(CnuasError):
    """The caller supplied an invalid argument."""

    http_status = 400
