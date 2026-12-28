"""Keep the Event API running on this computer, so 3000 and the other parts have somewhere to send events.

Two things run it: the hub on Windows, and the obeos-event-api service on Linux. Whoever comes second waits,
and takes over if the first one ends.
"""

from __future__ import annotations

import json
import sys
import threading
from typing import Any, Callable, Optional
from urllib.request import ProxyHandler, build_opener

from .hub_port import PortTaken, refuse_shared_port, reserve_port

HOST = "127.0.0.1"
PORT = 8000
EVENT_URL = f"http://{HOST}:{PORT}/events/v1/publish"
_LOCAL_NAMES = {"127.0.0.1", "localhost"}


def event_api_answering(port: int = PORT) -> bool:
    """Whether OBEOS's own Event API answers. EarthGlass uses the same port and also has /health."""
    try:
        with build_opener(ProxyHandler({})).open(f"http://{HOST}:{port}/health", timeout=2) as response:
            return json.load(response).get("service") == "blackfong_control_plane"
    except (OSError, ValueError, AttributeError):
        return False


def _default_app() -> Any:
    from .event_api import create_app

    return create_app()


def _refuse_other_names(app: Any) -> None:
    """Turn away web pages that reach this computer through a domain of their own (DNS rebinding)."""
    from urllib.parse import urlsplit

    from flask import abort, request

    @app.before_request
    def only_local_names() -> None:
        if urlsplit(f"//{request.host}").hostname not in _LOCAL_NAMES:
            abort(403)


class EventApiKeeper:
    """Serve the Event API whenever its port is free. Never raises: the hub must run without it."""

    def __init__(
        self,
        *,
        port: int = PORT,
        app_factory: Callable[[], Any] = _default_app,
        retry_seconds: float = 15,
    ) -> None:
        self.port = port
        self.state = "starting"
        self._app_factory = app_factory
        self._app: Any = None
        self._retry_seconds = retry_seconds
        self._stop = threading.Event()
        self._server: Any = None
        self._thread: Optional[threading.Thread] = None

    def start(self) -> "EventApiKeeper":
        self._thread = threading.Thread(target=self.run, name="obeos-event-api", daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        server = self._server
        if server is not None:
            server.shutdown()
        if self._thread is not None:
            self._thread.join(timeout=5)

    def run(self) -> None:
        while not self._stop.is_set():
            try:
                if event_api_answering(self.port):
                    self._report("external", "is already running; this one waits and takes over if it ends")
                else:
                    self._serve()
            except PortTaken:
                self._report("port_taken", "cannot start: another program has the port. Trying again until it is free")
            except (Exception, SystemExit) as exc:  # werkzeug exits when it cannot have the port
                self._report("failed", f"failed ({type(exc).__name__}: {exc}). Trying again")
            self._stop.wait(self._retry_seconds)

    def _serve(self) -> None:
        reservation = reserve_port(HOST, self.port)
        try:
            from werkzeug.serving import WSGIRequestHandler, make_server

            class QuietHandler(WSGIRequestHandler):
                def log_request(self, *args: Any) -> None:
                    """One that waits asks for /health every few seconds."""

            if self._app is None:
                app = self._app_factory()
                _refuse_other_names(app)
                self._app = app
            refuse_shared_port()
        finally:
            reservation.close()
        server = make_server(HOST, self.port, self._app, threaded=True, request_handler=QuietHandler)
        self._server = server
        try:
            if self._stop.is_set():  # stop() came before there was a server to shut down
                return
            self._report("serving", "is running")
            server.serve_forever()
        finally:
            self._server = None
            server.server_close()

    def _report(self, state: str, message: str) -> None:
        if state != self.state:
            print(f"Event API on http://{HOST}:{self.port} {message}.", file=sys.stderr, flush=True)
        self.state = state
