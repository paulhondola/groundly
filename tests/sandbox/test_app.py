import asyncio
import os
import subprocess
import sys
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import psutil
import pytest
from groundly_contracts.sandbox import Launched, Output, SandboxSupport
from groundly_sandbox.app import create_app
from groundly_telemetry import setup_tracing, shutdown_tracing

SUPPORTED = SandboxSupport(supported=True, cause=None)

ECHO = (
    "import sys\n"
    "for line in sys.stdin:\n"
    "    print('got ' + line.strip(), flush=True)\n"
    "    if line.strip() == 'bye': break\n"
    "sys.exit(3)\n"
)
TREE = (
    "import subprocess, sys, time\n"
    "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
    "print(child.pid, flush=True)\n"
    "time.sleep(60)\n"
)


# A child in a session of its own, outside the leader's group and its descendants once it exits.
DETACHED = (
    "import subprocess, sys\n"
    "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'],\n"
    "    start_new_session=True, stdout=subprocess.DEVNULL)\n"
    "print(child.pid, flush=True)\n"
)


def body(code: str, **kwargs) -> dict:
    launch = {"argv": [sys.executable, "-c", code], "env": {}, "read": [], "write": [], "deny": []}
    return launch | kwargs


@asynccontextmanager
async def sandbox(**kwargs):
    app = create_app(
        token="t",
        **{"confine": lambda request, folder: request.argv, "supported": SUPPORTED} | kwargs,
    )
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app),
            base_url="http://sandbox",
            headers={"Authorization": "Bearer t"},
        ) as client,
    ):
        yield client


async def start(client: httpx.AsyncClient, code: str, **kwargs) -> Launched:
    r = await client.post("/sandboxes", json=body(code, **kwargs))
    assert r.status_code == 201, r.text
    return Launched.model_validate_json(r.content)


async def output(client: httpx.AsyncClient, run: Launched, after: int) -> Output:
    r = await client.get(f"/sandboxes/{run.id}/stdout", params={"after": after})
    assert r.status_code == 200, r.text
    return Output.model_validate_json(r.content)


async def first_line(client: httpx.AsyncClient, run: Launched) -> str:
    text = ""
    while "\n" not in text:
        text += (await output(client, run, len(text))).data
    return text.splitlines()[0]


async def finished(client: httpx.AsyncClient, run: Launched, after: int = 0) -> None:
    while (chunk := await output(client, run, after)).exit_code is None:
        after = chunk.next


def gone(*pids: int) -> None:
    processes = []
    for pid in pids:
        try:
            processes.append(psutil.Process(pid))
        except psutil.NoSuchProcess:
            pass
    _, alive = psutil.wait_procs(processes, timeout=5)
    # A zombie has exited; only its parent's wait is missing.
    assert [p for p in alive if p.status() != psutil.STATUS_ZOMBIE] == []


def pids_under(run: Launched) -> list[int]:
    found = []
    for process in psutil.process_iter():
        try:
            if Path(process.cwd()) == Path(run.folder):
                found.append(process.pid)
        except (psutil.Error, OSError):
            pass
    return found


async def test_a_launch_runs_in_its_own_folder_and_relays_stdio():
    async with sandbox() as client:
        code = "import os; print(os.getcwd()); print(os.environ['TMPDIR'], flush=True)\n" + ECHO
        run = await start(client, code)
        assert run.socket == run.folder + "/mcp.sock"
        assert len(run.socket.encode()) < 100 and run.folder == os.path.realpath(run.folder)
        text, offset, exit_code = "", 0, None
        while text.count("\n") < 2:
            chunk = await output(client, run, offset)
            text, offset = text + chunk.data, chunk.next
        assert text == f"{run.folder}\n{run.folder}\n" and offset == len(text)
        for line in ("héllo", "bye"):
            r = await client.post(f"/sandboxes/{run.id}/stdin", json={"data": line + "\n"})
            assert r.status_code == 204, r.text
        while exit_code is None:
            chunk = await output(client, run, offset)
            assert chunk.next == offset + len(chunk.data)
            text, offset, exit_code = text + chunk.data, chunk.next, chunk.exit_code
        assert text.endswith("got héllo\ngot bye\n") and exit_code == 3
        # A write to the dead process is not an error: its stdout already says it has gone.
        r = await client.post(f"/sandboxes/{run.id}/stdin", json={"data": "late\n"})
        assert r.status_code == 204, r.text


