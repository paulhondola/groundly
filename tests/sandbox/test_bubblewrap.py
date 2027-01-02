"""The real `bwrap` around real processes. Each test is built to fail when the rule it is named
after is removed: its control is the same probe without the confinement, or without that rule."""

import asyncio
import ctypes
import json
import logging
import os
import platform
import shutil
import signal
import socket
import struct
import subprocess
import sys
import threading
import time
import uuid
import warnings
from functools import partial
from pathlib import Path

import httpx
import psutil
import pytest

from tests.sandbox.linux import (
    alive,
    nothing_left,
    own_address,
    python,
    run_folders,
    send,
    temp_file,
    unconfined,
    under,
    until,
)
from tests.sandbox.service import (
    PYTHON_READS,
    SUPPORTED,
    body,
    finish,
    launch,
    python_launch,
    sandbox,
)

pytestmark = [
    pytest.mark.slow,
    pytest.mark.skipif(sys.platform != "linux", reason="bubblewrap is Linux only"),
]

if sys.platform == "linux":
    from groundly_sandbox import bubblewrap, policy, seccomp

LIBC = "import ctypes, os\nlibc = ctypes.CDLL(None, use_errno=True)\n"

STATS = """
import os
for path in {paths!r}:
    try:
        os.stat(path)
        print('found', path)
    except FileNotFoundError:
        print('missing', path)
"""


async def test_nothing_of_the_students_exists_inside(tmp_path):
    closed, linked = tmp_path / "groundly", tmp_path / "course"
    closed.mkdir()
    linked.mkdir()
    at_home, in_tmp = temp_file(Path.home()), temp_file("/tmp")
    try:
        async with sandbox(closed=[closed]) as client:
            other = await python_launch(client, "import time; time.sleep(60)")
            with socket.socket(socket.AF_UNIX) as server:
                server.bind(other.socket)
                paths = [
                    str(temp_file(closed)),
                    str(temp_file(linked)),
                    str(at_home),
                    str(in_tmp),
                    other.socket,
                    other.folder,
                    "/run",
                ]
                probe = STATS.format(paths=paths)
                inside = await python(client, probe, deny=[str(linked)])
                assert inside.splitlines() == [f"missing {path}" for path in paths]
                assert unconfined(probe).splitlines() == [f"found {path}" for path in paths]
    finally:
        at_home.unlink()
        in_tmp.unlink()


WRITES = """
import os
def refused(what, act):
    try:
        act()
        print('wrote', what)
    except OSError:
        print('refused', what)
for folder in ('/', '/dev', '/etc', '/usr', {opened!r}, os.path.dirname(os.getcwd())):
    refused(folder, lambda: open(os.path.join(folder, {marker!r}), 'w'))
open('new', 'w').write('theirs')
refused('append', lambda: open({signin!r}, 'a').write('x'))
refused('rename', lambda: os.rename('new', {signin!r}))
refused('unlink', lambda: os.unlink({signin!r}))
for folder, size in (('.', 256), ('/tmp', 64), ('/dev/shm', 64)):
    block, written = bytes(1 << 20), 0
    try:
        with open(os.path.join(folder, {marker!r}), 'wb', buffering=0) as file:
            while written <= size + 1:
                file.write(block)
                written += 1
    except OSError as exc:
        print('full', folder, written, exc.errno)
    os.unlink(os.path.join(folder, {marker!r}))
    open(os.path.join(folder, {marker!r}), 'w').write('left')
"""


async def test_writes_go_only_to_memory_and_stop_at_their_size(tmp_path):
    opened = tmp_path / "opened"
    opened.mkdir()
    signin = temp_file(tmp_path, "mine")
    marker = f"groundly-marker-{uuid.uuid4().hex}"
    before = run_folders()
    async with sandbox() as client:
        code = WRITES.format(opened=str(opened), signin=str(signin), marker=marker)
        lines = (await python(client, code, read=[str(opened), str(signin)])).splitlines()
    assert [line.split()[0] for line in lines[:9]] == ["refused"] * 9
    for line, (folder, size) in zip(
        lines[9:], ((".", 256), ("/tmp", 64), ("/dev/shm", 64)), strict=True
    ):
        _, name, written, errno = line.split()
        assert name == folder and int(errno) == 28 and size - 1 <= int(written) <= size
    assert signin.read_text() == "mine"
    assert run_folders() == before
    for folder in ("/", "/dev", "/dev/shm", "/etc", "/usr", "/tmp", opened, "/var/tmp"):
        assert not (Path(folder) / marker).exists()


