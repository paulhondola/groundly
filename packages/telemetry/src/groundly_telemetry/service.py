"""What every private service's entry point shares: the bearer check, the report of its port to
Core and the exit when Core's end of stdin closes. No web framework is imported here."""

import hmac
import json
import os
import signal
import threading
import time
from typing import BinaryIO

import psutil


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
