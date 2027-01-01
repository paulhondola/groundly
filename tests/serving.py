"""One way to serve an app on a real socket for the length of a test."""

import asyncio
import socket
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from uvicorn import Config, Server


@asynccontextmanager
async def serving(
    app: Any, *, sock: socket.socket | None = None, force_exit: bool = False, **config: Any
) -> AsyncIterator[Server]:
    """Serve `app` until the block ends. `sock` stays the caller's to close."""
    server = Server(Config(app, log_level="warning", **config))
    task = asyncio.create_task(server.serve(sockets=[sock] if sock else None))
    try:
        while not server.started:
            assert not task.done(), "the server did not start"
            await asyncio.sleep(0.01)
        yield server
    finally:
        server.should_exit = True
        server.force_exit = force_exit
        await task


def port_of(server: Server) -> int:
    return server.servers[0].sockets[0].getsockname()[1]
