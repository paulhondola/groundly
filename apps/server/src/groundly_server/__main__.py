"""`python -m groundly_server`: Core. Started by `groundly start`; supervises the RAG service
on demand, serves 127.0.0.1:<port>, and announces itself in start.json once it listens."""

import asyncio
import logging
import os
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
    """Take Core's port before anything else starts, so a taken port costs no RAG process. The
    socket listens from here and is closed only by the end of the process: a port that refuses a
    connection is a Core that has ended, and no second Core runs beside one that is ending.
    SO_REUSEADDR lets a restart bind past TIME_WAIT, but on macOS it also binds beside another
    program's wildcard listener, and browsers try ::1 first; so anything answering on either
    loopback address means the port is taken. Windows would let two programs hold one port
    with it."""
    if _answers("127.0.0.1", port) or _answers("::1", port):
        return None
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if os.name != "nt":
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind(("127.0.0.1", port))
        sock.listen()  # Linux lets two programs bind, and refuses the second one here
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


async def _until_over(server: uvicorn.Server, sock: socket.socket) -> int:
    """Serve until the server is over; its exit code. uvicorn ends a failed start with
    SystemExit. Escaping a task, that stops the loop at once, before the services are shut
    down."""
    try:
        await server.serve(sockets=[sock.dup()])  # uvicorn closes what it gets
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 1
    return 0


async def _serve(settings: Settings, sock: socket.socket) -> int:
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
        serving = asyncio.create_task(_until_over(server, sock))
        while not server.started and not serving.done():
            await asyncio.sleep(0.05)
        if server.started:
            write_start(settings.port)
        return await serving
    finally:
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
        sys.exit(
            f"port {settings.port} is in use — another program holds it,"
            " or Groundly is still stopping"
        )
    setup_logging()
    setup_tracing("groundly-server", settings.home / "traces.db")
    signal.signal(signal.SIGTERM, _on_signal)
    signal.signal(signal.SIGINT, _on_signal)
    code = 1
    try:
        # Never closed: closing it, as asyncio.run does, waits for every thread.
        code = asyncio.Runner().run(_serve(settings, sock))
    except KeyboardInterrupt:
        code = 0
    except RuntimeError as exc:
        print(exc, file=sys.stderr, flush=True)  # os._exit flushes nothing
    except BaseException:
        logger.exception("Core ended with an error")
    finally:
        # A thread that still hashes, copies or packs is cut off, as a crash would cut it, so
        # nothing may stand between here and the end.
        try:
            shutdown_tracing()
        finally:
            try:
                remove_start()
            finally:
                os._exit(code)


if __name__ == "__main__":
    main()
