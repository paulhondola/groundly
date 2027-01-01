"""The egress proxy on a loopback listener, with a stand-in behind its way out. The sandbox
around it is in test_egress.py."""

import asyncio
import logging
import socket
import sys
import time
from contextlib import asynccontextmanager

import pytest
from groundly_sandbox import proxy

from tests.sandbox.service import SUPPORTED, body, sandbox
from tests.sandbox.stand_in import PUBLIC, StandIn

HOST = "allowed.test"
REFUSED = b"HTTP/1.1 403 Forbidden\r\n\r\n"
BAD_GATEWAY = b"HTTP/1.1 502 Bad Gateway\r\n\r\n"
ESTABLISHED = b"HTTP/1.1 200 Connection established\r\n\r\n"


def public_only(host: str) -> list[str]:
    return [PUBLIC]


@asynccontextmanager
async def served(resolve=public_only, connect=None, hosts=(HOST,)):
    """A served proxy, its stand-in and its port."""
    async with StandIn() as far:
        out = proxy.Proxy(hosts, resolve=resolve, connect=connect or far.connect)
        listener = socket.create_server(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        await out.serve(listener)
        try:
            yield out, far, port
        finally:
            await out.close()


async def send(port: int, head: bytes) -> tuple[bytes, asyncio.StreamReader, asyncio.StreamWriter]:
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(head)
    async with asyncio.timeout(5):
        reply = await reader.readuntil(b"\r\n\r\n")
    return reply, reader, writer


def request(target: str = f"{HOST}:443") -> bytes:
    return f"CONNECT {target} HTTP/1.1\r\nHost: {target}\r\n\r\n".encode()


async def reply_to(port: int, head: bytes) -> bytes:
    """All the proxy sends on a connection it refuses, which it then closes."""
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(head)
    try:
        async with asyncio.timeout(5):
            return await reader.read()
    finally:
        writer.close()


async def closed(reader: asyncio.StreamReader) -> bytes:
    """What was sent before the other side closed, which a reset also does."""
    try:
        async with asyncio.timeout(5):
            return await reader.read()
    except ConnectionError:
        return b""


@pytest.mark.parametrize(
    ("address", "is_public"),
    [
        ("93.184.216.34", True),
        ("2606:2800:220:1::1", True),
        ("127.0.0.1", False),
        ("10.0.0.1", False),
        ("169.254.169.254", False),
        ("100.64.0.1", False),
        ("224.0.0.1", False),
        ("0.0.0.0", False),
        ("::1", False),
        ("fe80::1", False),
        ("fd00::1", False),
        ("::ffff:10.0.0.1", False),
        ("2002:7f00:1::", False),
        ("64:ff9b::a00:1", False),
        ("64:ff9b::5db8:d822", True),
        # Outside 2000::/3, though `ipaddress` calls them global.
        ("fec0::1", False),
        ("feff::1", False),
        ("::127.0.0.1", False),
        ("::10.0.0.1", False),
        ("::ffff:0:10.0.0.1", False),
        ("::ffff:0:127.0.0.1", False),
        ("::ffff:93.184.216.34", False),
        ("1::1", False),
        ("200::1", False),
        ("4000::1", False),
        ("5f00::1", False),
        ("8000::1", False),
        ("not an address", False),
    ],
)
def test_public_addresses(address, is_public):
    assert proxy.public(address) is is_public


def test_the_default_lookup_gives_addresses():
    assert proxy.lookup("127.0.0.1") == ["127.0.0.1"]


async def test_the_allowed_host_is_connected():
    async with served() as (_, far, port):
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        # What follows the head at once belongs to the tunnel.
        writer.write(request() + b"early ")
        async with asyncio.timeout(5):
            assert await reader.readuntil(b"\r\n\r\n") == ESTABLISHED
            assert await reader.readline() == b"hello\n"
            writer.write(b"ping\n")
            assert await reader.readline() == b"early ping\n"
        writer.close()
        async with asyncio.timeout(5):
            await far.ended.wait()
        assert far.received == b"early ping\n" and far.asked == [PUBLIC]


@pytest.mark.parametrize(
    "head",
    [
        request("other.test:443"),
        request(f"{HOST}.:443"),
        request("Allowed.test:443"),
        request(f"{HOST}:80"),
        request(f"{PUBLIC}:443"),
        f"GET http://{HOST}/ HTTP/1.1\r\n\r\n".encode(),
        f"CONNECT  {HOST}:443 HTTP/1.1\r\n\r\n".encode(),
        b"\r\n\r\n",
    ],
)
async def test_everything_else_is_refused(head):
    async with served() as (_, far, port):
        assert await reply_to(port, head) == REFUSED
        assert far.asked == []


@pytest.mark.parametrize(
    ("addresses", "reply", "asked"),
    [
        (["10.0.0.1"], REFUSED, []),
        (["fec0::1"], REFUSED, []),
        (["10.0.0.1", PUBLIC], ESTABLISHED, [PUBLIC]),
    ],
)
async def test_only_a_public_address_is_connected(addresses, reply, asked):
    async with served(resolve=lambda host: addresses) as (_, far, port):
        got, _, writer = await send(port, request())
        writer.close()
        assert got == reply and far.asked == asked


async def test_the_name_is_looked_up_once_for_each_connection():
    answers = [[PUBLIC], ["127.0.0.1"]]
    async with served(resolve=lambda host: answers.pop(0)) as (_, far, port):
        first, _, writer = await send(port, request())
        writer.close()
        second = await reply_to(port, request())
        assert (first, second) == (ESTABLISHED, REFUSED)
        assert answers == [] and far.asked == [PUBLIC]


async def hang(address: str):
    await asyncio.sleep(60)
    raise AssertionError


async def refuse(address: str):
    raise ConnectionRefusedError


@pytest.mark.parametrize("connect", [hang, refuse])
async def test_an_unreachable_host_is_a_bad_gateway(connect, monkeypatch):
    monkeypatch.setattr(proxy, "_EACH_SECONDS", 0.3)
    async with served(connect=connect) as (_, _, port):
        assert await reply_to(port, request()) == BAD_GATEWAY


async def test_a_failed_lookup_is_a_bad_gateway():
    def fails(host):
        raise socket.gaierror(8, "no such name")

    async with served(resolve=fails) as (_, _, port):
        assert await reply_to(port, request()) == BAD_GATEWAY


@pytest.mark.parametrize("first", [hang, refuse])
async def test_the_second_address_is_tried(first, monkeypatch):
    monkeypatch.setattr(proxy, "_EACH_SECONDS", 0.3)
    asked = []
    async with StandIn() as far:

        async def connect(address):
            asked.append(address)
            return await (first(address) if len(asked) % 2 else far.connect(address))

        two = ["2606:2800:220:1::1", PUBLIC]
        async with served(resolve=lambda host: two, connect=connect) as (out, _, port):
            reply, _, writer = await send(port, request())
            writer.close()
            assert reply == ESTABLISHED and asked == two
            await out.check()
            assert asked == two * 2


async def test_a_head_that_is_too_long_is_refused():
    async with served() as (_, far, port):
        long = request().removesuffix(b"\r\n") + b"X: " + b"a" * 9000 + b"\r\n\r\n"
        assert await reply_to(port, long) == REFUSED
        assert far.asked == []
        reply, _, writer = await send(port, request())  # the control
        writer.close()
        assert reply == ESTABLISHED


async def test_a_head_that_is_too_slow_is_closed(monkeypatch):
    monkeypatch.setattr(proxy, "_HEAD_SECONDS", 0.3)
    async with served() as (_, far, port):
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        writer.write(b"CONNECT ")
        assert await closed(reader) == b""
        writer.close()
        assert far.asked == []


async def test_the_thirty_third_connection_is_closed():
    async with served() as (_, _, port):
        held = [await asyncio.open_connection("127.0.0.1", port) for _ in range(32)]
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        assert await closed(reader) == b""
        writer.close()
        # All 32 are still served: the last of them is.
        held[-1][1].write(request())
        async with asyncio.timeout(5):
            assert await held[-1][0].readuntil(b"\r\n\r\n") == ESTABLISHED
        held[0][1].close()
        async with asyncio.timeout(5):
            while True:  # until the proxy has seen that one end
                try:
                    reply, _, again = await send(port, request())
                    break
                except (asyncio.IncompleteReadError, ConnectionError):
                    await asyncio.sleep(0.01)
        assert reply == ESTABLISHED
        for _, other in [*held, (None, again)]:
            other.close()


async def test_close_ends_every_connection():
    async with served() as (out, far, port):
        _, reader, writer = await send(port, request())
        silent, quiet = await asyncio.open_connection("127.0.0.1", port)
        await asyncio.sleep(0.05)
        await out.close()
        assert await closed(reader) in (b"", b"hello\n")
        assert await closed(silent) == b""
        async with asyncio.timeout(5):
            await far.ended.wait()
        with pytest.raises(ConnectionError):
            await asyncio.open_connection("127.0.0.1", port)
        writer.close()
        quiet.close()


async def test_a_refused_name_is_in_no_log(caplog):
    caplog.set_level(logging.DEBUG)
    async with served() as (_, _, port):
        await reply_to(port, b"canary-garbage\r\n\r\n")
        over_long = b"CONNECT canary.test:443 HTTP/1.1\r\nX: " + b"a" * 9000 + b"\r\n\r\n"
        assert await reply_to(port, over_long) == REFUSED
        assert [r for r in caplog.records if r.name.startswith("groundly")] == []
        for _ in range(2):
            assert await reply_to(port, request("canary.test:443")) == REFUSED
    ours = [r for r in caplog.records if r.name.startswith("groundly")]
    assert [(r.levelname, r.getMessage()) for r in ours] == [
        ("WARNING", "a run asked for an address it may not reach")
    ]
    assert "canary" not in caplog.text


def no_name(host):
    raise socket.gaierror(8, "no such name")


def never_answers(host):
    time.sleep(2)
    return [PUBLIC]


@pytest.mark.parametrize(
    ("resolve", "connect"),
    [(no_name, None), (public_only, refuse), (never_answers, None), (lambda h: ["10.0.0.1"], None)],
)
async def test_the_check_names_the_host(resolve, connect, monkeypatch):
    monkeypatch.setattr(proxy, "_REACH_SECONDS", 0.3)
    monkeypatch.delenv("HTTPS_PROXY", raising=False)
    monkeypatch.delenv("https_proxy", raising=False)

    async def forbidden(*args, **kwargs):
        raise AssertionError("the loop's pool is Stop's")

    monkeypatch.setattr(asyncio, "to_thread", forbidden)
    loop = asyncio.get_running_loop()
    monkeypatch.setattr(loop, "run_in_executor", forbidden)
    async with served(resolve=resolve, connect=connect) as (out, far, _):
        with pytest.raises(proxy.Unreachable) as raised:
            async with asyncio.timeout(5):
                await out.check()
    assert str(raised.value) == f"Groundly could not reach `{HOST}` from this computer"
    assert far.asked == []


@pytest.mark.parametrize("name", ["HTTPS_PROXY", "https_proxy"])
async def test_the_check_names_the_proxy_variable_and_not_its_value(name, monkeypatch):
    monkeypatch.delenv("HTTPS_PROXY", raising=False)
    monkeypatch.delenv("https_proxy", raising=False)
    monkeypatch.setenv(name, "http://user:SECRET@proxy.test:3128")
    async with served(connect=refuse) as (out, _, _):
        with pytest.raises(proxy.Unreachable) as raised:
            await out.check()
    sentence = str(raised.value)
    assert sentence == (
        f"Groundly could not reach `{HOST}` from this computer"
        f" — it doesn't use the proxy set in {name} yet"
    )
    assert "SECRET" not in sentence and "proxy.test" not in sentence


async def test_the_check_connects_once_to_each_host_and_closes():
    async with served(hosts=("one.test", "two.test")) as (out, far, _):
        await out.check()
        assert far.asked == [PUBLIC, PUBLIC] and far.received == b""
        async with asyncio.timeout(5):
            await far.ended.wait()


async def test_hosts_have_no_effect_without_bubblewrap(tmp_path):
    called = []

    def resolve(host):
        called.append(host)
        return [PUBLIC]

    async def connect(address):
        called.append(address)
        raise ConnectionRefusedError

    async with sandbox(
        confine=lambda request, folder: request.argv,
        supported=SUPPORTED,
        resolve=resolve,
        connect=connect,
    ) as client:
        r = await client.post("/sandboxes", json=body([sys.executable, "-c", ""], hosts=[HOST]))
        assert r.status_code == 201, r.text
    assert called == []
