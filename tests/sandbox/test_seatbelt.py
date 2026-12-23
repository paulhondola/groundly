"""The real `sandbox-exec` around real processes. pytest's folders lie in the closed temp
folders, so each test is built to fail when the rule it is named after is removed."""

import asyncio
import os
import socket
import subprocess
import sys
import tempfile
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import psutil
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


def own_address() -> str | None:
    """This computer's address on its network. Connecting a UDP socket sends nothing."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("192.0.2.1", 9))
        except OSError:
            return None
        return s.getsockname()[0]


async def test_this_computers_own_address_is_refused_in_both_spellings():
    if (address := own_address()) is None:
        pytest.skip("no network address")
    with socket.socket() as listener:
        listener.bind((address, 0))
        listener.listen()
        port = listener.getsockname()[1]
        code = CONNECT + (
            f"tried(lambda: connect(socket.AF_INET, ({address!r}, {port})))\n"
            f"tried(lambda: connect(socket.AF_INET6, ('::ffff:{address}', {port})))\n"
        )
        async with sandbox() as client:
            assert (await python(client, code)).split() == ["1", "1"]


# What a student types in a terminal is read from its device, whoever opens it.
@pytest.mark.parametrize("flags", ["os.O_RDONLY", "os.O_WRONLY"], ids=["read", "write"])
async def test_another_terminal_is_closed(flags):
    controller, terminal = os.openpty()
    try:
        code = CONNECT + (
            f"import os\ntried(lambda: os.open({os.ttyname(terminal)!r}, {flags} | os.O_NOCTTY))\n"
        )
        async with sandbox() as client:
            assert (await python(client, code)).split() == ["1"]
    finally:
        os.close(controller)
        os.close(terminal)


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
    (real / "state").mkdir()
    written = status(f"touch '{link}/state/x'")
    async with sandbox() as client:
        out = await sh(
            client,
            f"cat '{link}/a.txt'; echo; {written}",
            read=[str(link)],
            write=[str(link / "state")],
        )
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


def outside(*command: str) -> subprocess.CompletedProcess[str]:
    """Run a command that no sandbox holds."""
    return subprocess.run(command, check=False, capture_output=True, text=True)


@pytest.fixture
def domain():
    """A preference domain of this test's own, gone afterwards."""
    name = f"com.groundly.sandbox-test.{uuid.uuid4().hex}"
    try:
        yield name
    finally:
        outside("defaults", "delete", name)
        (Path.home() / "Library" / "Preferences" / f"{name}.plist").unlink(missing_ok=True)


@pytest.fixture
def library() -> list[str]:
    """An allowance under ~/Library, as Claude's Keychain folder is: it lets the preference
    client look its way there. The folder is never made."""
    return [str(Path.home() / "Library" / f"groundly-sandbox-test-{uuid.uuid4().hex}")]


# The preferences daemon reads and writes the home on a caller's behalf, past the file rules.
async def test_a_preference_cannot_be_written(domain, library):
    async with sandbox() as client:
        out = await sh(client, status(f"defaults write {domain} k inside"), read=library)
    assert out == ["1"]
    assert outside("defaults", "read", domain, "k").returncode != 0


async def test_a_preference_set_outside_cannot_be_read(domain, library):
    assert outside("defaults", "write", domain, "k", "outside").returncode == 0
    async with sandbox() as client:
        out = await sh(client, status(f"defaults read {domain} k"), read=library)
    assert out == ["1"]


@pytest.fixture
def outsider():
    """A process of this user that no sandbox holds."""
    # Not a system binary: the kernel shows nobody the environment of those.
    process = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)"],
        env={"GROUNDLY_SANDBOX_TEST": "outsider-secret"},
    )
    try:
        yield process
    finally:
        process.kill()
        process.wait()


async def test_a_process_outside_cannot_be_signalled(outsider):
    async with sandbox() as client:
        assert await sh(client, status(f"kill {outsider.pid}")) == ["1"]
    assert outsider.poll() is None


async def test_another_runs_process_cannot_be_signalled():
    async with sandbox() as client:
        first = await launch(client, ["/bin/sh", "-c", "echo $$; exec sleep 30"])
        r = await client.get(f"/sandboxes/{first.id}/stdout")
        pid = int(Output.model_validate_json(r.content).data)
        assert await sh(client, status(f"kill {pid}")) == ["1"]


