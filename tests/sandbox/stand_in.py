"""The far end of a tunnel: an echo server on loopback behind the proxy's `connect`, which
records what it is asked for and what it receives. Nothing here is a test."""

import asyncio
from typing import Self

PUBLIC = "93.184.216.34"


class StandIn:
    def __init__(self) -> None:
        self.asked: list[str] = []  # the addresses `connect` was given
        self.received = b""
        self.ended = asyncio.Event()  # a connection to it has closed
        self._writers: list[asyncio.StreamWriter] = []

    async def __aenter__(self) -> Self:
        self._server = await asyncio.start_server(self._serve, "127.0.0.1", 0)
        return self

    async def __aexit__(self, *exc: object) -> None:
        # A server closed with an accept still under way leaks that socket (CPython).
        await asyncio.sleep(0.05)
        self._server.close()
        for writer in self._writers:
            writer.close()

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self._writers.append(writer)
        try:
            writer.write(b"hello\n")
            while data := await reader.read(4096):
                self.received += data
                writer.write(data)
        except ConnectionError:
            pass
        finally:
            self.ended.set()
            writer.close()

    async def connect(self, address: str) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        self.asked.append(address)
        return await asyncio.open_connection(*self._server.sockets[0].getsockname()[:2])
