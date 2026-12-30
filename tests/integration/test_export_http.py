"""Export on a real index with a map and questions, through the HTTP route."""

import asyncio
import contextlib
import hashlib
import io
import json
import sqlite3
import zipfile

import pytest
from groundly_server.infra.rag import HttpRag
from groundly_server.modules.sharing import DATA_ENTRIES, PARTS, read_manifest
from groundly_telemetry import setup_tracing, shutdown_tracing

from tests.conftest import indexed, wait_job
from tests.integration.test_practice_http import _course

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
