"""`python -m groundly_server`: Core. Started by `groundly start`; supervises the RAG service
on demand, serves 127.0.0.1:<port>, and announces itself in start.json once it listens."""

import asyncio
import logging
import signal
import socket
import sys

import uvicorn
from groundly_contracts.runtime import read_start, remove_start, write_start
from groundly_telemetry import setup_logging, setup_tracing, shutdown_tracing

from groundly_server.app import build_app
from groundly_server.infra.bridge import bridge_supervisor
from groundly_server.infra.rag import rag_supervisor
from groundly_server.infra.sandbox import sandbox_supervisor
from groundly_server.settings import ConfigError, Settings

logger = logging.getLogger(__name__)


def _answers(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=0.5):
            return True
    except OSError:
        return False


def _bind(port: int) -> socket.socket | None:
    """Bind Core's port before anything else starts, so a taken port costs no RAG process.
    SO_REUSEADDR lets a restart bind past TIME_WAIT, but on macOS it also binds beside another
    program's wildcard listener, and browsers try ::1 first; so anything answering on either
    loopback address means the port is taken."""
    if _answers("127.0.0.1", port) or _answers("::1", port):
        return None
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind(("127.0.0.1", port))
    except OSError:
        sock.close()
        return None
    return sock


_server: uvicorn.Server | None = None


def _on_signal(_signum, _frame) -> None:
    """uvicorn re-raises the signal that stopped it once it has shut down; with the default
    handler that kills Core before it removes start.json and stops the RAG service. Before
    uvicorn runs, a signal interrupts startup instead."""
    if _server is None:
        raise KeyboardInterrupt
    _server.should_exit = True


async def _serve(settings: Settings, sock: socket.socket) -> None:
    global _server
    worker = rag_supervisor(settings)
    bridge = bridge_supervisor(settings)
    sandbox = sandbox_supervisor(settings)
    try:
        app = build_app(settings, worker, bridge, sandbox)
        server = _server = uvicorn.Server(
            uvicorn.Config(
                app,
                log_level="warning",
                log_config=None,
                timeout_graceful_shutdown=5,
                proxy_headers=False,
            )
        )
        serving = asyncio.create_task(server.serve(sockets=[sock]))
        while not server.started and not serving.done():
            await asyncio.sleep(0.05)
        if server.started:
            write_start(settings.port)
        await serving
    finally:
        remove_start()
        # The bridge first: it ends its runs through the sandbox.
        for service in (bridge, sandbox, worker):
            try:
                await service.shutdown()
            except Exception:
                logger.exception("could not stop a service")


def main() -> None:
    try:
        settings = Settings.from_env()
    except ConfigError as exc:
        sys.exit(str(exc))
    running = read_start()
    if running is not None:
        sys.exit(f"Groundly is already running at {running.url}")
    sock = _bind(settings.port)
    if sock is None:
        sys.exit(f"port {settings.port} is in use — another program holds it")
    setup_logging()
    setup_tracing("groundly-server", settings.home / "traces.db")
    signal.signal(signal.SIGTERM, _on_signal)
    signal.signal(signal.SIGINT, _on_signal)
    try:
        asyncio.run(_serve(settings, sock))
    except KeyboardInterrupt:
        pass
    except RuntimeError as exc:
        sys.exit(str(exc))
    finally:
        shutdown_tracing()


if __name__ == "__main__":
    main()