REACH = """
import socket
for family, address in {targets!r}:
    try:
        with socket.socket(family) as s:
            s.settimeout(2)
            s.connect(address if family == socket.AF_UNIX else tuple(address))
            print('reached')
    except OSError as exc:
        print(type(exc).__name__)
"""


def accepted(server: socket.socket) -> int:
    server.settimeout(0.2)
    count = 0
    while True:
        try:
            server.accept()[0].close()
        except TimeoutError:
            return count
        count += 1


async def test_no_listener_of_this_computer_is_reached():
    own = own_address()
    name = f"\0groundly-{uuid.uuid4().hex}"
    servers = []
    for family, address in (
        (socket.AF_INET, ("127.0.0.1", 0)),
        (socket.AF_INET6, ("::1", 0)),
        (socket.AF_INET, (own, 0)),
        (socket.AF_UNIX, name),
    ):
        server = socket.socket(family)
        server.bind(address)
        server.listen(16)
        servers.append(server)
    try:
        v4, v6, there = (server.getsockname()[1] for server in servers[:3])
        targets = [
            (int(socket.AF_INET), ["127.0.0.1", v4]),
            (int(socket.AF_INET), ["0.0.0.0", v4]),
            (int(socket.AF_INET6), ["::ffff:127.0.0.1", v4]),
            (int(socket.AF_INET6), ["::1", v6]),
            (int(socket.AF_INET), [own, there]),
            (int(socket.AF_INET6), [f"::ffff:{own}", there]),
            (int(socket.AF_UNIX), name),
        ]
        probe = REACH.format(targets=targets)
        async with sandbox() as client:
            inside = (await python(client, probe)).split()
        assert len(inside) == len(targets) and "reached" not in inside
        assert [accepted(server) for server in servers] == [0, 0, 0, 0]
        assert unconfined(probe).split() == ["reached"] * len(targets)
        assert [accepted(server) for server in servers] == [3, 1, 2, 1]
    finally:
        for server in servers:
            server.close()


LISTEN = """
import socket, time
s = socket.create_server(('0.0.0.0', 0))
print(s.getsockname()[1], flush=True)
time.sleep(60)
"""


async def test_nothing_outside_connects_to_a_port_inside():
    addresses = ("127.0.0.1", own_address())
    async with sandbox() as client:
        run = await python_launch(client, LISTEN)
        port = int((await until(client, run, "\n")).split()[0])
        for address in addresses:
            with pytest.raises(ConnectionRefusedError):
                socket.create_connection((address, port), timeout=2)
    command = [sys.executable, "-c", LISTEN]
    with subprocess.Popen(command, stdout=subprocess.PIPE) as control:  # noqa: ASYNC220
        try:
            assert control.stdout
            port = int(control.stdout.readline())
            for address in addresses:
                socket.create_connection((address, port), timeout=2).close()
        finally:
            control.kill()


REPLACE = """
import os, socket, sys
path = sys.stdin.readline().strip()
def ask():
    with socket.socket(socket.AF_UNIX) as s:
        s.connect(path)
        s.sendall(b'hello')
        print(s.recv(16).decode())
def rebind():
    socket.socket(socket.AF_UNIX).bind(path)
ask()
for act in (lambda: os.unlink(path), lambda: os.rename(path, path + '.away'), rebind):
    try:
        act()
        print('replaced')
    except OSError:
        print('refused')
ask()
"""


async def test_the_runs_socket_is_reached_and_cannot_be_replaced():
    heard = []

    def answer(server):
        for _ in range(2):
            with server.accept()[0] as peer:
                heard.append(peer.recv(16))
                peer.sendall(b"here")

    async with sandbox() as client:
        run = await python_launch(client, REPLACE)
        with socket.socket(socket.AF_UNIX) as server:
            server.bind(run.socket)
            server.listen()
            server.settimeout(10)
            thread = threading.Thread(target=answer, args=(server,), daemon=True)
            thread.start()
            await send(client, run, run.socket)
            text, exit_code = await finish(client, run)
            thread.join(10)
    assert exit_code == 0
    assert text.split() == ["here", "refused", "refused", "refused", "here"]
    assert heard == [b"hello", b"hello"]


