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
from groundly_client import Client, GroundlyError
from groundly_contracts import runtime
from groundly_server.infra.subject_db import SubjectDatabase
from groundly_server.modules.subjects import Manifest, Material, Source
from groundly_server.modules.subjects.adapters import FileRegistry, SqlSubjectStore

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
        **os.environ,
        "GROUNDLY_HOME": str(home),
        "GROUNDLY_PORT": str(_free_port()),
        "GROUNDLY_RAG_EMBEDDER": "hash",
        "GROUNDLY_RAG_EXTRACTOR": str(STUB_WORKER),
        # A test reads the RAG service's spans while its job still runs.
        "OTEL_BSP_SCHEDULE_DELAY": "200",
    }
    monkeypatch.setenv("GROUNDLY_HOME", str(home))

    def groundly(*argv):
        return subprocess.run(
            ["groundly", *argv], env=env, capture_output=True, text=True, timeout=120, check=False
        )

    started = groundly("start")
    assert started.returncode == 0, started.stdout + started.stderr
    try:
        yield groundly, course
    finally:
        info = runtime.read_start()
        if info is not None:
            groundly("stop")
            with contextlib.suppress(ProcessLookupError):
                os.kill(info.pid, signal.SIGKILL)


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

    stopped = groundly("stop")
    assert stopped.returncode == 0, stopped.stdout + stopped.stderr
    # The stop returns before the services have ended.
    _until(lambda: not any(_alive(p) for p in services.values()), "the services to end", timeout=10)


def _alive(process: psutil.Process) -> bool:
    try:
        return process.status() != psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return False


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


def test_a_client_gone_before_the_first_byte_leaves_no_staging_folder(tmp_path, monkeypatch):
    course = tmp_path / "course"
    course.mkdir()
    content = os.urandom(32 * 1024 * 1024)  # long enough to compress for the folder to be seen
    (course / "big.pdf").write_bytes(content)
    home = tmp_path / "home"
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
    asyncio.run(SqlSubjectStore(SubjectDatabase(home)).save("apd", [row]))
    port = _free_port()
    env = {
        **os.environ,
        "GROUNDLY_HOME": str(home),
        "GROUNDLY_PORT": str(port),
        "GROUNDLY_RAG_EMBEDDER": "hash",
    }
    monkeypatch.setenv("GROUNDLY_HOME", str(home))
    core = subprocess.Popen([sys.executable, "-m", "groundly_server"], env=env)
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
