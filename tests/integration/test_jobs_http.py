"""Indexing over HTTP runs as a job: the request enqueues, the job does the work."""

import asyncio

import httpx
import pytest
from groundly_rag.app import create_app as create_rag
from groundly_rag.embedder import HashEmbedder
from groundly_rag.reranker import OverlapReranker
from groundly_server.app import build_app
from groundly_server.settings import Settings

from tests.conftest import running, wait_job
from tests.worker import FixedWorker

PAGE = {"Origin": "http://127.0.0.1:8765"}


def notes(tmp_path, name="notes"):
    folder = tmp_path / name
    folder.mkdir()
    (folder / "faults.md").write_text("# Faults\n\nA page fault occurs on a missing page.")
    (folder / "tlb.md").write_text("# TLB\n\nThe TLB caches page table entries.")
    return folder


class GatedRag(httpx.AsyncBaseTransport):
    """The RAG app, with every /index run held until `gate` is set."""

    def __init__(self, app, gate: asyncio.Event) -> None:
        self._inner = httpx.ASGITransport(app)
        self._gate = gate

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/index":
            await self._gate.wait()
        return await self._inner.handle_async_request(request)


@pytest.fixture
async def gated(tmp_path, cached_models):
    gate = asyncio.Event()
    rag_app = create_rag(
        models=cached_models,
        token="t",
        home=tmp_path / "home",
        embedder=HashEmbedder(),
        reranker=OverlapReranker(),
    )
    rag_client = httpx.AsyncClient(
        transport=GatedRag(rag_app, gate),
        base_url="http://rag",
        headers={"Authorization": "Bearer t"},
    )
    app = build_app(Settings(home=tmp_path / "home", port=8765), FixedWorker(rag_client))
    async with (
        running(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url="http://127.0.0.1:8765"
        ) as client,
    ):
        try:
            yield client, gate
        finally:
            gate.set()


async def until_state(client, job_id, state):
    for _ in range(500):
        job = (await client.get(f"/api/jobs/{job_id}")).json()
        if job["state"] == state:
            return job
        await asyncio.sleep(0.01)
    raise AssertionError(f"job {job_id} never became {state}: {job}")


async def test_index_returns_a_job_and_it_finishes(core, tmp_path):
    _app, client = core
    r = await client.post("/api/subjects/demo/index", json={"path": str(notes(tmp_path))})
    assert r.status_code == 202, r.text
    job = r.json()
    assert job["state"] in ("queued", "running") and job["linked"] == "notes"
    assert (job["kind"], job["subject"], job["sources"]) == ("index", "demo", ["notes"])
    done = await wait_job(client, job["id"])
    assert done["state"] == "succeeded" and done["finished_at"] is not None
    assert sorted((i["relative_path"], i["status"]) for i in done["items"]) == [
        ("faults.md", "indexed"),
        ("tlb.md", "indexed"),
    ]
    listed = (await client.get("/api/jobs")).json()["jobs"]
    assert [j["id"] for j in listed] == [job["id"]] and "items" not in listed[0]

    r = await client.post("/api/subjects/demo/index", json={})
    assert r.status_code == 202 and r.json()["linked"] is None and r.json()["sources"] is None
    again = await wait_job(client, r.json()["id"])
    assert {i["status"] for i in again["items"]} == {"unchanged"}


async def test_concurrent_index_requests_make_one_running_and_one_queued(gated, tmp_path):
    client, gate = gated
    folder = str(notes(tmp_path))
    first = await client.post("/api/subjects/demo/index", json={"path": folder}, headers=PAGE)
    assert first.status_code == 202, first.text
    await until_state(client, first.json()["id"], "running")
    second = await client.post("/api/subjects/demo/index", json={"path": folder})
    assert second.status_code == 202 and second.json()["state"] == "queued"
    third = await client.post("/api/subjects/demo/index", json={}, headers=PAGE)
    assert third.json()["id"] == second.json()["id"] and third.json()["sources"] is None
    states = {j["id"]: j["state"] for j in (await client.get("/api/jobs")).json()["jobs"]}
    assert states == {first.json()["id"]: "running", second.json()["id"]: "queued"}
    gate.set()
    for r in (first, second):
        assert (await wait_job(client, r.json()["id"]))["state"] == "succeeded"


async def test_remove_is_refused_while_a_job_runs(gated, tmp_path):
    client, gate = gated
    r = await client.post("/api/subjects/demo/index", json={"path": str(notes(tmp_path))})
    job_id = r.json()["id"]
    await until_state(client, job_id, "running")
    r = await client.post("/api/subjects/demo/remove", json={})
    assert r.status_code == 409
    assert r.json()["detail"] == (
        f"demo has job {job_id} running — wait for it or run `groundly jobs cancel {job_id}`"
    )
    assert (tmp_path / "home/subjects/demo/manifest.json").is_file()
    gate.set()
    await wait_job(client, job_id)
    r = await client.post("/api/subjects/demo/remove", json={})
    assert r.status_code == 200 and not (tmp_path / "home/subjects/demo").exists()


async def test_cancel_and_retry_over_http(gated, tmp_path):
    client, gate = gated
    folder = str(notes(tmp_path))
    running_id = (await client.post("/api/subjects/demo/index", json={"path": folder})).json()["id"]
    await until_state(client, running_id, "running")
    queued_id = (await client.post("/api/subjects/demo/index", json={})).json()["id"]
    r = await client.post(f"/api/jobs/{queued_id}/cancel", json={})
    assert r.status_code == 200 and r.json()["state"] == "cancelled"
    r = await client.post(f"/api/jobs/{running_id}/retry", json={})
    assert r.status_code == 409 and "only failed, interrupted or cancelled" in r.json()["detail"]
    retry = await client.post(f"/api/jobs/{queued_id}/retry", json={})
    assert retry.status_code == 200 and retry.json()["retry_of"] == queued_id
    gate.set()
    assert (await wait_job(client, running_id))["state"] == "succeeded"
    assert (await wait_job(client, retry.json()["id"]))["state"] == "succeeded"
    missing = [await client.get("/api/jobs/99")]
    missing += [
        await client.post(f"/api/jobs/99/{action}", json={}) for action in ("cancel", "retry")
    ]
    for r in missing:
        assert r.status_code == 404 and r.json()["detail"] == "job 99 does not exist"


async def test_index_refusals_come_before_any_job(core, tmp_path):
    _app, client = core
    r = await client.post("/api/subjects/demo/index", json={})
    assert r.status_code == 404 and "no subject named demo" in r.json()["detail"]
    r = await client.post("/api/subjects/demo/index", json={"name": "labs"})
    assert r.status_code == 422 and "pass the folder" in r.json()["detail"]
    r = await client.post("/api/subjects/demo/index", json={"path": "notes"})
    assert r.status_code == 422 and "not an absolute path" in r.json()["detail"]
    assert (await client.get("/api/jobs")).json()["jobs"] == []
    assert not (tmp_path / "home/subjects/demo").exists()