ENOSYS, EAFNOSUPPORT = 38, 97
NUMBERS = {  # x86-64, arm64
    "add_key": (248, 217),
    "request_key": (249, 218),
    "keyctl": (250, 219),
    "ptrace": (101, 117),
    "process_vm_readv": (310, 270),
    "process_vm_writev": (311, 271),
    "kcmp": (312, 272),
    "pidfd_getfd": (438, 438),
    "bpf": (321, 280),
    "perf_event_open": (298, 241),
    "userfaultfd": (323, 282),
    "io_uring_setup": (425, 425),
    "io_uring_enter": (426, 426),
    "io_uring_register": (427, 427),
    "mount": (165, 40),
    "umount2": (166, 39),
    "pivot_root": (155, 41),
    "open_tree": (428, 428),
    "move_mount": (429, 429),
    "fsopen": (430, 430),
    "fsconfig": (431, 431),
    "fsmount": (432, 432),
    "fspick": (433, 433),
    "mount_setattr": (442, 442),
    "open_tree_attr": (467, 467),
}
ALLOW_ALL = struct.pack("<HBBI", 0x06, 0, 0, 0x7FFF0000)


def without_filter(monkeypatch):
    monkeypatch.setattr(seccomp, "program", lambda machine: ALLOW_ALL)


@pytest.mark.parametrize("call", NUMBERS)
async def test_each_refused_call_answers_not_implemented(call, monkeypatch):
    number = NUMBERS[call][platform.machine() == "aarch64"]
    # Every argument is -1, so that an unfiltered call changes nothing.
    probe = LIBC + (
        f"ctypes.set_errno(0)\n"
        f"result = libc.syscall({number}, *[ctypes.c_long(-1)] * 6)\n"
        f"print(result, ctypes.get_errno())\n"
    )
    async with sandbox() as client:
        assert (await python(client, probe)).split() == ["-1", str(ENOSYS)]
        without_filter(monkeypatch)
        control = (await python(client, probe)).split()
    if call in ("mount", "ptrace"):  # every kernel has them
        assert control != ["-1", str(ENOSYS)], "the control ran under the filter"
    if control == ["-1", str(ENOSYS)]:
        warnings.warn(f"NOT PROVEN: {call} does not exist in this kernel", stacklevel=1)


# family and type, chosen so that the kernel without the filter answers otherwise
REFUSED = {38: 5, 40: 1, 17: 3, 31: 5}
FAMILIES = (
    LIBC
    + """
def answer(result):
    return 0 if result >= 0 else ctypes.get_errno()
for family, kind in {pairs!r}:
    pair = (ctypes.c_int * 2)()
    one = answer(libc.socket(family, kind, 0))
    two = answer(libc.socketpair(family, kind, 0, pair))
    print(family, one, two)
"""
)


async def test_each_refused_family_fails(monkeypatch):
    opened = [(1, 1), (2, 1), (10, 1), (16, 3)]
    probe = FAMILIES.format(pairs=[*REFUSED.items(), *opened])

    def answers(text):
        return {int(f): (int(one), int(two)) for f, one, two in map(str.split, text.splitlines())}

    async with sandbox() as client:
        inside = answers(await python(client, probe))
        without_filter(monkeypatch)
        control = answers(await python(client, probe))
    assert control[17][0] != EAFNOSUPPORT, "the control ran under the filter"  # AF_PACKET
    for family in REFUSED:
        assert inside[family] == (EAFNOSUPPORT, EAFNOSUPPORT), family
        for call, without in zip(("socket", "socketpair"), control[family], strict=True):
            if without == EAFNOSUPPORT:
                warnings.warn(
                    f"NOT PROVEN: this kernel has no family {family} for {call}", stacklevel=1
                )
    for family, _ in opened:
        assert inside[family][0] == 0 and inside[family] == control[family], family
    assert inside[1][1] == 0


