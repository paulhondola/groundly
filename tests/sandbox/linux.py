"""The real bubblewrap around real processes, and the same probes run without it. Nothing here
is a test."""

import asyncio
import os
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

import psutil
from groundly_contracts.sandbox import Launched

from tests.sandbox.service import finish, output, python_launch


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
