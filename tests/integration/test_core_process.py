import asyncio
import concurrent.futures
import contextlib
import hashlib
import os
import signal
import socket
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import httpx
import psutil
import pytest
from groundly_cli import app as cli
from groundly_client import Client, GroundlyError
from groundly_contracts import runtime
from groundly_server.infra.subject_db import SubjectDatabase
from groundly_server.modules.subjects import Manifest, Material, Source
from groundly_server.modules.subjects.adapters import FileRegistry, SqlSubjectStore
from typer.testing import CliRunner

pytestmark = pytest.mark.slow


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_core_spawns_rag_writes_start_json_and_cleans_up(tmp_path, monkeypatch):
    port = _free_port()
    env = {
        **os.environ,
        "GROUNDLY_HOME": str(tmp_path),
        "GROUNDLY_PORT": str(port),
        "GROUNDLY_RAG_EMBEDDER": "hash",
    }
    monkeypatch.setenv("GROUNDLY_HOME", str(tmp_path))
    core = subprocess.Popen([sys.executable, "-m", "groundly_server"], env=env)
    try:
        for _ in range(300):
            if runtime.read_start():
                break
            time.sleep(0.2)
        info = runtime.read_start()
        assert info and info.port == port
        body = httpx.get(f"{info.url}/api/status").json()
        assert body["rag"]["state"] == "stopped" and body["rag"]["cause"] is None
        second = subprocess.run(
            [sys.executable, "-m", "groundly_server"],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert second.returncode == 1 and "already running" in second.stderr
    finally:
        core.send_signal(signal.SIGTERM)
        core.wait(20)
    assert runtime.read_start() is None and not runtime.start_path().exists()


def test_a_taken_port_is_named_and_leaves_no_start_json(tmp_path, monkeypatch):
    with socket.socket() as held:
        held.bind(("127.0.0.1", 0))
        held.listen()
        port = held.getsockname()[1]
        env = {
            **os.environ,
            "GROUNDLY_HOME": str(tmp_path),
            "GROUNDLY_PORT": str(port),
            "GROUNDLY_RAG_EMBEDDER": "hash",
        }
        r = subprocess.run(
            [sys.executable, "-m", "groundly_server"],
            env=env,
            capture_output=True,
            text=True,
            timeout=90,
            check=False,
        )
    monkeypatch.setenv("GROUNDLY_HOME", str(tmp_path))
    assert r.returncode == 1 and f"port {port} is in use" in r.stderr
    assert not runtime.start_path().exists()


STUB_WORKER = Path(__file__).parents[1] / "rag" / "stub_worker.py"
FILES = 6  # each takes the stub worker 1.8 s, so a stop or kill lands mid-run


def _of_home(home: Path) -> list[psutil.Process]:
    """Every process started with this GROUNDLY_HOME: Cores that are ending or frozen too,
    which start.json no longer finds, and their services."""
    found = []
    for process in psutil.process_iter():
        with contextlib.suppress(psutil.Error):
            if process.pid != os.getpid() and process.environ().get("GROUNDLY_HOME") == str(home):
                found.append(process)
    return found


def _kill_all(home: Path) -> None:
    for process in _of_home(home):
        with contextlib.suppress(psutil.Error):
            process.kill()


def _env(home: Path, monkeypatch) -> dict[str, str]:
    """A home and a port of their own, for the test process too."""
    monkeypatch.setenv("GROUNDLY_HOME", str(home))
    return {
        **os.environ,
        "GROUNDLY_HOME": str(home),
        "GROUNDLY_PORT": str(_free_port()),
        "GROUNDLY_RAG_EMBEDDER": "hash",
    }


def _cli(env: dict[str, str]):
    def groundly(*argv):
        return subprocess.run(
            ["groundly", *argv], env=env, capture_output=True, text=True, timeout=120, check=False
        )

    return groundly


@contextlib.contextmanager
def _core(env: dict[str, str], code: str | None = None, **popen):
    """A Core that is the test's own child, running `code` in place of the module. Whatever
    was started in its home is gone afterwards."""
    argv = ["-c", code] if code else ["-m", "groundly_server"]
    core = subprocess.Popen([sys.executable, *argv], env=env, **popen)
    try:
        yield core
    finally:
        _kill_all(Path(env["GROUNDLY_HOME"]))
        core.wait(20)


def _until(check, what: str, timeout: float = 60):
    """Poll `check` until it returns something truthy; fail naming `what` after `timeout`."""
    deadline = time.monotonic() + timeout
    while not (value := check()):
        assert time.monotonic() < deadline, f"timed out after {timeout} s waiting for {what}"
        time.sleep(0.1)
    return value


@pytest.fixture
def slow_core(tmp_path, monkeypatch):
    """A real Core started with `groundly start` in an isolated home, on the hash embedder and
    a stub extraction worker that sleeps per file; a course folder of FILES such files. Yields
    the CLI runner and the folder; whatever Core is left running is stopped in teardown."""
    home = tmp_path / "home"
    course = tmp_path / "course"
    course.mkdir()
    for n in range(FILES):
        (course / f"slowpages-{n}.txt").write_text(f"note {n}\n")
    env = {
        **_env(home, monkeypatch),
        "GROUNDLY_RAG_EXTRACTOR": str(STUB_WORKER),
        # A test reads the RAG service's spans while its job still runs.
        "OTEL_BSP_SCHEDULE_DELAY": "200",
    }
    groundly = _cli(env)
    started = groundly("start")
    assert started.returncode == 0, started.stdout + started.stderr
    try:
        yield groundly, course
    finally:
        info = runtime.read_start()
        if info is not None:
            groundly("stop")
        _kill_all(home)


def _client() -> Client:
    info = runtime.read_start()
    assert info is not None, "Core is not running"
    return Client(info.url)


def _index_until_one_file_is_committed(course: Path) -> int:
    job = _client().index("demo", course)
    _until(lambda: _client().job(job.id).items, f"job {job.id} to commit its first file")
    detail = _client().job(job.id)
    assert detail.state == "running" and len(detail.items) < FILES, detail
    return job.id


def _indexed(job) -> set[str]:
    return {f.relative_path for f in job.items if f.status == "indexed"}


def test_stop_during_a_job_records_interrupted_server_stopped(slow_core):
    groundly, course = slow_core
    job_id = _index_until_one_file_is_committed(course)
    stopped = groundly("stop")
    assert stopped.returncode == 0, stopped.stdout + stopped.stderr
    assert groundly("start").returncode == 0
    job = _client().job(job_id)
    assert (job.state, job.reason) == ("interrupted", "server stopped")
    kept = _indexed(job)
    assert kept, "the files committed before the stop are recorded"
    assert {m.name for m in _client().outline("demo").sources[0].children} >= kept


def test_kill_9_during_a_job_is_interrupted_on_the_next_start(slow_core):
    groundly, course = slow_core
    job_id = _index_until_one_file_is_committed(course)
    info = runtime.read_start()
    assert info is not None
    os.kill(info.pid, signal.SIGKILL)
    _until(lambda: runtime.read_start() is None, "the killed Core to stop answering")
    assert groundly("start").returncode == 0
    jobs = _client().jobs().jobs
    assert [(j.id, j.state, j.reason) for j in jobs] == [
        (job_id, "interrupted", "Core exited unexpectedly")
    ], "nothing restarts on its own"
    first = _client().job(job_id)
    retried = groundly("jobs", "retry", str(job_id))
    assert retried.returncode == 0, retried.stdout + retried.stderr
    second = _client().job(_client().jobs().jobs[0].id)
    assert (second.state, second.retry_of) == ("succeeded", job_id)
    unchanged = {f.relative_path for f in second.items if f.status == "unchanged"}
    assert _indexed(first) <= unchanged, "files the first run committed are not sent again"
    assert unchanged | _indexed(second) == {f"slowpages-{n}.txt" for n in range(FILES)}
    assert not unchanged & _indexed(second)


def _cmdline(proc: psutil.Process) -> str:
    with contextlib.suppress(psutil.Error):
        return " ".join(proc.cmdline())
    return ""


def test_killing_rag_fails_one_search_and_the_next_one_works(slow_core):
    _groundly, course = slow_core
    one = course.parent / "one"
    one.mkdir()
    (one / "note.txt").write_text("note\n")
    job = _client().index("demo", one)
    _until(lambda: _client().job(job.id).state == "succeeded", f"job {job.id} to succeed")

    info = runtime.read_start()
    assert info is not None
    rag = next(p for p in psutil.Process(info.pid).children() if "groundly_rag" in _cmdline(p))
    rag.send_signal(signal.SIGSTOP)
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(_client().search, "demo", "note")
            time.sleep(0.3)
            assert not future.done()
            rag.send_signal(signal.SIGKILL)
            with pytest.raises(GroundlyError, match="SIGKILL"):
                future.result(timeout=15)
    finally:
        with contextlib.suppress(psutil.NoSuchProcess):
            rag.send_signal(signal.SIGCONT)

    result = _client().search("demo", "note")
    assert result.hits


def _file_spans(db: Path) -> int:
    if not db.exists():
        return 0
    with contextlib.closing(sqlite3.connect(db)) as conn:
        try:
            return conn.execute("select count(*) from spans where name = 'file'").fetchone()[0]
        except sqlite3.OperationalError:  # the table isn't there yet
            return 0


def test_killing_rag_mid_index_fails_the_job_and_keeps_committed_files(slow_core):
    groundly, course = slow_core
    job_id = _index_until_one_file_is_committed(course)

    info = runtime.read_start()
    assert info is not None
    traces = course.parent / "home" / "traces.db"
    _until(lambda: _file_spans(traces), "a file's span to reach traces.db")
    rag = next(p for p in psutil.Process(info.pid).children() if "groundly_rag" in _cmdline(p))
    extractor = next(p for p in rag.children() if "stub_worker" in _cmdline(p))
    rag.kill()
    try:
        extractor.wait(timeout=5)
    finally:
        if extractor.is_running():
            extractor.kill()

    failed = _until(
        lambda: j if (j := _client().job(job_id)).state == "failed" else None,
        f"job {job_id} to fail after RAG SIGKILL",
    )
    assert failed.error is not None and "SIGKILL" in failed.error
    committed = _indexed(failed)
    assert committed
    assert {m.name for m in _client().outline("demo").sources[0].children} >= committed

    # The files read before the crash are in the job's tree, without the request they ran in.
    tree = _until(
        lambda: httpx.get(f"{info.url}/api/jobs/{job_id}/trace").json()["trace"],
        f"the tree of job {job_id}",
    )
    assert any(s["name"] == "file" and s["count"] >= 1 for s in tree["steps"]), tree

    retried = groundly("jobs", "retry", str(job_id))
    assert retried.returncode == 0, retried.stdout + retried.stderr
    retried_job = _client().job(_client().jobs().jobs[0].id)
    assert retried_job.state == "succeeded"
    assert {m.name for m in _client().outline("demo").sources[0].children} == {
        f"slowpages-{n}.txt" for n in range(FILES)
    }


@pytest.mark.parametrize("victim", ["core", "rag"])
def test_killing_parent_during_extraction_leaves_no_process(slow_core, victim):
    _groundly, course = slow_core
    hang_dir = course.parent / "hang"
    hang_dir.mkdir()
    (hang_dir / "pagehang.txt").write_text("hang\n")
    job = _client().index("demo", hang_dir)

    info = runtime.read_start()
    assert info is not None
    core_proc = psutil.Process(info.pid)

    def _rag_and_worker():
        children = core_proc.children(recursive=True)
        if len(children) >= 2 and any("stub_worker" in _cmdline(c) for c in children):
            return children
        return None

    descendants = _until(_rag_and_worker, f"job {job.id} to spawn RAG and extractor")
    rag = next(p for p in descendants if "groundly_rag" in _cmdline(p))
    (core_proc if victim == "core" else rag).kill()
    _gone, alive = psutil.wait_procs(descendants, timeout=12)
    for process in alive:
        process.kill()
    assert alive == []


def test_status_never_starts_rag_and_names_a_crash(slow_core):
    _groundly, course = slow_core
    info = runtime.read_start()
    assert info is not None
    core_proc = psutil.Process(info.pid)

    before = _client().status()
    assert before.rag.state == "stopped"
    assert before.rag.cause is None
    assert before.rag.ended is None
    assert before.core.memory_mb is not None and before.core.memory_mb > 0
    assert (before.jobs.running, before.jobs.queued) == (0, 0)
    assert not any("groundly_rag" in _cmdline(c) for c in core_proc.children())

    job_id = _index_until_one_file_is_committed(course)
    during = _client().status()
    assert during.rag.state == "running"
    assert during.rag.memory_mb is not None and during.rag.memory_mb > 0
    assert isinstance(during.rag.models, list)
    assert during.jobs.running == 1

    _until(
        lambda: _client().job(job_id).state == "succeeded",
        f"job {job_id} to succeed",
    )
    rag = next(p for p in core_proc.children() if "groundly_rag" in _cmdline(p))
    rag.send_signal(signal.SIGKILL)

    def _crashed():
        s = _client().status()
        return s if s.rag.state == "stopped" else None

    after_crash = _until(_crashed, "status to report RAG crash", timeout=10)
    assert after_crash.rag.cause == "SIGKILL"
    assert after_crash.rag.ended == "failed"
    assert after_crash.rag.memory_mb is None
    assert after_crash.rag.models == []

    # Asking status again never restarts RAG.
    again = _client().status()
    assert again.rag.state == "stopped"
    assert not any("groundly_rag" in _cmdline(c) for c in core_proc.children())


def test_status_still_answers_while_rag_is_frozen(slow_core):
    _groundly, course = slow_core
    one = course.parent / "one"
    one.mkdir()
    (one / "note.txt").write_text("note\n")
    job = _client().index("demo", one)
    _until(lambda: _client().job(job.id).state == "succeeded", f"job {job.id} to succeed")

    info = runtime.read_start()
    assert info is not None
    rag = next(p for p in psutil.Process(info.pid).children() if "groundly_rag" in _cmdline(p))
    rag.send_signal(signal.SIGSTOP)
    try:
        assert runtime.read_start() is not None
        status = _client().status()
        assert status.rag.state == "not_answering"
        assert status.rag.models == []
    finally:
        with contextlib.suppress(psutil.NoSuchProcess):
            rag.send_signal(signal.SIGCONT)


def test_stopping_core_leaves_no_service(slow_core):
    groundly, _ = slow_core
    info = runtime.read_start()
    assert info is not None
    listed = httpx.get(f"{info.url}/api/runs/agents", timeout=90)
    assert listed.status_code == 200, listed.text

    services = {
        name: child
        for child in psutil.Process(info.pid).children()
        for name in ("groundly_bridge", "groundly_sandbox")
        if name in child.cmdline()
    }
    assert set(services) == {"groundly_bridge", "groundly_sandbox"}
    status = httpx.get(f"{info.url}/api/status").json()
    assert status["bridge"]["state"] == status["sandbox"]["state"] == "running", status

    _stop_ends_everything(groundly)


def _alive(process: psutil.Process) -> bool:
    try:
        return process.status() != psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return False


def _files(home: Path) -> dict[Path, tuple[int, int]]:
    return {p: (p.stat().st_size, p.stat().st_mtime_ns) for p in home.rglob("*") if p.is_file()}


def _stop_ends_everything(groundly) -> None:
    """`groundly stop` with a real Core, and everything a successful one promises."""
    info = runtime.read_start()
    assert info is not None
    core = psutil.Process(info.pid)
    processes = [core, *core.children(recursive=True)]
    stopped = groundly("stop")
    assert stopped.returncode == 0, stopped.stdout + stopped.stderr
    assert stopped.stdout == "Groundly stopped\n"
    assert not [p for p in processes if _alive(p)]
    before = _files(runtime.home())
    time.sleep(1)
    assert _files(runtime.home()) == before
    assert not runtime.start_path().exists()


def _job_after_a_restart(groundly, job_id: int):
    started = groundly("start")
    assert started.returncode == 0, started.stdout + started.stderr
    return _client().job(job_id)


def test_a_stop_ends_core_while_it_hashes_a_large_file(slow_core):
    groundly, course = slow_core
    large = course.parent / "large"
    large.mkdir()
    with open(large / "lecture.md", "wb") as lecture:
        lecture.truncate(60 * 10**9)  # sparse: it takes no space, and half a minute to hash
    job = _client().index("demo", large)
    _until(lambda: _client().job(job.id).state == "running", f"job {job.id} to run")
    time.sleep(1)

    _stop_ends_everything(groundly)

    cut = _job_after_a_restart(groundly, job.id)
    assert (cut.state, cut.reason, cut.items) == ("interrupted", "server stopped", [])


def test_a_stop_during_a_copy_leaves_no_part_of_it(slow_core):
    groundly, course = slow_core
    many = course.parent / "many"
    many.mkdir()
    for n in range(4000):
        (many / f"note-{n}.md").write_text(f"note {n}\n")
    job = _client().index("demo", many, copy=True)
    home = runtime.home()
    _until(
        lambda: any(p.is_file() for p in home.glob("transfers/copy-*/**/*")),
        "the first file to be copied",
    )

    _stop_ends_everything(groundly)

    copies = home / "subjects" / "demo" / "materials"
    cut = _job_after_a_restart(groundly, job.id)
    assert (cut.state, cut.reason) == ("interrupted", "server stopped")
    assert not list(home.glob("transfers/copy-*"))
    assert len(list(copies.rglob("*.md"))) in (0, 4000)
    retried = _client().retry_job(job.id)
    done = _until(
        lambda: j if (j := _client().job(retried.id)).state not in ("queued", "running") else None,
        "the retry to end",
        timeout=300,
    )
    assert done.state == "succeeded", done.error
    assert len(list(copies.rglob("*.md"))) == 4000


def _seed_course(tmp_path: Path, home: Path, content: bytes) -> None:
    """A course `apd` with one indexed file of a linked folder."""
    course = tmp_path / "course"
    course.mkdir()
    (course / "big.pdf").write_bytes(content)
    registry = FileRegistry(home)
    registry.write_manifest(Manifest("apd", None, "t"))
    registry.write_sources("apd", [Source("course", course)])
    row = Material(
        "course",
        "big.pdf",
        hashlib.sha256(content).hexdigest(),
        len(content),
        1,
        "indexed",
        True,
        1,
        1,
        None,
        "t",
    )
    asyncio.run(SqlSubjectStore(SubjectDatabase(home)).save("apd", "default", [row]))


# An export that stays on its first file.
SLOW_EXPORT = """
import time
from groundly_server.modules.sharing import adapters
adapters._copy = lambda *_: time.sleep(120)
from groundly_server.__main__ import main
main()
"""


def test_a_stop_during_an_export_cuts_it_off(tmp_path, monkeypatch):
    home = tmp_path / "home"
    _seed_course(tmp_path, home, b"a lecture")
    target = tmp_path / "out"
    target.mkdir()
    env = _env(home, monkeypatch)
    groundly = _cli(env)
    with _core(env, SLOW_EXPORT), concurrent.futures.ThreadPoolExecutor(1) as pool:
        _until(runtime.read_start, "Core to start")
        export = pool.submit(groundly, "export", "apd", "--to", str(target), "--parts", "materials")
        _until(lambda: list(home.glob("transfers/export-*/*.groundly")), "the bundle to be staged")

        _stop_ends_everything(groundly)

        cut = export.result(timeout=30)
        assert cut.returncode == 1 and "Groundly isn't running" in cut.stderr, cut.stderr
        assert not list(target.iterdir())
        assert groundly("start").returncode == 0
        assert not list((home / "transfers").iterdir())


def _service(info: runtime.StartInfo, name: str) -> psutil.Process:
    return next(p for p in psutil.Process(info.pid).children() if name in _cmdline(p))


def _listening(info: runtime.StartInfo) -> bool:
    """Whether Core still answers a route that asks no service."""
    try:
        httpx.get(f"{info.url}/api/subjects", timeout=1)
    except httpx.TransportError:
        return False
    return True


def test_a_start_during_a_stop_is_refused_and_two_starts_give_one_core(slow_core):
    groundly, course = slow_core
    one = course.parent / "one"
    one.mkdir()
    (one / "note.txt").write_text("note\n")
    job = _client().index("demo", one)
    _until(lambda: _client().job(job.id).state == "succeeded", f"job {job.id} to succeed")
    info = runtime.read_start()
    assert info is not None
    assert httpx.get(f"{info.url}/api/runs/agents", timeout=90).status_code == 200
    core = psutil.Process(info.pid)
    # Frozen, each is waited for 5 s after Core has stopped serving.
    for name in ("groundly_rag", "groundly_bridge", "groundly_sandbox"):
        _service(info, name).suspend()

    with concurrent.futures.ThreadPoolExecutor(2) as pool:
        stopping = pool.submit(groundly, "stop")
        _until(lambda: not _listening(info), "Core to stop serving")
        early = groundly("start")
        assert _alive(core), "the first Core had ended before the second start was over"
        assert early.returncode == 1, early.stdout
        assert "Groundly is still stopping" in early.stderr, early.stderr
        stopped = stopping.result(timeout=60)
        assert stopped.returncode == 0, stopped.stdout + stopped.stderr

        both = [pool.submit(groundly, "start") for _ in range(2)]
        outputs = [start.result(timeout=90) for start in both]

    def cores() -> list[int]:
        found = []
        for process in _of_home(runtime.home()):
            with contextlib.suppress(psutil.Error):
                if "groundly_server" in process.cmdline():
                    found.append(process.pid)
        return found

    assert any(o.returncode == 0 for o in outputs), [o.stderr for o in outputs]
    _until(lambda: len(cores()) == 1, "the refused Core to end")
    time.sleep(1)
    winner = runtime.read_start()
    assert winner is not None and cores() == [winner.pid]


def test_a_stop_that_runs_out_of_time_names_the_process(slow_core, monkeypatch):
    info = runtime.read_start()
    assert info is not None
    kill = os.kill

    def freeze_first(pid: int, signum: int) -> None:
        if signum == signal.SIGTERM:
            kill(pid, signal.SIGSTOP)
        kill(pid, signum)

    monkeypatch.setattr(cli, "_STOP_SECONDS", 1)
    try:
        with monkeypatch.context() as patched:  # psutil signals through os.kill too
            patched.setattr(os, "kill", freeze_first)
            stopped = CliRunner().invoke(cli.app, ["stop"])
        assert stopped.exit_code == 1, stopped.output
        assert stopped.stderr == (
            f"Groundly did not stop within 1 s — process {info.pid} is still ending."
            " Wait before you start it again.\n"
        )
        assert runtime.start_path().exists()
    finally:
        with contextlib.suppress(ProcessLookupError):
            os.kill(info.pid, signal.SIGCONT)
        core = psutil.Process(info.pid) if psutil.pid_exists(info.pid) else None
        _until(lambda: core is None or not _alive(core), "Core to end from the signal it got")


# A Core that serves until the file `fail` appears in its home, and then has a thread of its
# own still busy.
FAILS_WHILE_SERVING = """
import asyncio, threading, time
import uvicorn
from groundly_contracts.runtime import home

async def main_loop(self):
    while not (home() / "fail").exists():
        await asyncio.sleep(0.1)
    threading.Thread(target=time.sleep, args=(120,)).start()
    raise {error}("made to fail")

uvicorn.Server.main_loop = main_loop
from groundly_server.__main__ import main
main()
"""


@pytest.mark.parametrize("error", ["RuntimeError", "OSError", "SystemExit"])
def test_a_core_that_fails_while_it_serves_ends_and_cleans_up(tmp_path, monkeypatch, error):
    env = _env(tmp_path, monkeypatch)
    with _core(env, FAILS_WHILE_SERVING.format(error=error)) as core:
        info = _until(runtime.read_start, "Core to start")
        assert httpx.get(f"{info.url}/api/runs/agents", timeout=90).status_code == 200
        services = psutil.Process(core.pid).children(recursive=True)
        assert {"groundly_bridge", "groundly_sandbox"} <= {a for p in services for a in p.cmdline()}

        (tmp_path / "fail").touch()

        assert core.wait(60) != 0
        assert not [p for p in services if _alive(p)]
        assert not runtime.start_path().exists()


CANNOT_START = """
from groundly_server.modules.subjects.adapters import FileRegistry

def recover(self):
    raise OSError("made to fail")

FileRegistry.recover = recover
from groundly_server.__main__ import main
main()
"""


def test_a_core_that_cannot_start_says_why_and_leaves_no_file(tmp_path, monkeypatch):
    env = _env(tmp_path, monkeypatch)
    with _core(env, CANNOT_START, stderr=subprocess.PIPE, text=True) as core:
        _, errors = core.communicate(timeout=60)
    assert core.returncode == 3, errors
    assert errors.rstrip().endswith("Application startup failed. Exiting."), errors
    assert not runtime.start_path().exists()


def test_stop_is_not_held_up_by_an_open_event_stream(slow_core):
    groundly, _course = slow_core
    info = runtime.read_start()
    assert info is not None
    with (
        concurrent.futures.ThreadPoolExecutor(1) as pool,
        httpx.stream("GET", f"{info.url}/api/events", timeout=60) as response,
    ):
        assert response.status_code == 200
        reading = pool.submit(response.read)  # raises if the body is cut short
        started = time.monotonic()
        stopped = groundly("stop")
        took = time.monotonic() - started
        assert stopped.returncode == 0, stopped.stdout + stopped.stderr
        reading.result(timeout=10)
        again = groundly("start")  # the page is still open
        assert again.returncode == 0, again.stdout + again.stderr
    assert took < 4, f"the stop waited {took:.1f} s for the open stream"


def test_a_start_clears_transfers_and_restores_a_subject_and_a_copy_moved_aside(
    tmp_path, monkeypatch
):
    port = _free_port()
    env = {
        **os.environ,
        "GROUNDLY_HOME": str(tmp_path),
        "GROUNDLY_PORT": str(port),
        "GROUNDLY_RAG_EMBEDDER": "hash",
    }
    monkeypatch.setenv("GROUNDLY_HOME", str(tmp_path))
    registry = FileRegistry(tmp_path)
    registry.write_manifest(Manifest("apd", "Algorithms", "t"))
    registry.write_manifest(Manifest("os", None, "t"))
    transfers = tmp_path / "transfers"
    (transfers / "replaced").mkdir(parents=True)
    os.rename(tmp_path / "subjects" / "apd", transfers / "replaced" / "apd")
    copy = transfers / "replaced-copies" / "os" / "lab"
    copy.mkdir(parents=True)
    (copy / "a.pdf").write_text("a")
    (transfers / "import-1").mkdir()
    core = subprocess.Popen([sys.executable, "-m", "groundly_server"], env=env)
    try:
        _until(runtime.read_start, "Core to start")
        assert registry.manifest("apd").title == "Algorithms"
        assert (tmp_path / "subjects/os/materials/lab/a.pdf").read_text() == "a"
        assert sorted(p.name for p in transfers.iterdir()) == ["replaced", "replaced-copies"]
        assert not list((transfers / "replaced").iterdir())
    finally:
        core.send_signal(signal.SIGTERM)
        core.wait(20)


# An export that takes a second over each file, so that its folder is seen.
PAUSING_EXPORT = """
import time
from groundly_server.modules.sharing import adapters
copy = adapters._copy
adapters._copy = lambda *args: time.sleep(1) or copy(*args)
from groundly_server.__main__ import main
main()
"""


def test_a_client_gone_before_the_first_byte_leaves_no_staging_folder(tmp_path, monkeypatch):
    home = tmp_path / "home"
    _seed_course(tmp_path, home, b"a lecture")
    port = _free_port()
    env = {
        **os.environ,
        "GROUNDLY_HOME": str(home),
        "GROUNDLY_PORT": str(port),
        "GROUNDLY_RAG_EMBEDDER": "hash",
    }
    monkeypatch.setenv("GROUNDLY_HOME", str(home))
    core = subprocess.Popen([sys.executable, "-c", PAUSING_EXPORT], env=env)
    try:
        _until(runtime.read_start, "start.json")
        with socket.create_connection(("127.0.0.1", port)) as connection:
            connection.sendall(
                b"GET /api/subjects/apd/export?parts=materials HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n"
            )
        transfers = home / "transfers"
        _until(lambda: transfers.is_dir() and any(transfers.iterdir()), "the export to start")
        _until(lambda: not any(transfers.iterdir()), "the staging folder to be removed")
    finally:
        core.send_signal(signal.SIGTERM)
        core.wait(20)