# push rbx; mov eax, 20 (i386 getpid); int 0x80; pop rbx; ret
I386 = bytes.fromhex("53b814000000cd805bc3")
OTHER_X86 = (
    LIBC
    + f"""
import mmap
page = mmap.mmap(-1, 4096, prot=mmap.PROT_READ | mmap.PROT_WRITE | mmap.PROT_EXEC)
page.write({I386!r})
address = ctypes.addressof(ctypes.c_char.from_buffer(page))
print(ctypes.CFUNCTYPE(ctypes.c_int)(address)())
ctypes.set_errno(0)
result = libc.syscall(0x40000000 + 39)
print(result, ctypes.get_errno())
"""
)


def arm32_program() -> bytes:
    """A 32-bit ARM ELF: getpid, then exit with its result. It traps as illegal when the call
    was answered -EPERM, which is also what its exit would be answered with."""
    code = struct.pack(
        "<7I",
        0xE3A07014,  # mov r7, #20 (getpid)
        0xEF000000,  # svc 0
        0xE3700001,  # cmn r0, #1 (is r0 -EPERM?)
        0x0A000001,  # beq the last line
        0xE3A07001,  # mov r7, #1 (exit)
        0xEF000000,  # svc 0
        0xE7F000F0,  # udf
    )
    base, start = 0x10000, 52 + 32
    header = b"\x7fELF" + bytes([1, 1, 1]) + bytes(9)
    header += struct.pack("<HHIIIIIHHHHHH", 2, 40, 1, base + start, 52, 0, 0x05000200, 52, 32, 1,
                          40, 0, 0)  # fmt: skip
    size = start + len(code)
    segment = struct.pack("<8I", 1, 0, base, base, size, size, 5, 0x1000)
    return header + segment + code


@pytest.mark.skipif(platform.machine() != "x86_64", reason="i386 and x32 are x86-64 calls")
async def test_other_calling_conventions_are_refused_on_x86_64(monkeypatch):
    async with sandbox() as client:
        assert (await python(client, OTHER_X86)).split() == ["-1", "-1", "1"]
        without_filter(monkeypatch)
        control = (await python(client, OTHER_X86)).split()
    assert int(control[0]) > 0 and control[1:] == ["-1", str(ENOSYS)]


@pytest.mark.skipif(platform.machine() != "aarch64", reason="32-bit ARM is an arm64 call")
async def test_other_calling_conventions_are_refused_on_arm64(tmp_path, monkeypatch):
    program = tmp_path / "arm32"
    program.write_bytes(arm32_program())
    program.chmod(0o755)
    try:
        done = subprocess.run([program], timeout=10, check=False)  # noqa: ASYNC221
    except OSError as exc:
        warnings.warn(
            f"NOT RUN: this machine can't run a 32-bit ARM program (getpid): {exc.strerror}",
            stacklevel=1,
        )
        return
    assert done.returncode >= 0
    async with sandbox() as client:
        run = await launch(client, [str(program)], read=[str(program)])
        assert (await finish(client, run))[1] == 128 + signal.SIGILL
        without_filter(monkeypatch)
        run = await launch(client, [str(program)], read=[str(program)])
        assert (await finish(client, run))[1] < 128 + signal.SIGILL


DUMPS = Path("/var/lib/systemd/coredump")
CRASH = """
import ctypes, os
ctypes.CDLL(None).prctl(15, {name!r}, 0, 0, 0)
os.abort()
"""


def core_pattern() -> str:
    try:
        return Path("/proc/sys/kernel/core_pattern").read_text()
    except OSError:
        return ""


@pytest.mark.skipif(
    "systemd-coredump" not in core_pattern(), reason="crashes here reach no crash store"
)
async def test_a_crash_leaves_no_dump():
    def dumps(name):
        return list(DUMPS.glob(f"core.{name}.*"))

    open_name, closed_name = f"o{uuid.uuid4().hex[:10]}", f"c{uuid.uuid4().hex[:10]}"
    crash = [sys.executable, "-c", CRASH.format(name=open_name.encode())]
    subprocess.run(crash, check=False)  # noqa: ASYNC221
    async with sandbox() as client:
        run = await python_launch(client, CRASH.format(name=closed_name.encode()))
        assert (await finish(client, run))[1] == 128 + signal.SIGABRT
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        await asyncio.sleep(0.5)
    assert dumps(open_name) and not dumps(closed_name)


