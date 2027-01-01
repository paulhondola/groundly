"""The egress proxy around a real sandbox: what a command inside reaches through it, and what
it cannot do to the service that serves it. The proxy's own rules are in test_proxy.py."""

import asyncio
import logging
import sys
import textwrap

import pytest
from groundly_sandbox import app as sandbox_app
from groundly_sandbox import proxy

from tests.sandbox.linux import (
    SUPPORTED,
    body,
    nothing_left,
    python,
    python_launch,
    run_folders,
    sandbox,
    until,
)
from tests.sandbox.stand_in import PUBLIC, StandIn

pytestmark = [
    pytest.mark.slow,
    pytest.mark.skipif(sys.platform != "linux", reason="bubblewrap is Linux only"),
]

if sys.platform == "linux":
    from groundly_sandbox import bubblewrap

HOST = "allowed.test"

INSIDE = """
import os, socket, time

PORT = int(os.environ["HTTPS_PROXY"].rsplit(":", 1)[1])

def connect():
    return socket.create_connection(("127.0.0.1", PORT), timeout=10)

def read(s):
    try:
        return s.recv(4096)
    except ConnectionError:
        return b""

def ask(head):
    s = connect()
    s.sendall(head)
    return s, read(s).split(b"\\r\\n")[0].decode()

def request(target="allowed.test:443"):
    return f"CONNECT {target} HTTP/1.1\\r\\n\\r\\n".encode()
"""


def inside(code: str) -> str:
    return INSIDE + textwrap.dedent(code)


async def test_a_run_reaches_only_its_host():
    lookups = []

    def resolve(host):
        lookups.append(host)
        # Public for the launch's check and the first request, then this computer's.
        return [PUBLIC] if len(lookups) < 3 else ["127.0.0.1"]

    heads = [
        "request()",
        "request('other.test:443')",
        "request('allowed.test.:443')",
        "request('Allowed.test:443')",
        "request('allowed.test:80')",
        f"request('{PUBLIC}:443')",
        "b'GET http://allowed.test/ HTTP/1.1\\r\\n\\r\\n'",
        "request()",
    ]
    code = inside(f"""
        for head in [{", ".join(heads)}]:
            s, status = ask(head)
            print(status, flush=True)
            if " 200 " in status:
                s.sendall(b"through")
                print(read(s))
            s.close()
    """)
    async with (
        StandIn() as far,
        sandbox(supported=SUPPORTED, resolve=resolve, connect=far.connect) as client,
    ):
        said = (await python(client, code, hosts=[HOST])).splitlines()
        forbidden = "HTTP/1.1 403 Forbidden"
        assert said[0] == "HTTP/1.1 200 Connection established"
        assert said[2:] == [forbidden] * 7, said
        # The check's connection and the first request's.
        assert far.asked == [PUBLIC, PUBLIC]
        assert lookups == [HOST] * 3
        assert b"through" in far.received


async def test_a_launch_that_names_no_host_reaches_none():
    code = inside("s, status = ask(request()); print(status)")
    async with (
        StandIn() as far,
        sandbox(supported=SUPPORTED, resolve=lambda host: [PUBLIC], connect=far.connect) as client,
    ):
        assert await python(client, code) == "HTTP/1.1 403 Forbidden\n"
        assert far.asked == []


async def test_a_run_cannot_starve_the_service():
    code = inside("""
        held = [connect() for _ in range(32)]
        print("full", flush=True)
        opened = 0
        while True:
            s = connect()
            read(s)
            s.close()
            opened += 1
            if opened == 50:
                print("flooding", flush=True)
    """)
    async with sandbox(supported=SUPPORTED) as client:
        run = await python_launch(client, code)
        await until(client, run, "flooding")
        async with asyncio.timeout(1):
            assert (await client.get("/health")).json()["working"] == [run.id]
        async with asyncio.timeout(5):
            assert (await client.delete(f"/sandboxes/{run.id}")).status_code == 204
        nothing_left()


