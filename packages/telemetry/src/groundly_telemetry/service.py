"""What every private service's entry point shares: the bearer check, its start-up with the report
of its port to Core, and the exit when Core's end of stdin closes. No web framework is imported
here."""

import contextlib
import hmac
import json
import os
import signal
import socket
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import BinaryIO

import psutil

from groundly_telemetry import setup_logging, setup_tracing, shutdown_tracing


class BearerToken:
    """Every request, unknown paths included, carries Core's token or gets a 401."""

    def __init__(self, app, token: str, name: str) -> None:
        self.app = app
        self._expected = f"Bearer {token}".encode()
        self._refusal = json.dumps({"detail": f"missing or wrong {name} token"}).encode()

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] == "http":
            given = dict(scope["headers"]).get(b"authorization", b"")
            if not hmac.compare_digest(given, self._expected):
                await send(
                    {
                        "type": "http.response.start",
                        "status": 401,
                        "headers": [
                            (b"content-type", b"application/json"),
                            (b"content-length", str(len(self._refusal)).encode()),
                        ],
                    }
                )
                await send({"type": "http.response.body", "body": self._refusal})
                return
        await self.app(scope, receive, send)


def write_port(out_fd: int, port: int) -> None:
    try:
        os.write(out_fd, f"{port}\n".encode())
    finally:
        os.close(out_fd)


def kill_descendants() -> None:
    try:
        children = psutil.Process(os.getpid()).children(recursive=True)
    except psutil.Error:
        children = []
    for child in children:
        try:
            child.kill()
        except psutil.Error:
            pass
    if children:
        psutil.wait_procs(children, timeout=1.0)


def exit_at_eof(stream: BinaryIO, grace: float = 5) -> None:
    """Watch `stream` in a daemon thread; on EOF, send SIGTERM, wait `grace` seconds, then
    force-kill descendants and exit if the process is still running."""

    def _watch() -> None:
        # The descriptor, not the stream: a buffered read holds the stream's lock, and an
        # interpreter that stops while a daemon thread holds it aborts with a fatal error.
        while True:
            try:
                if not os.read(stream.fileno(), 4096):
                    break
            except (OSError, ValueError):
                break
        # SIGTERM on Windows terminates immediately, skipping descendant cleanup.
        if grace > 0 and os.name != "nt":
            try:
                os.kill(os.getpid(), signal.SIGTERM)
            except OSError:
                pass
            time.sleep(grace)
        kill_descendants()
        os._exit(1)

    threading.Thread(target=_watch, name="lifeline", daemon=True).start()


def _on_signal(_signum, _frame) -> None:
    """uvicorn re-raises the signal that stopped it once it has shut down; with the default
    handler that kills the service before it flushes its last span batch."""
    raise SystemExit(0)


@contextlib.contextmanager
def private_port(service: str, traces_db: Path) -> Iterator[socket.socket]:
    """A private service's loopback socket, with its port reported to Core, logging and tracing
    set up, and its end tied to Core's. Take the token before, and build the app inside."""
    out = os.dup(1)
    os.dup2(2, 1)
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    sock.listen()
    try:
        write_port(out, sock.getsockname()[1])
        setup_logging()
        setup_tracing(service, traces_db)
        try:
            signal.signal(signal.SIGTERM, _on_signal)
            exit_at_eof(sys.stdin.buffer)
            yield sock
        finally:
            shutdown_tracing()
    finally:
        with contextlib.suppress(OSError):
            sock.close()
