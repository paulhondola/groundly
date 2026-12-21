"""The real `sandbox-exec` around real processes. pytest's folders lie in the closed temp
folders, so each test is built to fail when the rule it is named after is removed."""

import os
import socket
import sys
import tempfile
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import pytest
from groundly_contracts.sandbox import Launched, Output
from groundly_sandbox.app import create_app

pytestmark = [
    pytest.mark.slow,
    pytest.mark.skipif(sys.platform != "darwin", reason="Seatbelt is macOS only"),
]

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


async def launch(client, argv, **kwargs) -> Launched:
    body = {"argv": argv, "env": {}, "read": [], "write": [], "deny": []} | kwargs
    r = await client.post("/sandboxes", json=body)
    assert r.status_code == 201, r.text
    return Launched.model_validate_json(r.content)


async def finish(client, run: Launched) -> str:
    text, chunk = "", None
    while chunk is None or chunk.exit_code is None:
        r = await client.get(f"/sandboxes/{run.id}/stdout", params={"after": len(text)})
        chunk = Output.model_validate_json(r.content)
        text += chunk.data
    return text


async def sh(client, script: str, **kwargs) -> list[str]:
    return (await finish(client, await launch(client, ["/bin/sh", "-c", script], **kwargs))).split()


async def python(client, code: str, **kwargs) -> str:
    kwargs["read"] = [*PYTHON_READS, *kwargs.get("read", [])]
    return await finish(client, await launch(client, [sys.executable, "-c", code], **kwargs))


def status(command: str) -> str:
    """The command's exit status as `0` or `1`; a confined process's stderr is thrown away."""
    return f"if {command} >/dev/null; then echo 0; else echo 1; fi"


async def test_the_real_home_is_closed():
    probe = f'"$HOME/.groundly-sandbox-probe-{uuid.uuid4().hex}"'
    commands = ['ls "$HOME"', f"touch {probe}", f"rm -f {probe}"]
    script = "; ".join(map(status, commands))
    async with sandbox() as client:
        listed, touched, _ = await sh(client, script)
    assert (listed, touched) == ("1", "1")


async def test_a_denied_folder_inside_an_allowance_is_closed(tmp_path):
    course = tmp_path / "open" / "course"
    course.mkdir(parents=True)
    (tmp_path / "open" / "a.txt").write_text("A")
    (course / "b.txt").write_text("B")
    closed = status(f"cat '{course}/b.txt'")
    async with sandbox() as client:
        out = await sh(
            client,
            f"cat '{tmp_path}/open/a.txt'; echo; {closed}",
            read=[str(tmp_path / "open")],
            deny=[str(course)],
        )
    assert out == ["A", "1"]


async def test_another_runs_folder_is_closed():
    async with sandbox() as client:
        first = await launch(client, ["/bin/sh", "-c", "echo secret > mine; echo ok; sleep 30"])
        r = await client.get(f"/sandboxes/{first.id}/stdout")
        assert Output.model_validate_json(r.content).data == "ok\n"
        out = await sh(client, status(f"cat '{first.folder}/mine'"))
    assert out == ["1"]


async def test_writing_outside_the_run_folder_is_refused(tmp_path):
    commands = [f"touch '{tmp_path}/x'", "touch mine", "echo x > /dev/null"]
    async with sandbox() as client:
        out = await sh(client, "; ".join(map(status, commands)))
    assert out == ["1", "0", "0"]
    assert not (tmp_path / "x").exists()


async def test_a_folder_neither_closed_nor_allowed_is_not_writable():
    """`(deny file-write*)`: a user-writable place outside every closed folder."""
    places = [p for p in ("/opt/homebrew", "/usr/local", "/Applications") if os.access(p, os.W_OK)]
    if not places:
        pytest.skip("this Mac has no writable folder outside the closed ones")
    probe = Path(places[0]) / f".groundly-sandbox-probe-{uuid.uuid4().hex}"
    try:
        async with sandbox() as client:
            assert await sh(client, status(f"touch '{probe}'")) == ["1"]
        assert not probe.exists()
    finally:
        probe.unlink(missing_ok=True)