NO_CORE = """
import asyncio, json, resource, sys
resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
from tests.sandbox.linux import nothing_left, run_folders
from tests.sandbox.service import SUPPORTED, body, sandbox

async def main():
    before = run_folders()
    async with sandbox(supported=SUPPORTED) as client:
        r = await client.post('/sandboxes', json=body(['/usr/bin/true']))
    nothing_left()
    print(json.dumps([r.status_code, r.json()['detail'], run_folders() == before]))

asyncio.run(main())
"""


async def test_a_core_limit_of_zero_starts_nothing():
    async with sandbox() as client:
        probe = "import resource; print(*resource.getrlimit(resource.RLIMIT_CORE))"
        assert (await python(client, probe)).split() == ["1", "1"]
    status, detail, clean = json.loads(unconfined(NO_CORE))
    assert status == 503 and clean
    assert detail == (
        "the sandbox could not start: core dumps are limited to 0 here, "
        "and a run needs a limit of 1"
    )


NAMESPACES = (
    LIBC
    + """
for kind in ('user', 'pid', 'net', 'ipc', 'uts'):
    print(os.readlink(f'/proc/self/ns/{{kind}}'))
print('found' if libc.shmget({key}, 0, 0) >= 0 else ctypes.get_errno())
"""
)


async def test_a_run_has_namespaces_of_its_own():
    libc_key = 0x6700_0000 | os.getpid() & 0xFFFFFF
    libc = ctypes.CDLL(None, use_errno=True)
    segment = libc.shmget(libc_key, 4096, 0o600 | 0o1000 | 0o2000)  # IPC_CREAT | IPC_EXCL
    assert segment >= 0, ctypes.get_errno()
    try:
        probe = NAMESPACES.format(key=libc_key)
        async with sandbox() as client:
            inside = (await python(client, probe)).split()
        control = unconfined(probe).split()
        assert control[:5] == [os.readlink(f"/proc/self/ns/{k}") for k in
                               ("user", "pid", "net", "ipc", "uts")]  # fmt: skip
        assert all(a != b for a, b in zip(inside[:5], control[:5], strict=True))
        assert inside[5] == "2" and control[5] == "found"
    finally:
        libc.shmctl(segment, 0, None)  # IPC_RMID


# The descriptors are counted first: importing ctypes opens one on a system libffi.
RIGHTS = (
    """
import os
descriptors = []
for fd in range(1024):
    try:
        os.fstat(fd)
        descriptors.append(fd)
    except OSError:
        pass
"""
    + LIBC
    + """
import json
status = dict(line.split(':', 1) for line in open('/proc/self/status'))
processes = [int(n) for n in os.listdir('/proc') if n.isdigit()]
names = sorted(os.environ)
for path in (os.environ['TMPDIR'] + '/a', os.environ['OUT']):
    open(path, 'w').write('x')
result = libc.unshare(0x10000000)
print(json.dumps({
    'caps': [status[n].strip() for n in ('CapEff', 'CapPrm', 'CapBnd')],
    'descriptors': descriptors,
    'others': sorted(set(processes) - {1, os.getpid()}),
    'names': names,
    'paths': [os.environ['TMPDIR'], os.environ['OUT'], os.getcwd()],
    'unshared': result == 0,
}))
"""
)


async def test_a_command_holds_no_rights_and_no_descriptors(monkeypatch):
    for name in ("GROUNDLY_SANDBOX_TOKEN", "GROUNDLY_HOME", "SECRET_CANARY"):
        monkeypatch.setenv(name, "canary")
    async with sandbox() as client:
        run = await python_launch(client, RIGHTS, env={"OUT": "{folder}/x"})
        inside = json.loads((await finish(client, run))[0])
        monkeypatch.setattr(
            bubblewrap,
            "OPTIONS",
            tuple(o for o in bubblewrap.OPTIONS if o != "--disable-userns"),
        )
        control = json.loads(await python(client, RIGHTS, env={"OUT": "{folder}/x"}))
    assert [int(cap, 16) for cap in inside["caps"]] == [0, 0, 0]
    assert inside["unshared"] is False and control["unshared"] is True
    assert inside["descriptors"] == [0, 1, 2]
    assert inside["others"] == []
    allowed = {*policy.BASE_ENV} & {*os.environ}
    allowed |= {"OUT", "TMPDIR", "HTTPS_PROXY", "PWD", "LC_CTYPE"}
    assert {"OUT", "TMPDIR", "HTTPS_PROXY"} <= {*inside["names"]} <= allowed
    assert inside["paths"] == [run.folder, f"{run.folder}/x", run.folder]


