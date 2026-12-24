"""The real bubblewrap around real processes, and the same probes run without it. Nothing here
is a test."""

import asyncio
import os
import socket
import subprocess
import sys
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import psutil
from groundly_contracts.sandbox import Launched, Output, SandboxSupport
from groundly_sandbox.app import create_app

# For a test that makes bubblewrap fail: no trial may answer before the launch under test.
SUPPORTED = SandboxSupport(supported=True, cause=None)
PYTHON_READS = [sys.prefix, sys.base_prefix]


@asynccontextmanager
async def sandbox(**kwargs):
    app = create_app(token="t", **kwargs)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app),
            base_url="http://sandbox",
            headers={"Authorization": "Bearer t"},
        ) as client,
    ):
        yield client


def body(argv: list[str], **fields) -> dict:
    return {"argv": argv, "env": {}, "read": [], "write": [], "deny": []} | fields


async def launch(client, argv: list[str], **fields) -> Launched:
    r = await client.post("/sandboxes", json=body(argv, **fields))
    assert r.status_code == 201, r.text
    return Launched.model_validate_json(r.content)


async def output(client, run: Launched, after: int) -> Output:
    r = await client.get(f"/sandboxes/{run.id}/stdout", params={"after": after})
    assert r.status_code == 200, r.text
    return Output.model_validate_json(r.content)


async def until(client, run: Launched, word: str) -> str:
    """The output as far as the line that holds `word`."""
    text = ""
    async with asyncio.timeout(20):
        while word not in text:
            chunk = await output(client, run, len(text))
            assert chunk.data or chunk.exit_code is None, f"ended with: {text}"
            text += chunk.data
    return text


async def send(client, run: Launched, line: str = "go") -> None:
    r = await client.post(f"/sandboxes/{run.id}/stdin", json={"data": line + "\n"})
    assert r.status_code == 204, r.text


async def finish(client, run: Launched) -> tuple[str, int]:
    text, chunk = "", None
    async with asyncio.timeout(120):
        while chunk is None or chunk.exit_code is None:
            chunk = await output(client, run, len(text))
            text += chunk.data
    return text, chunk.exit_code


async def python_launch(client, code: str, **fields) -> Launched:
    fields["read"] = [*PYTHON_READS, *fields.get("read", [])]
    return await launch(client, [sys.executable, "-c", code], **fields)


async def python(client, code: str, **fields) -> str:
    text, exit_code = await finish(client, await python_launch(client, code, **fields))
    assert exit_code == 0, (exit_code, text)
    return text


def unconfined(code: str) -> str:
    done = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, timeout=120, check=False
    )
    assert done.returncode == 0, done.stderr
    return done.stdout


def own_address() -> str:
    """This computer's address on its network; connecting a datagram socket sends nothing."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.connect(("192.0.2.1", 9))
        address = probe.getsockname()[0]
    assert not address.startswith("127."), address
    return address


def run_folders() -> set[Path]:
    return set(Path("/var/tmp").glob("groundly-run-*"))


def under(pid: int) -> list[psutil.Process]:
    return psutil.Process(pid).children(recursive=True)


def alive(processes: list[psutil.Process]) -> list[psutil.Process]:
    """A zombie has exited; only its parent's wait is missing."""
    found = []
    for process in processes:
        try:
            if process.is_running() and process.status() != psutil.STATUS_ZOMBIE:
                found.append(process)
        except psutil.NoSuchProcess:
            pass
    return found


def nothing_left() -> None:
    """No process that this one started is still there."""
    _, left = psutil.wait_procs(under(os.getpid()), timeout=5)
    assert alive(left) == []


def temp_file(folder: str | Path, text: str = "secret") -> Path:
    handle, name = tempfile.mkstemp(prefix="groundly-test-", dir=folder)
    os.write(handle, text.encode())
    os.close(handle)
    return Path(name)