async def test_stdout_waits_for_output():
    async with sandbox() as client:
        run = await start(client, ECHO)
        waiting = asyncio.create_task(output(client, run, 0))
        await asyncio.sleep(0.3)
        assert not waiting.done()
        await client.post(f"/sandboxes/{run.id}/stdin", json={"data": "x\n"})
        chunk = await asyncio.wait_for(waiting, 5)
        assert chunk.data == "got x\n" and chunk.exit_code is None


async def test_an_exit_is_reported_while_a_grandchild_holds_stdout():
    code = TREE.replace("time.sleep(60)\n", "")
    async with sandbox() as client:
        run = await start(client, code)
        child = int(await first_line(client, run))
        async with asyncio.timeout(5):
            await finished(client, run)
        gone(child)


async def test_deleting_a_sandbox_kills_its_process_tree_and_removes_its_folder():
    async with sandbox() as client:
        run = await start(client, TREE)
        child = int(await first_line(client, run))
        leader = next(p for p in pids_under(run) if p != child)
        health = await client.get("/health")
        assert health.json()["working"] == [run.id]
        waiting = asyncio.create_task(client.get(f"/sandboxes/{run.id}/stdout?after=999"))
        await asyncio.sleep(0.1)
        assert (await client.delete(f"/sandboxes/{run.id}")).status_code == 204
        await asyncio.wait_for(waiting, 5)
        gone(leader, child)
        assert not Path(run.folder).exists()
        assert (await client.get("/health")).json()["working"] == []
        assert (await client.delete(f"/sandboxes/{run.id}")).status_code == 404
        assert (await client.get(f"/sandboxes/{run.id}/stdout")).status_code == 404
        r = await client.post(f"/sandboxes/{run.id}/stdin", json={"data": ""})
        assert r.status_code == 404


async def test_deleting_a_sandbox_kills_a_detached_child_whose_leader_has_gone():
    async with sandbox() as client:
        run = await start(client, DETACHED)
        child = int(await first_line(client, run))
        try:
            await finished(client, run)
            assert (await client.delete(f"/sandboxes/{run.id}")).status_code == 204
            gone(child)
        finally:
            if psutil.pid_exists(child):
                psutil.Process(child).kill()


async def folder_gone(run: Launched) -> None:
    async with asyncio.timeout(10):
        while Path(run.folder).exists():
            await asyncio.sleep(0.05)


@pytest.mark.parametrize("code", ["import time; time.sleep(60)", "pass"], ids=["running", "exited"])
async def test_a_sandbox_whose_output_nobody_asks_for_is_ended(code):
    async with sandbox(unread_limit=0.3) as client:
        run = await start(client, code)
        await folder_gone(run)
        r = await client.get(f"/sandboxes/{run.id}/stdout")
        assert r.status_code == 404


async def test_a_sandbox_that_is_being_read_is_kept():
    """A request held for longer than the limit counts, and so does the gap between two."""
    code = "import time; time.sleep(1); print('a', flush=True); time.sleep(60)"
    async with sandbox(unread_limit=0.4) as client:
        run = await start(client, code)
        first = await output(client, run, 0)
        assert first.data == "a\n" and first.exit_code is None
        await asyncio.sleep(0.2)
        assert Path(run.folder).exists()
        await folder_gone(run)


async def test_an_unsupported_platform_starts_nothing(tmp_path):
    unsupported = SandboxSupport(supported=False, cause="no sandbox here")
    marker = tmp_path / "ran"
    async with sandbox(supported=unsupported) as client:
        r = await client.post("/sandboxes", json=body(f"open({str(marker)!r}, 'w')"))
        assert r.status_code == 503 and r.json() == {"detail": "no sandbox here"}
        assert (await client.get("/health")).json()["support"] == unsupported.model_dump()
    assert not marker.exists()


