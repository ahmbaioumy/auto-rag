"""Socket guard for the G3 tests (P1): any attempt to open a network connection fails the test."""

from __future__ import annotations

import socket
from contextlib import contextmanager
from typing import Iterator
from unittest import mock


class NetworkBlockedError(AssertionError):
    """Raised when a test tries to open a network connection."""


def _blocked(*_args: object, **_kwargs: object) -> None:
    raise NetworkBlockedError(socket.__name__)


@contextmanager
def sockets_blocked() -> Iterator[None]:
    with (
        mock.patch.object(socket.socket, "connect", _blocked),
        mock.patch.object(socket.socket, "connect_ex", _blocked),
        mock.patch.object(socket.socket, "sendto", _blocked),
        mock.patch.object(socket, "create_connection", _blocked),
        mock.patch.object(socket, "getaddrinfo", _blocked),
    ):
        if hasattr(socket.socket, "sendmsg"):
            with mock.patch.object(socket.socket, "sendmsg", _blocked):
                yield
        else:
            yield
