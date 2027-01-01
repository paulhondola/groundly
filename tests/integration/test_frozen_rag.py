"""A cancelled job ends when the real RAG process is suspended, and Core stops that process."""

import asyncio
import contextlib
import signal
from pathlib import Path
from typing import Self

import httpx
import psutil
import pytest
from groundly_server.app import build_app
from groundly_server.infra import supervisor as supervisor_module
from groundly_server.infra.rag import HttpRag, rag_supervisor
from groundly_server.modules.indexing import application as indexing
from groundly_server.modules.sharing import application as sharing
from groundly_server.settings import Settings

from tests.conftest import running, wait_job
from tests.server import bundles
from tests.worker import no_agents

pytestmark = [
    pytest.mark.slow,
    pytest.mark.skipif(not hasattr(signal, "SIGSTOP"), reason="no way to suspend a process"),
]

STUB_WORKER = Path(__file__).parents[1] / "rag" / "stub_worker.py"
CANCELLED_SECONDS = 1.0
STOP_SECONDS = 0.5
LEEWAY_SECONDS = 5.0
QUERY = "note"


class Rig:
    """Core in this process with its real RAG service, which a test can suspend."""

    def __init__(self, tmp_path: Path, monkeypatch) -> None:
        self.home = tmp_path / "home"
        self.tmp = tmp_path
        self.monkeypatch = monkeypatch
        settings = Settings(home=self.home, port=8765)
        self.supervisor = rag_supervisor(settings)
        self.app = build_app(settings, self.supervisor, *no_agents())
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(self.app), base_url="http://127.0.0.1:8765"
        )
        self.frozen: list[psutil.Process] = []
        self._lifespan = running(self.app)
        self._ended = False

    async def __aenter__(self) -> Self:
        await self._lifespan.__aenter__()
        return self

    async def __aexit__(self, *exc: object) -> None:
        for process in self.frozen:
            with contextlib.suppress(psutil.NoSuchProcess):
                process.resume()
        try:
            await self.end()
        finally:
            await self.supervisor.shutdown()
            await self.client.aclose()

    async def end(self) -> None:
        """End the app's lifespan, once."""
        if not self._ended:
            self._ended = True
            await self._lifespan.__aexit__(None, None, None)

    def freeze(self) -> psutil.Process:
        pid = self.supervisor.state.pid
        assert pid is not None, "RAG isn't running"
        process = psutil.Process(pid)
        process.suspend()  # SIGSTOP
        self.frozen.append(process)
        return process

    def pause_request(self, path: str, *, after: bool = False, timeout: float | None = None):
        """Suspend RAG at the next request to `path`, and hold that request until `go` is set.
        `after` lets RAG answer it first. `timeout` replaces the request's 60 s.
        Returns `(reached, go)`."""
        reached, go = asyncio.Event(), asyncio.Event()
        real = HttpRag._request
        rig = self

        async def request(self, work, method, at, body, limit):
            if at != path or reached.is_set():
                return await real(self, work, method, at, body, limit)
            if after:
                response = await real(self, work, method, at, body, limit)
            rig.freeze()
            reached.set()
            await go.wait()
            if after:
                return response
            if timeout is not None and limit == 60:
                limit = timeout
            return await real(self, work, method, at, body, limit)

        self.monkeypatch.setattr(HttpRag, "_request", request)
        return reached, go

    def note_staging_removal(self) -> dict[str, bool]:
        """By folder removed by the import job, whether the frozen RAG still existed then."""
        seen: dict[str, bool] = {}
        real = sharing._remove

        def remove(folder: Path) -> None:
            seen[folder.name] = any(p.is_running() for p in self.frozen)
            real(folder)

        self.monkeypatch.setattr(sharing, "_remove", remove)
        return seen

    def course(self, name: str, *files: str) -> Path:
        folder = self.tmp / name
        folder.mkdir(exist_ok=True)
        for file in files:
            (folder / file).write_text(f"{QUERY} {name} {file}\n")
        return folder

    async def post_index(self, subject: str, folder: Path | None = None) -> int:
        body = {} if folder is None else {"path": str(folder)}
        r = await self.client.post(f"/api/subjects/{subject}/index", json=body)
        assert r.status_code == 202, r.text
        return r.json()["id"]

    async def index(self, subject: str, folder: Path | None = None) -> dict:
        job = await wait_job(self.client, await self.post_index(subject, folder), 120)
        assert job["state"] == "succeeded", job
        return job

    async def post_import(self, bundle: Path) -> int:
        r = await self.client.post("/api/import", json={"path": str(bundle)})
        assert r.status_code == 202, r.text
        return r.json()["id"]

    async def job(self, job_id: int) -> dict:
        return (await self.client.get(f"/api/jobs/{job_id}")).json()

    async def cancel(self, job_id: int) -> None:
        r = await self.client.post(f"/api/jobs/{job_id}/cancel", json={})
        assert r.status_code == 200, r.text

    async def first_item(self, job_id: int) -> None:
        async with asyncio.timeout(60):
            while not (job := await self.job(job_id))["items"]:
                assert job["state"] in ("queued", "running"), job
                await asyncio.sleep(0.02)

    async def building(self, job_id: int) -> None:
        """Until the import's index build is under way in RAG."""
        async with asyncio.timeout(60):
            while not list(self.home.glob("staging/op-*/passages.db")):
                job = await self.job(job_id)
                assert job["state"] in ("queued", "running"), f"ended before the build: {job}"
                await asyncio.sleep(0.005)

    async def search(self, subject: str) -> dict:
        r = await self.client.get(
            f"/api/subjects/{subject}/search", params={"q": QUERY, "k": 50}, timeout=60
        )
        assert r.status_code == 200, r.text
        return r.json()

    async def found(self, subject: str) -> tuple[set[str], int]:
        """The files a search cites, and how many it says are waiting."""
        result = await self.search(subject)
        return {h["uri"].split("/", 4)[4].split("#")[0] for h in result["hits"]}, result["waiting"]

    def nothing_left_of_imports(self) -> None:
        assert not list(self.home.glob("transfers/import-*"))
        assert not (self.home / "subjects" / "apd").exists()