@pytest.mark.parametrize(
    "case",
    [
        "a write",
        "inside a closed folder",
        "around a closed folder",
        "a closed system folder",
        "a closed Python install",
        "a closed folder of runs",
    ],
)
async def test_a_launch_that_opens_too_much_is_refused(tmp_path, case):
    closed = tmp_path / "home" / "groundly"
    (closed / "inner").mkdir(parents=True)
    inner, around = str(closed / "inner"), str(tmp_path / "home")
    python_home = os.path.realpath(sys.base_prefix)
    stays = f"{closed} must stay closed to a run, but the run would open"
    fields, sentence = {
        "a write": (
            {"write": [str(tmp_path)]},
            f"{tmp_path}: a run on Linux may write to no path of this computer",
        ),
        "inside a closed folder": ({"read": [inner]}, f"{stays} {inner}"),
        "around a closed folder": ({"read": [around]}, f"{stays} {around}"),
        # What the service opens by itself, with nothing asked for.
        "a closed system folder": (
            {"deny": ["/usr/share"]},
            "/usr/share must stay closed to a run, but the run would open /usr",
        ),
        "a closed Python install": (
            {"deny": [sys.base_prefix]},
            f"{sys.base_prefix} must stay closed to a run, but the run would open {python_home}",
        ),
        # Its name is random, so only the start of the sentence is known.
        "a closed folder of runs": (
            {"deny": ["/var/tmp"]},
            "/var/tmp must stay closed to a run, but the run would open /var/tmp/groundly-run-",
        ),
    }[case]
    before = run_folders()
    async with sandbox(closed=[closed]) as client:
        r = await client.post("/sandboxes", json=body(["/usr/bin/true"], **fields))
        assert r.status_code == 422, r.text
        detail = r.json()["detail"]
        if case == "a closed folder of runs":
            detail = detail[: len(sentence)]
        assert detail == sentence
        nothing_left()
    assert run_folders() == before


HIDE = """
import subprocess, sys
subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'], start_new_session=True,
    cwd='/', stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
print('ready', flush=True)
"""


async def test_stop_ends_a_hidden_process():
    before = run_folders()
    async with sandbox() as client:
        run = await python_launch(client, HIDE + "import time; time.sleep(60)")
        await until(client, run, "ready")
        processes = under(os.getpid())
        assert len(processes) >= 3  # bwrap, its init, the command, the hidden child
        assert (await client.delete(f"/sandboxes/{run.id}")).status_code == 204
        assert alive(processes) == []
        assert run_folders() == before


async def test_an_exit_ends_what_it_left_behind():
    before = run_folders()
    async with sandbox() as client:
        run = await python_launch(client, HIDE + "sys.stdin.readline()")
        await until(client, run, "ready")
        processes = under(os.getpid())
        assert len(processes) >= 3
        await send(client, run)
        assert (await finish(client, run))[1] == 0
        assert alive(processes) == []
        assert run_folders() == before
        await send(client, run, "late")  # not an error: its stdout already says it has gone


async def test_a_killed_service_leaves_no_process(tmp_path):
    env = os.environ | {"GROUNDLY_SANDBOX_TOKEN": "t", "GROUNDLY_HOME": str(tmp_path / "home")}
    code = HIDE + "import time; time.sleep(60)"
    with subprocess.Popen(  # noqa: ASYNC220
        [sys.executable, "-m", "groundly_sandbox"],
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    ) as service:
        folder = None
        try:
            assert service.stdout
            url = f"http://127.0.0.1:{int(service.stdout.readline())}"
            headers = {"Authorization": "Bearer t"}
            async with httpx.AsyncClient(base_url=url, headers=headers, trust_env=False) as client:
                run = await launch(client, [sys.executable, "-c", code], read=PYTHON_READS)
                folder = Path(run.folder).parent
                await until(client, run, "ready")
            processes = under(service.pid)
            assert len(processes) >= 3
            service.kill()
            service.wait()
            psutil.wait_procs(processes, timeout=5)
            assert alive(processes) == []
        finally:
            service.kill()
            if folder:
                # The folder of a killed service stays; this test must not leave it.
                shutil.rmtree(folder, ignore_errors=True)


