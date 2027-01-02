"""Export on a real index with a map and questions, through the HTTP route."""

import asyncio
import contextlib
import dataclasses
import hashlib
import io
import json
import shutil
import sqlite3
import zipfile
from contextlib import asynccontextmanager

import httpx
import pytest
from groundly_rag.app import create_app as create_rag
from groundly_rag.embedder import HashEmbedder
from groundly_rag.reranker import OverlapReranker
from groundly_server.app import build_app
from groundly_server.infra.rag import HttpRag
from groundly_server.modules.grounding.application import BankTransfer
from groundly_server.modules.sharing import DATA_ENTRIES, PARTS, read_manifest
from groundly_server.settings import Settings
from groundly_telemetry import setup_tracing, shutdown_tracing

from tests.conftest import indexed, running, wait_job
from tests.integration.test_practice_http import ORIGIN, _course, _draw
from tests.worker import FixedWorker, no_agents

ROUTE = "/api/subjects/demo/export"
DATA = [name for part in PARTS for name in DATA_ENTRIES.get(part, ())]


async def _export(client, **params) -> dict[str, bytes]:
    r = await client.get(ROUTE, params=params)
    assert r.status_code == 200, r.text
    assert r.headers["content-type"] == "application/zip"
    assert r.headers["content-disposition"] == 'attachment; filename="demo.groundly"'
    assert int(r.headers["content-length"]) == len(r.content)
    with zipfile.ZipFile(io.BytesIO(r.content)) as bundle:
        return {name: bundle.read(name) for name in bundle.namelist()}


GONE = "this download is no longer there — share the course again"


async def _prepare(client, **body):
    return await client.post(ROUTE, json=body, headers=ORIGIN)


def _staged(tmp_path) -> list:
    return sorted((tmp_path / "home/transfers").iterdir())


async def test_an_export_is_a_zip_of_the_expected_entries(core, tmp_path):
    async with _course(core, tmp_path) as (_mcp, client, _topic, ids):
        entries = await _export(client)
        manifest = read_manifest(entries["bundle.json"])
        materials = [f"materials/{f.source}/{f.relative_path}" for f in manifest.files]
        assert list(entries) == ["bundle.json", *DATA, *materials] and materials
        assert manifest.questions == len(ids) and manifest.topics and manifest.passages
        assert _staged(tmp_path) == []


async def test_info_counts_what_the_bundle_holds_without_asking_rag(core, tmp_path, monkeypatch):
    async with _course(core, tmp_path) as (_mcp, client, *_):
        manifest = read_manifest((await _export(client))["bundle.json"])

        async def refused(*_args):
            raise AssertionError("info asked RAG")

        monkeypatch.setattr(HttpRag, "export_passages", refused)
        r = await client.get(f"{ROUTE}/info")
        assert r.status_code == 200, r.text
        info = r.json()
        assert info["file_name"] == "demo.groundly" and _staged(tmp_path) == []
        assert {p["name"]: p["count"] for p in info["parts"]} == {
            "materials": len(manifest.files),
            "index": manifest.passages,
            "map": manifest.topics,
            "questions": manifest.questions,
        }
        assert [p["size"] for p in info["parts"]] == [sum(f.size for f in manifest.files)] + [
            None
        ] * 3


async def test_a_second_export_has_the_same_data_entries(core, tmp_path):
    async with _course(core, tmp_path) as (_mcp, client, *_):
        first, second = await _export(client), await _export(client)
        for entries in (first, second):
            del entries["bundle.json"]
        assert first == second


async def test_an_export_leaves_subject_db_and_index_db_unchanged(core, tmp_path):
    async with _course(core, tmp_path) as (_mcp, client, *_):
        subject = tmp_path / "home/subjects/demo"
        databases = [subject / "subject.db", subject / "representations/default/index.db"]

        def digests():
            for path in databases:
                with contextlib.closing(sqlite3.connect(path)) as db:
                    db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            return [hashlib.sha256(path.read_bytes()).hexdigest() for path in databases]

        before = digests()
        await _export(client)
        assert digests() == before


async def test_export_never_reads_progress_db(core, tmp_path):
    async with _course(core, tmp_path) as (_mcp, client, *_):
        progress = tmp_path / "home/subjects/demo/progress.db"
        assert not progress.exists()
        progress.mkdir()  # opening it as a database would fail
        entries = await _export(client)
        assert not any(b"progress.db" in name.encode() for name in entries)
        assert not any(b"progress.db" in content for content in entries.values())


@pytest.mark.parametrize("failing", ["http.response.start", "http.response.body"])
async def test_an_export_closes_its_staging_when_the_reply_ends_or_fails(core, tmp_path, failing):
    app, client = core
    async with _course(core, tmp_path):
        seen: list[str] = []
        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "GET",
            "scheme": "http",
            "path": ROUTE,
            "raw_path": ROUTE.encode(),
            "query_string": b"",
            "root_path": "",
            "headers": [(b"host", b"127.0.0.1:8765")],
            "client": ("127.0.0.1", 50000),
            "server": ("127.0.0.1", 8765),
        }

        async def receive():
            await asyncio.sleep(3600)

        async def send(message):
            seen.append(message["type"])
            if message["type"] == failing:
                assert _staged(tmp_path), "the bundle is staged while the reply is sent"
                raise OSError("the client is gone")

        with pytest.raises(BaseException):  # noqa: B017 - however the reply fails
            await app(scope, receive, send)
        assert failing in seen
        assert _staged(tmp_path) == []
        assert (await client.get("/api/status")).status_code == 200


