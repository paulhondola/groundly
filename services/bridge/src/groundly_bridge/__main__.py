"""`python -m groundly_bridge`: the ACP bridge service, spawned by Core on a private loopback
port."""

import contextlib
import os
import signal
import socket
import sys

import uvicorn
from groundly_contracts.runtime import home
from groundly_telemetry import setup_logging, setup_tracing, shutdown_tracing
from groundly_telemetry.service import exit_at_eof, write_port

from groundly_bridge.app import create_app


def _on_signal(_signum, _frame) -> None:
    """uvicorn re-raises the signal that stopped it once it has shut down; with the default
    handler that kills the service before it flushes its last span batch."""
    raise SystemExit(0)


def main() -> None:
    token = os.environ.pop("GROUNDLY_BRIDGE_TOKEN")  # the relay never inherits it
    out = os.dup(1)
    os.dup2(2, 1)
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    sock.listen()

    try:
        write_port(out, sock.getsockname()[1])
        setup_logging()
        setup_tracing("groundly-bridge", home() / "traces.db")
        try:
            signal.signal(signal.SIGTERM, _on_signal)
            exit_at_eof(sys.stdin.buffer)
            config = uvicorn.Config(
                create_app(token=token),
                log_level="warning",
                log_config=None,
                # A waiting events request must not use up the time the lifespan needs to end
                # the runs before the lifeline's deadline.
                timeout_graceful_shutdown=1,
                proxy_headers=False,
            )
            uvicorn.Server(config).run(sockets=[sock])
        finally:
            shutdown_tracing()
    finally:
        with contextlib.suppress(OSError):
            sock.close()


if __name__ == "__main__":
    main()