async def test_a_refused_launch_starts_nothing(tmp_path):
    marker = tmp_path / "ran"
    closed = tmp_path / "groundly"
    closed.mkdir()
    async with sandbox(closed=[closed]) as client:
        code = f"open({str(marker)!r}, 'w')"
        r = await client.post("/sandboxes", json=body(code, read=[str(closed)]))
        assert r.status_code == 422 and str(closed) in r.json()["detail"]
        r = await client.post("/sandboxes", json=body(code, argv=["/no/such/program"]))
        assert r.status_code == 422, r.text
        assert (await client.get("/health")).json()["working"] == []
    assert not marker.exists()


async def test_every_launch_also_denies_the_closed_folders(tmp_path):
    seen = []

    def confine(request, folder):
        seen.append(request.deny)
        return request.argv

    async with sandbox(confine=confine, closed=[tmp_path]) as client:
        await start(client, "pass", deny=["/opt/course"])
    assert seen == [["/opt/course", str(tmp_path)]]


@pytest.mark.parametrize(
    "method, path",
    [
        ("GET", "/health"),
        ("POST", "/sandboxes"),
        ("POST", "/sandboxes/x/stdin"),
        ("GET", "/sandboxes/x/stdout"),
        ("DELETE", "/sandboxes/x"),
        ("GET", "/nowhere"),
    ],
)
async def test_every_route_needs_the_token(method, path):
    async with sandbox() as client:
        r = await client.request(method, path, headers={"Authorization": "Bearer no"})
        assert r.status_code == 401
        assert r.json() == {"detail": "missing or wrong Sandbox token"}


async def test_the_service_ends_its_children_when_it_exits():
    async with sandbox() as client:
        run = await start(client, TREE)
        child = int(await first_line(client, run))
        leader = next(p for p in pids_under(run) if p != child)
    gone(leader, child)
    assert not Path(run.folder).exists()


def test_the_entry_point_serves_with_its_token_and_exits_when_stdin_closes(tmp_path):
    env = os.environ | {"GROUNDLY_SANDBOX_TOKEN": "t", "GROUNDLY_HOME": str(tmp_path)}
    with subprocess.Popen(
        [sys.executable, "-m", "groundly_sandbox"],
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    ) as service:
        try:
            assert service.stdin and service.stdout
            port = int(service.stdout.readline())
            url = f"http://127.0.0.1:{port}/health"
            assert httpx.get(url, trust_env=False).status_code == 401
            r = httpx.get(url, headers={"Authorization": "Bearer t"}, trust_env=False)
            assert r.status_code == 200 and r.json()["working"] == []
            service.stdin.close()
            service.wait(timeout=15)
        finally:
            if service.poll() is None:
                service.kill()


async def test_a_launch_span_is_stored_with_its_id_and_exit_code_and_no_path_argv_or_environment(
    tmp_path,
):
    import json
    import sqlite3

    db = tmp_path / "traces.db"
    setup_tracing("groundly-sandbox", db)
    try:
        async with sandbox() as client:
            run = await start(
                client,
                "raise SystemExit(4)",
                env={"SECRET_NAME": "SECRET_VALUE"},
                read=[str(tmp_path / "SECRET_PATH")],
            )
            await finished(client, run)
    finally:
        shutdown_tracing()
    with sqlite3.connect(db) as conn:
        rows = conn.execute("select name, attributes from spans").fetchall()
    [attributes] = [json.loads(a) for name, a in rows if name == "sandbox"]
    assert attributes == {
        "groundly.sandbox_id": run.id,
        "groundly.count": 1,
        "groundly.exit_code": 4,
    }
    dump = repr(rows)
    for secret in ("SECRET", "SystemExit", str(tmp_path), run.folder):
        assert secret not in dump


async def test_a_childs_stderr_reaches_no_log(capfd, caplog):
    async with sandbox() as client:
        run = await start(client, "import sys; sys.stderr.write('AGENT' + 'TEXT'); print('ok')")
        assert await first_line(client, run) == "ok"
        await finished(client, run, len("ok\n"))
    out = capfd.readouterr()
    assert "AGENTTEXT" not in out.out + out.err + caplog.text