@pytest.fixture
async def rig(tmp_path, monkeypatch):
    monkeypatch.setenv("GROUNDLY_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("GROUNDLY_RAG_EMBEDDER", "hash")
    monkeypatch.setenv("GROUNDLY_RAG_EXTRACTOR", str(STUB_WORKER))
    monkeypatch.setattr(sharing, "_CANCELLED_SECONDS", CANCELLED_SECONDS)
    monkeypatch.setattr(indexing, "_SILENT_SECONDS", 2.0)
    monkeypatch.setattr(indexing, "_ASK_AGAIN_SECONDS", 0.1)
    monkeypatch.setattr(indexing, "_LAST_CHANCE_SECONDS", 1.0)
    monkeypatch.setattr(supervisor_module, "_STOP_TIMEOUT", STOP_SECONDS)
    async with Rig(tmp_path, monkeypatch) as rig:
        yield rig


@pytest.fixture
def long_bundle(tmp_path, monkeypatch) -> Path:
    """A bundle whose index build takes seconds."""
    texts = bundles.TEXTS + tuple(f"generated passage number {n}" for n in range(3000))
    monkeypatch.setattr(bundles, "TEXTS", texts)
    monkeypatch.setattr(bundles, "PAGES", len(texts))
    return bundles.sound_bundle(tmp_path)


def _cancelled(job: dict) -> None:
    assert (job["state"], job["error"]) == ("cancelled", None), job


async def test_a_cancel_ends_an_import_whose_build_is_frozen(rig, long_bundle):
    await rig.index("demo", rig.course("demo", "a.txt", "b.txt"))
    before = (await rig.search("demo"))["hits"]
    assert before
    removed = rig.note_staging_removal()
    job_id = await rig.post_import(long_bundle)
    await rig.building(job_id)
    frozen = rig.freeze()

    loop = asyncio.get_running_loop()
    asked = loop.time()
    await rig.cancel(job_id)
    _cancelled(await wait_job(rig.client, job_id, 30))
    assert loop.time() - asked < CANCELLED_SECONDS + STOP_SECONDS + LEEWAY_SECONDS
    assert not frozen.is_running()
    assert [(n.split("-")[0], alive) for n, alive in removed.items()] == [("import", False)]
    rig.nothing_left_of_imports()
    assert (await rig.search("demo"))["hits"] == before

    again = await wait_job(rig.client, await rig.post_import(long_bundle), 120)
    assert again["state"] == "succeeded", again
    assert rig.supervisor.state.pid not in (None, frozen.pid)
    assert not list(rig.home.glob("staging/op-*"))


async def test_a_healthy_build_that_is_cancelled_keeps_its_process(rig, long_bundle, monkeypatch):
    monkeypatch.setattr(sharing, "_CANCELLED_SECONDS", 30.0)
    job_id = await rig.post_import(long_bundle)
    await rig.building(job_id)
    pid = rig.supervisor.state.pid
    await rig.cancel(job_id)
    _cancelled(await wait_job(rig.client, job_id, 30))
    assert rig.supervisor.state.pid == pid
    assert not list(rig.home.glob("staging/op-*"))
    rig.nothing_left_of_imports()


@pytest.mark.parametrize("own_time", [False, True], ids=["limit", "own time"])
async def test_a_cancel_ends_an_import_whose_lookup_is_frozen(rig, monkeypatch, own_time):
    if own_time:
        monkeypatch.setattr(sharing, "_CANCELLED_SECONDS", 30.0)
    removed = rig.note_staging_removal()
    reached, go = rig.pause_request("/citations", timeout=1 if own_time else None)
    job_id = await rig.post_import(bundles.sound_bundle(rig.tmp))
    async with asyncio.timeout(60):
        await reached.wait()
    await rig.cancel(job_id)
    go.set()

    _cancelled(await wait_job(rig.client, job_id, 30))
    assert not rig.frozen[0].is_running()
    assert [(n.split("-")[0], alive) for n, alive in removed.items()] == [("import", False)]
    rig.nothing_left_of_imports()


FOUR = tuple(f"slowpages-{n}.txt" for n in range(4))


async def test_a_cancel_ends_an_index_job_and_the_next_one_finishes_it(rig):
    job_id = await rig.post_index("demo", rig.course("demo", *FOUR))
    await rig.first_item(job_id)
    frozen = rig.freeze()
    await rig.cancel(job_id)

    job = await wait_job(rig.client, job_id, 30)
    _cancelled(job)
    assert not frozen.is_running()
    committed = {i["relative_path"] for i in job["items"] if i["status"] == "indexed"}
    assert committed and committed < set(FOUR), job["items"]
    assert await rig.found("demo") == (committed, len(FOUR) - len(committed))

    again = await rig.index("demo")
    read = {status: set() for status in ("indexed", "unchanged")}
    for item in again["items"]:
        read[item["status"]].add(item["relative_path"])
    assert read == {"indexed": set(FOUR) - committed, "unchanged": committed}
    assert rig.supervisor.state.pid not in (None, frozen.pid)
    assert await rig.found("demo") == (set(FOUR), 0)


@pytest.mark.parametrize(
    ("path", "after", "own_time"),
    [
        ("/indexed", False, False),
        ("/indexed", False, True),
        ("/models/install", False, False),
        ("/indexed", True, False),
    ],
    ids=["indexed, silence", "indexed, own time", "prepare", "after indexed"],
)
async def test_a_cancel_before_the_first_file_ends_the_job(rig, monkeypatch, path, after, own_time):
    if own_time:
        monkeypatch.setattr(indexing, "_SILENT_SECONDS", 30.0)
    await rig.index("other", rig.course("other", "a.txt"))  # starts RAG
    reached, go = rig.pause_request(path, after=after, timeout=1 if own_time else None)
    job_id = await rig.post_index("demo", rig.course("demo", "a.txt", "b.txt"))
    async with asyncio.timeout(60):
        await reached.wait()
    if path == "/models/install":
        # A cancel ends the wait for the models, so the request is sent to RAG first.
        go.set()
        async with asyncio.timeout(10):
            while "installing models" not in rig.supervisor._uses.values():
                await asyncio.sleep(0.01)
    await rig.cancel(job_id)
    go.set()

    job = await wait_job(rig.client, job_id, 30)
    _cancelled(job)
    assert job["items"] == []
    assert not rig.frozen[0].is_running()


async def test_a_cancel_in_a_frozen_cleanup_ends_the_job_as_finished(rig):
    reached, go = rig.pause_request("/cache/prune")
    files = tuple(f"{n}.txt" for n in range(3))
    job_id = await rig.post_index("demo", rig.course("demo", *files))
    async with asyncio.timeout(60):
        await reached.wait()
    await rig.cancel(job_id)
    go.set()

    job = await wait_job(rig.client, job_id, 30)
    assert (job["state"], job["error"]) == ("succeeded", None), job
    assert job["cache_warnings"] == ["prune_failed"]
    assert {i["relative_path"]: i["status"] for i in job["items"]} == dict.fromkeys(
        files, "indexed"
    )
    assert not rig.frozen[0].is_running()


async def test_a_search_fails_by_name_and_the_next_one_works(rig):
    job_id = await rig.post_index("demo", rig.course("demo", *FOUR))
    await rig.first_item(job_id)
    frozen = rig.freeze()
    search = asyncio.create_task(
        rig.client.get("/api/subjects/demo/search", params={"q": QUERY}, timeout=60)
    )
    async with asyncio.timeout(10):
        while "a search" not in rig.supervisor._uses.values():
            await asyncio.sleep(0.01)
    await rig.cancel(job_id)

    r = await search
    assert r.status_code != 200 and "stopped unexpectedly (SIGKILL)" in r.text, r.text
    _cancelled(await wait_job(rig.client, job_id, 30))
    assert not frozen.is_running()
    rag = (await rig.client.get("/api/status")).json()["rag"]
    assert (rag["state"], rag["ended"], rag["cause"]) == (
        "stopped",
        "failed",
        "did not stop in time",
    )
    assert (await rig.search("demo"))["hits"]


async def test_core_that_stops_during_the_stop_leaves_no_rag(rig, long_bundle, monkeypatch):
    monkeypatch.setattr(supervisor_module, "_STOP_TIMEOUT", 3.0)
    job_id = await rig.post_import(long_bundle)
    await rig.building(job_id)
    frozen = rig.freeze()
    await rig.cancel(job_id)
    async with asyncio.timeout(30):
        while rig.supervisor.state.state != "stopped":
            await asyncio.sleep(0.01)
    assert frozen.is_running()

    await rig.end()
    assert frozen.is_running(), "the stop was over before Core stopped: nothing was proved"
    await rig.supervisor.shutdown()  # as `groundly_server.__main__` does after the app
    assert not frozen.is_running()
