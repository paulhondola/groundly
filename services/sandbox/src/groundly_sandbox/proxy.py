"""A run's one way out: a proxy that takes only `CONNECT`, served by the service on the listener
the stub made inside the sandbox. It passes a request for a host the launch named, to a public
address of it, and nothing else. What a run sends here is never logged: the agent wrote it."""

import asyncio
import ipaddress
import logging
import os
import re
import socket
from collections.abc import Awaitable, Callable, Sequence
from functools import partial

from groundly_sandbox.apart import apart

Streams = tuple[asyncio.StreamReader, asyncio.StreamWriter]
Resolve = Callable[[str], list[str]]  # blocking
Connect = Callable[[str], Awaitable[Streams]]  # to port 443 of an IP address

_HEAD_BYTES = 8192
_HEAD_SECONDS = 10.0
_REACH_SECONDS = 10.0  # for a lookup and the connections after it
_EACH_SECONDS = 3.0  # an IPv6 address that never answers must leave time for IPv4
_CONNECTIONS = 32
_CLOSE_SECONDS = 1.0  # for what is still to be read or sent before a connection is cut
_GLOBAL_V6 = ipaddress.IPv6Network("2000::/3")  # all that is handed out for the internet
_NAT64 = ipaddress.IPv6Network("64:ff9b::/96")  # the one address outside it that passes
_REQUEST = re.compile(rb"CONNECT (\S+):(\d+) HTTP/1\.\d")
_REFUSED = b"HTTP/1.1 403 Forbidden\r\n\r\n"
_BAD_GATEWAY = b"HTTP/1.1 502 Bad Gateway\r\n\r\n"
_ESTABLISHED = b"HTTP/1.1 200 Connection established\r\n\r\n"

_log = logging.getLogger(__name__)


class Unreachable(Exception):
    """A host of the launch can't be reached; the message is for the student."""


def public(address: str) -> bool:
    """Whether an address is one of the internet's, and so is an IPv4 address it carries."""
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    judged: list[ipaddress.IPv4Address | ipaddress.IPv6Address] = [ip]
    if isinstance(ip, ipaddress.IPv6Address):
        carried = ip.sixtofour
        if ip in _NAT64:
            carried = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
        elif ip not in _GLOBAL_V6:
            return False
        if carried:
            judged.append(carried)
    return all(one.is_global and not one.is_multicast for one in judged)


def lookup(host: str) -> list[str]:
    return [str(found[4][0]) for found in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)]


async def connect(address: str) -> Streams:
    return await asyncio.open_connection(address, 443)


def _unreachable(host: str) -> Unreachable:
    sentence = f"Groundly could not reach `{host}` from this computer"
    for name in ("HTTPS_PROXY", "https_proxy"):
        if os.environ.get(name):
            # Never its value, which can hold a password.
            return Unreachable(f"{sentence} — it doesn't use the proxy set in {name} yet")
    return Unreachable(sentence)


async def _pump(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    while data := await reader.read(65536):
        writer.write(data)
        await writer.drain()


async def _relay(one: Streams, other: Streams) -> None:
    """Bytes both ways until either side ends."""
    pumps = [
        asyncio.create_task(_pump(one[0], other[1])),
        asyncio.create_task(_pump(other[0], one[1])),
    ]
    try:
        await asyncio.wait(pumps, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for pump in pumps:
            pump.cancel()
        await asyncio.gather(*pumps, return_exceptions=True)


class Proxy:
    """One run's proxy."""

    def __init__(self, hosts: Sequence[str], *, resolve: Resolve, connect: Connect) -> None:
        self._hosts = tuple(hosts)
        self._resolve = resolve
        self._connect = connect
        self._server: asyncio.Server | None = None
        self._open: dict[asyncio.Task[None], asyncio.StreamWriter] = {}
        self._closed = False
        self._warned = False

    async def check(self) -> None:
        """Connect once to each host, so that a launch says at once what can't be reached."""
        host = ""
        try:
            async with asyncio.timeout(_REACH_SECONDS):
                for host in self._hosts:
                    if (reached := await self._reach(host)) is None:
                        raise _unreachable(host)
                    reached[1].close()
        except (OSError, ValueError) as exc:
            raise _unreachable(host) from exc

    async def serve(self, listener: socket.socket) -> None:
        """Take the listener over: the caller's socket is empty afterwards, so that closing it
        cannot pull the descriptor from under the event loop."""
        taken = socket.socket(fileno=listener.detach())
        self._server = await asyncio.start_server(self._accept, sock=taken, limit=_HEAD_BYTES)

    async def close(self) -> None:
        """Close the listener and every connection."""
        self._closed = True
        if self._server:
            self._server.close()
        tasks = list(self._open)
        # The writer too: a task cancelled before its first step closes nothing.
        for task, writer in self._open.items():
            writer.transport.abort()
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _reach(self, host: str) -> Streams | None:
        """A connection to a public address of `host`, or None if it has none. Raises OSError
        or ValueError if the lookup fails or no address answers."""
        async with asyncio.timeout(_REACH_SECONDS):
            found = await apart(partial(self._resolve, host), _REACH_SECONDS)
            failed = None
            for address in filter(public, found):
                try:
                    async with asyncio.timeout(_EACH_SECONDS):
                        return await self._connect(address)
                except OSError as exc:
                    failed = exc
            if failed:
                raise failed
            return None

    def _accept(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        # Not a coroutine, so a connection counts from the moment it is accepted.
        if self._closed or len(self._open) >= _CONNECTIONS:
            writer.transport.abort()
            return
        task = asyncio.create_task(self._handle(reader, writer))
        self._open[task] = writer
        task.add_done_callback(self._open.pop)

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        writers = [writer]
        try:
            reply, upstream = await self._judge(reader)
            writer.write(reply)
            if upstream:
                writers.append(upstream[1])
                await _relay((reader, writer), upstream)
            else:
                writer.write_eof()
                # Closing on input nobody read would reset the connection, reply and all.
                async with asyncio.timeout(_CLOSE_SECONDS):
                    while await reader.read(65536):
                        pass
            for one in writers:
                one.close()
            async with asyncio.timeout(_CLOSE_SECONDS):
                for one in writers:
                    await one.wait_closed()
        except OSError:  # a side that went away, or one of the limits
            pass
        finally:
            # The place is free only once the sockets are gone, read to the end or not.
            for one in writers:
                one.transport.abort()

    async def _judge(self, reader: asyncio.StreamReader) -> tuple[bytes, Streams | None]:
        """The reply to a request, with the far end if it passes."""
        try:
            async with asyncio.timeout(_HEAD_SECONDS):
                head = await reader.readuntil(b"\r\n\r\n")
        except (asyncio.LimitOverrunError, asyncio.IncompleteReadError):
            return _REFUSED, None
        request = _REQUEST.fullmatch(head.split(b"\r\n", 1)[0])
        if len(head) > _HEAD_BYTES or not request:
            return _REFUSED, None
        host = request[1].decode("latin-1")
        if request[2] != b"443" or host not in self._hosts:
            return self._forbidden(), None
        try:
            upstream = await self._reach(host)
        except (OSError, ValueError):
            return _BAD_GATEWAY, None
        return (_ESTABLISHED, upstream) if upstream else (self._forbidden(), None)

    def _forbidden(self) -> bytes:
        if not self._warned:
            self._warned = True
            _log.warning("a run asked for an address it may not reach")
        return _REFUSED