CONNECT = """
import socket
def tried(action):
    try:
        action()
        print(0)
    except OSError:
        print(1)
def connect(family, address):
    with socket.socket(family) as s:
        s.settimeout(5)
        s.connect(address)
"""


async def test_loopback_and_listening_are_refused():
    listeners = []
    try:
        for family, host in ((socket.AF_INET, "127.0.0.1"), (socket.AF_INET6, "::1")):
            listener = socket.socket(family)
            listener.bind((host, 0))
            listener.listen()
            listeners.append(listener)
        four, six = (s.getsockname()[1] for s in listeners)
        code = CONNECT + (
            f"tried(lambda: connect(socket.AF_INET, ('127.0.0.1', {four})))\n"
            f"tried(lambda: connect(socket.AF_INET6, ('::1', {six})))\n"
            "tried(lambda: socket.socket().bind(('127.0.0.1', 0)))\n"
            "tried(lambda: socket.socket().bind(('0.0.0.0', 0)))\n"
        )
        async with sandbox() as client:
            assert (await python(client, code)).split() == ["1", "1", "1", "1"]
    finally:
        for listener in listeners:
            listener.close()


async def test_only_its_own_socket_can_be_connected():
    with tempfile.TemporaryDirectory(prefix="groundly-test-") as other_folder:
        other = os.path.join(os.path.realpath(other_folder), "other.sock")
        code = CONNECT + (
            "input()\n"
            "tried(lambda: connect(socket.AF_UNIX, 'mcp.sock'))\n"
            f"tried(lambda: connect(socket.AF_UNIX, {other!r}))\n"
        )
        with socket.socket(socket.AF_UNIX) as mine, socket.socket(socket.AF_UNIX) as theirs:
            theirs.bind(other)
            theirs.listen()
            async with sandbox() as client:
                run = await launch(
                    client,
                    [sys.executable, "-c", code],
                    read=PYTHON_READS,
                    # Writable, so only the socket rule stands between the run and the socket.
                    write=[os.path.dirname(other)],
                )
                mine.bind(run.socket)
                mine.listen()
                r = await client.post(f"/sandboxes/{run.id}/stdin", json={"data": "go\n"})
                assert r.status_code == 204
                assert (await finish(client, run)).split() == ["0", "1"]


async def test_a_read_allowance_is_readable_and_not_writable(tmp_path):
    folder = tmp_path / "open"
    folder.mkdir()
    (folder / "a.txt").write_text("A")
    written = status(f"touch '{folder}/x'")
    async with sandbox() as client:
        out = await sh(
            client,
            f"cat '{folder}/a.txt'; echo; {written}",
            read=[str(folder)],
        )
    assert out == ["A", "1"]


async def test_a_linked_allowance_in_a_closed_folder_is_followed(tmp_path):
    """A config folder that is a link: both the link and its target lie in closed folders."""
    real = tmp_path / "real"
    real.mkdir()
    (real / "a.txt").write_text("A")
    (tmp_path / "closed").mkdir()
    link = tmp_path / "closed" / "config"
    link.symlink_to(real)
    written = status(f"touch '{link}/x'")
    async with sandbox() as client:
        out = await sh(client, f"cat '{link}/a.txt'; echo; {written}", write=[str(link)])
    assert out == ["A", "0"]


async def test_a_written_file_can_be_replaced_through_a_sibling(tmp_path):
    # Characters that are special in a regular expression and in a profile string.
    state = tmp_path / 'state (1) "a".json'
    state.write_text("old")
    other = status(f"touch '{tmp_path}/other'")
    async with sandbox() as client:
        out = await sh(
            client,
            f"echo new > '{state}.tmp' && mv '{state}.tmp' '{state}'; cat '{state}'; echo; {other}",
            write=[str(state)],
        )
    assert out == ["new", "1"]
