"""Keep one hub to a port.

The web server library asks to reuse its address. On Windows that lets a second hub listen on a port that
is already taken, and each request then goes to either one, possibly to a copy running older code.
"""

from __future__ import annotations

import errno
import os
import socket

_TAKEN = {errno.EADDRINUSE, errno.EACCES, 10013, 10048}  # the last two are the Windows socket codes


class PortTaken(RuntimeError):
    """Another program already holds the port."""


def reserve_port(host: str, port: int) -> socket.socket:
    """Hold the port while the hub loads, so a second one stops at once. Close it just before serving."""
    family, kind, protocol, _, address = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)[0]
    held = socket.socket(family, kind, protocol)
    try:
        if os.name != "nt":
            # Elsewhere this only allows a prompt restart. It never lets two programs share a port.
            held.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        held.bind(address)
    except OSError as exc:
        held.close()
        if exc.errno in _TAKEN:
            raise PortTaken(
                f"{host}:{port} is already in use, most likely by a hub that is already running. "
                "Not starting a second one."
            ) from exc
        raise
    return held


def refuse_shared_port() -> None:
    """Make the web server fail to start, rather than share, when its port is taken."""
    if os.name == "nt":
        from werkzeug.serving import BaseWSGIServer

        BaseWSGIServer.allow_reuse_address = False