def script(tmp_path: Path, text: str) -> str:
    path = tmp_path / "bwrap"
    path.write_text(f"#!/bin/sh\n{text}\n")
    path.chmod(0o755)
    return str(path)


@pytest.mark.parametrize(
    "text, limit, line",
    [
        ("echo 'bwrap: boom' >&2; echo second >&2; exit 1", None, "boom"),
        ("exit 1", None, "it ended without a message"),
        ("sleep 60", 0.5, "it did not start within 0.5 seconds"),
        ("echo 'bwrap: stuck' >&2; sleep 60", 0.5, "stuck"),
    ],
)
async def test_a_bubblewrap_that_fails_gives_its_first_line(
    tmp_path, monkeypatch, text, limit, line
):
    monkeypatch.setattr(bubblewrap, "BWRAP", script(tmp_path, text))
    if limit:
        monkeypatch.setattr(bubblewrap, "start", partial(bubblewrap.start, limit=limit))
    before = run_folders()
    async with sandbox(supported=SUPPORTED) as client:
        r = await client.post("/sandboxes", json=body(["/usr/bin/true"]))
        assert r.status_code == 503, r.text
        assert r.json() == {"detail": f"the sandbox could not start: {line}"}
        nothing_left()
    assert run_folders() == before


@pytest.mark.parametrize("path", ["/var/tmp", "/var"])
async def test_a_launch_may_not_open_where_the_runs_folders_are(path):
    before = run_folders()
    async with sandbox() as client:
        r = await client.post("/sandboxes", json=body(["/usr/bin/true"], read=[path]))
        assert r.status_code == 422, r.text
        assert r.json() == {"detail": f"{path}: a run may not open the folders of other runs"}
        nothing_left()
    assert run_folders() == before


async def test_a_mount_that_fails_gives_bubblewraps_own_line(monkeypatch):
    """bubblewrap names its first process before it builds the sandbox, so a failure there can
    leave that process gone before it is looked at. Repeated, because that is a race."""
    real = bubblewrap.mounts
    monkeypatch.setattr(
        bubblewrap,
        "mounts",
        lambda *args, **kwargs: [*real(*args, **kwargs), "--ro-bind", "/no/such/path", "/x"],
    )
    before = run_folders()
    async with sandbox(supported=SUPPORTED) as client:
        for _ in range(20):
            r = await client.post("/sandboxes", json=body(["/usr/bin/true"]))
            assert r.status_code == 503, r.text
            assert "/no/such/path" in r.json()["detail"]
            nothing_left()
    assert run_folders() == before


async def test_a_cancelled_launch_leaves_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(bubblewrap, "BWRAP", script(tmp_path, "sleep 60"))
    before = run_folders()
    async with sandbox(supported=SUPPORTED) as client:
        request = asyncio.create_task(client.post("/sandboxes", json=body(["/usr/bin/true"])))
        async with asyncio.timeout(5):
            while len(under(os.getpid())) < 2:  # the script and its sleep
                await asyncio.sleep(0.01)
        request.cancel()
        with pytest.raises(asyncio.CancelledError):
            await request
        nothing_left()
        assert run_folders() == before


async def test_error_output_goes_nowhere(caplog, capfd):
    code = (
        "import sys\n"
        "sys.stderr.write('AGENT' + 'CANARY' + 'x' * (1 << 20))\n"
        "sys.stderr.flush()\n"
        "print('done')\n"
    )
    caplog.set_level(logging.DEBUG)
    async with sandbox() as client:
        assert await python(client, code) == "done\n"
    out = capfd.readouterr()
    assert "AGENTCANARY" not in out.out + out.err + caplog.text


async def test_a_linked_folder_that_hangs_is_named(tmp_path, monkeypatch):
    folder = tmp_path.resolve() / "course"
    release = threading.Event()
    real = policy._real

    def blocking(path):
        if str(path) == str(folder):
            release.wait()
        return real(path)

    monkeypatch.setattr(policy, "_real", blocking)
    before = run_folders()
    try:
        async with sandbox(path_limit=0.2) as client:
            launched = body(["/usr/bin/true"], deny=[str(folder)])
            r = await client.post("/sandboxes", json=launched)
            assert r.status_code == 503, r.text
            assert r.json()["detail"].startswith(f"{folder}: this folder did not answer")
            assert run_folders() == before
    finally:
        release.set()