async def test_parts_index_map_holds_no_materials_and_no_questions(core, tmp_path):
    async with _course(core, tmp_path) as (_mcp, client, *_):
        entries = await _export(client, parts="index,map")
        assert list(entries) == ["bundle.json", *DATA[:4]]


async def test_a_malformed_parts_is_422_an_unknown_subject_404_a_busy_one_409(core, tmp_path):
    _app, client = core
    async with _course(core, tmp_path):
        for route in (ROUTE, f"{ROUTE}/info"):
            r = await client.get(route, params={"parts": "questions"})
            assert r.status_code == 422 and "rests on map" in r.json()["detail"]
            r = await client.get(route.replace("demo", "nope"))
            assert r.status_code == 404
        job = await client.post("/api/subjects/demo/index", json={})
        r = await client.get(ROUTE)
        assert r.status_code == 409 and str(job.json()["id"]) in r.json()["detail"]


async def test_an_export_without_an_index_is_409(core, tmp_path):
    _app, client = core
    folder = tmp_path / "empty"
    folder.mkdir()
    await indexed(client, "bare", path=str(folder))
    r = await client.get("/api/subjects/bare/export")
    assert r.status_code == 409, r.text
    assert not list((tmp_path / "home/transfers").iterdir())


async def test_an_export_traces_counts_sizes_and_the_outcome_only(core, tmp_path):
    db = tmp_path / "traces.db"
    async with _course(core, tmp_path) as (_mcp, client, *_):
        setup_tracing("groundly-server", db)
        try:
            entries = await _export(client)
        finally:
            shutdown_tracing()
    manifest = read_manifest(entries["bundle.json"])
    with contextlib.closing(sqlite3.connect(db)) as traces:
        spans = traces.execute("select name, attributes from spans").fetchall()
    [recorded] = [json.loads(a) for name, a in spans if name == "ExportBundle"]
    assert recorded["groundly.outcome"] == "succeeded"
    assert recorded["groundly.count"] == len(manifest.files)
    assert recorded["groundly.chunks"] == manifest.passages
    assert recorded["groundly.bytes"] > 0
    assert manifest.files[0].relative_path not in repr(spans)


async def test_a_passage_of_an_ignored_file_travels_with_the_map(core, tmp_path):
    async with _course(core, tmp_path) as (_mcp, client, *_):
        folder = tmp_path / "corpus"
        (folder / "notes.md").write_text("# Notes\n\nOne kept line about semaphores.\n")
        (folder / ".groundly").mkdir()
        (folder / ".groundly/ignore").write_text("Lectures/\n")
        job = await indexed(client, "demo")
        assert job["state"] == "succeeded", job
        entries = await _export(client)
        manifest = read_manifest(entries["bundle.json"])
        assert [f.relative_path for f in manifest.files] == ["notes.md"]
        assert b"Lectures/" not in entries["index/passages.jsonl"]
        assert b"Lectures/" in entries["map/evidence.jsonl"]
        assert not any("Lectures" in name for name in entries)

        bundle = tmp_path / "demo.groundly"
        bundle.write_bytes((await client.get(ROUTE)).content)
        r = await client.post("/api/import", json={"path": str(bundle), "name": "copy"})
        assert r.status_code == 202, r.text
        assert (await wait_job(client, r.json()["id"]))["state"] == "succeeded"
        tree = (await client.get("/api/subjects/copy/tree")).json()

    [source, *_] = tree["topics"][0]["sources"]
    assert (source["state"], source["uri"]) == ("removed", None)
    assert source["text"]


async def test_a_prepared_bundle_is_sent_once_and_imports(core, tmp_path):
    async with _course(core, tmp_path) as (_mcp, client, *_):
        r = await _prepare(client)
        assert r.status_code == 200, r.text
        prepared = r.json()
        route = f"/api/exports/{prepared['id']}"
        got = await client.get(route)
        assert got.status_code == 200, got.text
        assert got.headers["content-type"] == "application/zip"
        assert got.headers["content-disposition"] == 'attachment; filename="demo.groundly"'
        assert (prepared["file_name"], prepared["size"]) == ("demo.groundly", len(got.content))
        assert _staged(tmp_path) == []
        again = await client.get(route)
        assert (again.status_code, again.json()["detail"]) == (404, GONE)

        bundle = tmp_path / "demo.groundly"
        bundle.write_bytes(got.content)
        r = await client.post("/api/import", json={"path": str(bundle), "name": "copy"})
        assert r.status_code == 202, r.text
        assert (await wait_job(client, r.json()["id"]))["state"] == "succeeded"