async def test_the_limits_hold_in_the_sandbox(monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    full = inside("""
        held = [connect() for _ in range(32)]
        print("last", read(connect()))
        held[-1].sendall(request())
        print(read(held[-1]).split(b"\\r\\n")[0])
    """)
    heads = inside("""
        s, status = ask(
            b"CONNECT canary.test:443 HTTP/1.1\\r\\nX: " + b"a" * 9000 + b"\\r\\n\\r\\n"
        )
        print(status)
        s = connect()
        s.sendall(b"CONNECT ")
        started = time.monotonic()
        print(read(s), time.monotonic() - started < 5)
        for _ in range(2):
            print(ask(request("canary.test:443"))[1])
    """)
    async with (
        StandIn() as far,
        sandbox(supported=SUPPORTED, resolve=lambda host: [PUBLIC], connect=far.connect) as client,
    ):
        said = await python(client, full, hosts=[HOST])
        assert said == "last b''\nb'HTTP/1.1 200 Connection established'\n"
        caplog.clear()
        monkeypatch.setattr(proxy, "_HEAD_SECONDS", 0.5)
        forbidden = "HTTP/1.1 403 Forbidden"
        said = await python(client, heads, hosts=[HOST])
        assert said == f"{forbidden}\nb'' True\n{forbidden}\n{forbidden}\n"
    ours = [r for r in caplog.records if r.name == "groundly_sandbox.proxy"]
    assert [r.getMessage() for r in ours] == ["a run asked for an address it may not reach"]
    assert "canary" not in caplog.text


async def test_stop_closes_the_tunnel():
    code = inside("""
        s, status = ask(request())
        print("open", status, flush=True)
        time.sleep(60)
    """)
    async with (
        StandIn() as far,
        sandbox(supported=SUPPORTED, resolve=lambda host: [PUBLIC], connect=far.connect) as client,
    ):
        run = await python_launch(client, code, hosts=[HOST])
        assert "200" in await until(client, run, "open")
        far.ended.clear()  # the launch's check connected once too
        await asyncio.sleep(0.2)
        assert not far.ended.is_set()
        assert (await client.delete(f"/sandboxes/{run.id}")).status_code == 204
        async with asyncio.timeout(5):
            await far.ended.wait()


async def refused(address):
    raise ConnectionRefusedError


async def silent(address):
    await asyncio.sleep(60)


@pytest.mark.parametrize("connect", [refused, silent])
async def test_a_launch_whose_host_is_unreachable_leaves_nothing(connect, monkeypatch):
    monkeypatch.setattr(proxy, "_REACH_SECONDS", 0.5)
    monkeypatch.delenv("HTTPS_PROXY", raising=False)
    monkeypatch.delenv("https_proxy", raising=False)
    started = []

    async def start(*args, **kwargs):
        started.append(args)
        raise AssertionError("bwrap was started")

    monkeypatch.setattr(bubblewrap, "start", start)
    before = run_folders()
    async with sandbox(
        supported=SUPPORTED, resolve=lambda host: [PUBLIC], connect=connect
    ) as client:
        r = await client.post("/sandboxes", json=body(["/usr/bin/true"], hosts=[HOST]))
        assert r.status_code == 503, r.text
        assert r.json()["detail"] == f"Groundly could not reach `{HOST}` from this computer"
        nothing_left()
    assert run_folders() == before and started == []


@pytest.mark.parametrize("how", ["fails", "is cancelled"])
async def test_a_proxy_that_is_never_served_leaves_nothing(how, monkeypatch):
    """The sandbox has started and no one owns it yet."""
    serving = asyncio.Event()

    async def serve(self, listener):
        serving.set()
        if how == "fails":
            raise OSError(24, "Too many open files")
        await asyncio.sleep(60)

    monkeypatch.setattr(sandbox_app.Proxy, "serve", serve)
    before = run_folders()
    async with sandbox(supported=SUPPORTED) as client:
        posting = asyncio.create_task(
            client.post("/sandboxes", json=body(["/usr/bin/sleep", "60"]))
        )
        await serving.wait()
        if how == "fails":
            assert (await posting).status_code == 503
        else:
            posting.cancel()
            await asyncio.wait([posting])
        nothing_left()
        assert run_folders() == before