async def test_a_run_signals_its_own_children():
    # A child, and a grandchild whose parent has gone.
    script = (
        "sleep 30 & kill $!; echo $?; "
        'orphan=$(sh -c "sleep 30 >/dev/null & echo \\$!"); kill $orphan; echo $?'
    )
    async with sandbox() as client:
        assert await sh(client, script) == ["0", "0"]


# KERN_PROCARGS2 answers with a process's arguments and the environment it started with.
PROCARGS = """
import ctypes
libc = ctypes.CDLL(None)
mib = (ctypes.c_int * 3)(1, 49, {pid})
size = ctypes.c_size_t(1 << 18)
found = ctypes.create_string_buffer(size.value)
libc.sysctl(mib, 3, found, ctypes.byref(size), None, 0)
print(int(b"outsider-secret" in found.raw))
"""


async def test_the_environment_of_a_process_outside_cannot_be_read(outsider):
    code = PROCARGS.format(pid=outsider.pid)
    # The same question finds it from outside, so the refusal inside means something.
    seen = outside(sys.executable, "-c", code)
    assert seen.stdout.split() == ["1"]
    async with sandbox() as client:
        assert (await python(client, code)).split() == ["0"]


# Asks the kernel and the bootstrap server what this process may do; nothing is opened or sent.
SERVICES = """
import ctypes, os
libc = ctypes.CDLL(None)
for operation in (b"lsopen", b"appleevent-send", b"job-creation"):
    print(int(libc.sandbox_check(os.getpid(), operation, 0) != 0))
bootstrap = ctypes.c_uint.in_dll(libc, "bootstrap_port")
for name in (
    b"com.apple.coreservices.launchservicesd",
    b"com.apple.pasteboard.1",
    b"com.apple.system.opendirectoryd.libinfo",
    b"com.apple.TrustEvaluationAgent",
):
    port = ctypes.c_uint()
    print(int(libc.bootstrap_look_up(bootstrap, name, ctypes.byref(port)) != 0))
"""


async def test_no_other_program_or_service_can_be_asked_to_act():
    async with sandbox() as client:
        out = (await python(client, SERVICES)).split()
    assert out == ["1", "1", "1", "1", "1", "0", "0"]


# A child that leaves the run's process group and then waits, as a detached one would.
DETACHED = """
import subprocess, sys, time
child = subprocess.Popen(
    [sys.executable, "-c", "import time; time.sleep(60)"], start_new_session=True
)
print(child.pid, flush=True)
time.sleep(60)
"""


async def test_stopping_a_run_ends_a_detached_child():
    # The service signals from outside, which the run's own signal rule does not bind.
    async with sandbox() as client:
        run = await launch(client, [sys.executable, "-c", DETACHED], read=PYTHON_READS)
        r = await client.get(f"/sandboxes/{run.id}/stdout")
        child = psutil.Process(int(Output.model_validate_json(r.content).data))
        assert (await client.delete(f"/sandboxes/{run.id}")).status_code == 204
    _, alive = psutil.wait_procs([child], timeout=5)
    assert not alive


# The same child, with its own stdio and a leader that leaves it behind.
ORPHANED = """
import subprocess, sys
child = subprocess.Popen(
    [sys.executable, "-c", "import time; time.sleep(60)"],
    start_new_session=True,
    stdin=subprocess.DEVNULL,
    stdout=subprocess.DEVNULL,
)
print(child.pid)
"""


async def test_stopping_a_run_ends_a_child_left_behind():
    # Only the run's folder still ties the child to the run, and the service reads that
    # from outside.
    async with sandbox() as client:
        run = await launch(client, [sys.executable, "-c", ORPHANED], read=PYTHON_READS)
        child = psutil.Process(int(await finish(client, run)))
        assert child.is_running()
        assert (await client.delete(f"/sandboxes/{run.id}")).status_code == 204
    _, alive = psutil.wait_procs([child], timeout=5)
    assert not alive


async def test_mounting_in_the_run_folder_is_refused():
    """A mount would outlive the run, and removing the folder would walk into it."""
    mount = status("/sbin/mount -t devfs devfs m")
    async with sandbox() as client:
        run = await launch(client, ["/bin/sh", "-c", f"/bin/mkdir m && {{ {mount}; }}"])
        target = Path(run.folder) / "m"
        try:
            out = await finish(client, run)
            assert not os.path.ismount(target)
            assert out.split() == ["1"]
        finally:
            # Before the sandbox ends: its removal of a mounted folder may never return.
            if os.path.ismount(target):
                umount = ["/sbin/umount", str(target)]
                await asyncio.to_thread(subprocess.run, umount, check=True, timeout=10)