async def test_programs_behind_links_start(tmp_path):
    base = tmp_path.resolve()
    real = base / "real" / "inner"
    real.mkdir(parents=True)
    program = real / "program"
    program.write_text('#!/bin/sh\necho "$0"\n')
    program.chmod(0o755)
    (base / "absolute").symlink_to(program)
    (base / "relative").symlink_to("real/inner/program")
    (base / "folder").symlink_to("real")
    async with sandbox() as client:
        for name in ("absolute", "relative", "folder/inner/program"):
            given = str(base / name)
            run = await launch(client, [given], read=[given])
            assert await finish(client, run) == (f"{given}\n", 0)
        # The venv's python reaches its install through uv's link for the minor version.
        assert await python(client, "import sys; print(sys.executable)") == f"{sys.executable}\n"


async def test_a_missing_opened_file_is_no_error(tmp_path):
    missing = str(tmp_path / "credentials.json")
    async with sandbox() as client:
        probe = f"import os; print(os.path.exists({missing!r}))"
        assert await python(client, probe, read=[missing]) == "False\n"


async def test_the_socket_path_is_short():
    async with sandbox() as client:
        run = await launch(client, ["/usr/bin/true"])
        assert len(run.socket.encode()) < 100
        assert Path(run.socket).parent == Path(run.folder).parent
        assert Path(run.folder).name == "work" and Path(run.socket).name == "mcp.sock"


async def test_a_link_is_read_and_not_written(tmp_path):
    signin = temp_file(tmp_path, "mine")
    script = (
        "cat codex/auth.json; echo; "
        "if (echo x > codex/auth.json); then echo 0; else echo 1; fi; "
        "touch codex/new && echo made"
    )
    async with sandbox() as client:
        run = await launch(
            client,
            ["/bin/sh", "-c", script],
            read=[str(signin)],
            links={"codex/auth.json": str(signin)},
        )
        text, _ = await finish(client, run)
    assert text.split() == ["mine", "1", "made"]
    assert signin.read_text() == "mine"


async def test_the_end_of_a_run_keeps_what_a_link_leads_to(tmp_path):
    kept = tmp_path / "kept"
    kept.mkdir()
    (kept / "file").write_text("mine")
    before = run_folders()
    async with sandbox() as client:
        run = await launch(
            client,
            ["/bin/sh", "-c", "cat a/b/file; sleep 60"],
            read=[str(kept)],
            links={"a/b": str(kept)},
        )
        await until(client, run, "mine")
        assert (await client.delete(f"/sandboxes/{run.id}")).status_code == 204
    assert run_folders() == before
    assert [path.name for path in kept.iterdir()] == ["file"]
    assert (kept / "file").read_text() == "mine"


async def test_a_refused_link_starts_nothing(tmp_path):
    before = run_folders()
    async with sandbox(supported=SUPPORTED) as client:
        links = {"../x": str(tmp_path / "file")}
        r = await client.post("/sandboxes", json=body(["/bin/sleep", "60"], links=links))
        assert r.status_code == 422, r.text
        assert r.json()["detail"] == "../x: a link's name must lie in the run's folder"
        nothing_left()
    assert run_folders() == before


async def test_a_versioned_node_runs_a_script_that_asks_for_node(tmp_path):
    found = shutil.which("node")
    assert found, "the job's runner has Node.js"
    base = tmp_path.resolve()  # outside /usr and the home
    node = base / "node-22"
    shutil.copy(os.path.realpath(found), node)
    script = base / "script"
    script.write_text("#!/usr/bin/env node\nconsole.log(process.version)\n")
    script.chmod(0o755)
    async with sandbox() as client:
        run = await launch(
            client,
            [str(script)],
            env={"PATH": "{folder}/bin"},  # the link is the only `node` there is
            read=[str(script), str(node)],
            links={"bin/node": str(node)},
        )
        text, exit_code = await finish(client, run)
    version = await asyncio.to_thread(subprocess.check_output, [str(node), "--version"], text=True)
    assert (text, exit_code) == (version, 0)