async def test_the_id_of_a_prepared_bundle_cannot_be_guessed(core, tmp_path):
    async with _course(core, tmp_path) as (_mcp, client, *_):
        ids = [(await _prepare(client)).json()["id"] for _ in range(2)]
        assert ids[0] != ids[1]
        assert all(len(i) >= 43 for i in ids)


async def _download(client, **body) -> dict[str, bytes]:
    r = await _prepare(client, **body)
    assert r.status_code == 200, r.text
    got = await client.get(f"/api/exports/{r.json()['id']}")
    assert got.status_code == 200, got.text
    with zipfile.ZipFile(io.BytesIO(got.content)) as bundle:
        return {name: bundle.read(name) for name in bundle.namelist()}


async def test_a_prepared_bundle_never_holds_test_history(core, tmp_path):
    async with _course(core, tmp_path) as (_mcp, client, topic_id, ids):
        drawn = await _draw(client, topic=topic_id, n=5)
        attempt = {
            "token": "tab",
            "bank": drawn["bank"],
            "topic_id": topic_id,
            "answers": [{"question_id": ids[2], "text": "my private answer"}],
        }
        r = await client.post("/api/subjects/demo/attempts", json=attempt, headers=ORIGIN)
        assert r.status_code == 200, r.text
        entries = await _download(client)
        assert entries and not any("progress" in name for name in entries)
        for content in entries.values():
            assert b"my private answer" not in content and b"progress.db" not in content


async def test_a_prepared_bundle_of_some_parts(core, tmp_path):
    async with _course(core, tmp_path) as (_mcp, client, *_):
        entries = await _download(client, parts="index,map,questions")
        assert list(entries) == ["bundle.json", *DATA]


async def test_a_refused_preparation_names_its_cause_and_leaves_nothing(core, tmp_path):
    async with _course(core, tmp_path) as (_mcp, client, *_):
        shutil.rmtree(tmp_path / "corpus/Lectures")
        r = await _prepare(client)
        assert r.status_code == 409, r.text
        assert "cannot be copied" in r.json()["detail"] and "Lectures/" in r.json()["detail"]
        assert _staged(tmp_path) == []


@asynccontextmanager
async def _started_core(tmp_path, rag_client):
    app = build_app(
        Settings(home=tmp_path / "home", port=8765), FixedWorker(rag_client), *no_agents()
    )
    async with (
        running(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url="http://127.0.0.1:8765"
        ) as client,
    ):
        yield app, client


async def test_a_prepared_bundle_does_not_survive_a_restart(tmp_path, cached_models):
    rag = create_rag(
        models=cached_models,
        token="t",
        home=tmp_path / "home",
        embedder=HashEmbedder(),
        reranker=OverlapReranker(),
    )
    rag_client = httpx.AsyncClient(
        transport=httpx.ASGITransport(rag),
        base_url="http://rag",
        headers={"Authorization": "Bearer t"},
    )
    async with (
        _started_core(tmp_path, rag_client) as first,
        _course(first, tmp_path) as (_mcp, client, *_),
    ):
        prepared = (await _prepare(client)).json()
    assert _staged(tmp_path), "left for the next start"
    async with _started_core(tmp_path, rag_client) as (_app, client):
        r = await client.get(f"/api/exports/{prepared['id']}")
        assert (r.status_code, r.json()["detail"]) == (404, GONE)
        assert not list((tmp_path / "home/transfers").glob("export-*"))


async def test_the_id_of_a_prepared_bundle_reaches_no_trace(core, tmp_path):
    db = tmp_path / "traces.db"
    async with _course(core, tmp_path) as (_mcp, client, *_):
        setup_tracing("groundly-server", db)
        try:
            prepared = (await _prepare(client)).json()
            assert (await client.get(f"/api/exports/{prepared['id']}")).status_code == 200
        finally:
            shutdown_tracing()
    with contextlib.closing(sqlite3.connect(db)) as traces:
        spans = traces.execute("select * from spans").fetchall()
    assert "PrepareExport" in repr(spans) and "TakeExport" in repr(spans)
    assert prepared["id"] not in repr(spans)


async def test_both_counts_are_in_the_headers_and_in_a_prepared_bundle(core, tmp_path, monkeypatch):
    async with _course(core, tmp_path) as (_mcp, client, *_):

        async def counted():
            r = await client.get(ROUTE)
            assert r.status_code == 200, r.text
            prepared = (await _prepare(client)).json()
            headers = (r.headers["x-groundly-marked"], r.headers["x-groundly-unread"])
            return headers, (prepared["marked"], prepared["unread"])

        assert await counted() == (("0", "0"), (0, 0))

        dump = BankTransfer.dump

        async def with_counts(*args, **kwargs):
            return dataclasses.replace(await dump(*args, **kwargs), marked=2, unread=3)

        monkeypatch.setattr(BankTransfer, "dump", with_counts)
        assert await counted() == (("2", "3"), (2, 3))
