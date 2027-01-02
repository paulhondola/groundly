"""Import on a real index: a subject exported over HTTP comes back through the import routes."""

import asyncio
import contextlib
import dataclasses
import hashlib
import json
import shutil
import sqlite3
import threading
import zipfile
from contextlib import asynccontextmanager

import httpx
import pytest
from fastmcp import Client
from groundly_rag import transfer
from groundly_rag.app import create_app as create_rag
from groundly_rag.embedder import HashEmbedder
from groundly_rag.reranker import OverlapReranker
from groundly_server.app import build_app
from groundly_server.modules.sharing import Entry, manifest_bytes, read_manifest
from groundly_server.modules.sharing.adapters import ZipBundles
from groundly_server.settings import Settings

from tests.conftest import indexed, running, wait_job
from tests.ids import number, own_topic
from tests.integration.test_practice_http import ORIGIN, _course, _draw, _shown_questions
from tests.integration.test_topic_map import PDF
from tests.server.bundles import SHA, _evidence, sound_bundle
from tests.worker import FixedWorker, no_agents

QUERY = "circular wait deadlock"


async def _export(client, tmp_path, subject="demo", parts=None):
    params = {} if parts is None else {"parts": parts}
    r = await client.get(f"/api/subjects/{subject}/export", params=params)
    assert r.status_code == 200, r.text
    path = tmp_path / f"{subject}.groundly"
    path.write_bytes(r.content)
    return path


async def _post(client, path, **body):
    return await client.post("/api/import", json={"path": str(path), **body})


async def _imported(client, path, **body) -> dict:
    r = await _post(client, path, **body)
    assert r.status_code == 202, r.text
    assert r.json()["kind"] == "import"
    return await wait_job(client, r.json()["id"])


async def _hits(client, subject):
    r = await client.get(f"/api/subjects/{subject}/search", params={"q": QUERY})
    assert r.status_code == 200, r.text
    return [(h["uri"].split("/", 3)[3], h["text"], h["score"]) for h in r.json()["hits"]]


async def _tree(client, subject) -> dict:
    r = await client.get(f"/api/subjects/{subject}/tree")
    assert r.status_code == 200, r.text
    return r.json()


def _renamed(value, old: str, new: str):
    text = json.dumps(value).replace(f"groundly://{old}/", f"groundly://{new}/")
    return json.loads(text.replace(f'"subject": "{old}"', f'"subject": "{new}"'))


def _transfers(tmp_path) -> list:
    folder = tmp_path / "home/transfers"
    return sorted(folder.glob("import-*")) if folder.exists() else []


async def test_a_round_trip_keeps_search_the_map_and_the_bank_and_starts_without_history(
    core, tmp_path, monkeypatch
):
    app, _ = core
    async with _course(core, tmp_path) as (_mcp, client, topic_id, ids):
        drawn = await _draw(client, topic=topic_id)
        attempt = {
            "token": "tab-1",
            "bank": drawn["bank"],
            "topic_id": topic_id,
            "answers": [{"question_id": ids[0], "selected": [0]}],
        }
        made = await client.post("/api/subjects/demo/attempts", json=attempt, headers=ORIGIN)
        assert made.status_code == 200, made.text
        path = await _export(client, tmp_path)

        with monkeypatch.context() as patch:
            for model, method in ((HashEmbedder, "encode"), (OverlapReranker, "compute_score")):
                patch.setattr(model, method, lambda *a: pytest.fail("a model was used"))
            job = await _imported(client, path, name="copy")
        assert job["state"] == "succeeded", job
        assert [i["status"] for i in job["items"]] == ["indexed"]

        assert await _hits(client, "copy") == await _hits(client, "demo")
        (source, *_), tree = (await _hits(client, "copy"))[0], await _tree(client, "copy")
        assert tree == _renamed(await _tree(client, "demo"), "demo", "copy")
        cited = source.split("#")[0]
        opened = await client.get(f"/s/copy/materials/{cited}")
        assert opened.status_code == 200 and opened.content == PDF.read_bytes()

        async with Client(app.state.mcp) as mcp:
            read = {}
            for s in ("demo", "copy"):
                own = await own_topic(mcp, s)
                found = await mcp.call_tool("topic", {"subject": s, "topic_id": own})
                # Each course tags its own IDs; the numbers are the same.
                reply = found.structured_content
                questions = [q | {"id": number(q["id"])} for q in reply["questions"]]
                read[s] = reply | {"id": number(own), "questions": questions}
        assert read["copy"] == _renamed(read["demo"], "demo", "copy")

        assert not (tmp_path / "home/subjects/copy/progress.db").exists()
        r = await client.get("/api/subjects/copy/test", params={"topic": topic_id})
        again = r.json()
        assert sorted(q["id"] for q in again["questions"]) == sorted(ids)
        taken = await client.post(
            "/api/subjects/copy/attempts",
            json={**attempt, "token": "tab-2", "bank": again["bank"]},
            headers=ORIGIN,
        )
        assert taken.status_code == 200, taken.text
        assert len((await client.get("/api/subjects/copy/attempts")).json()["attempts"]) == 1
        assert _transfers(tmp_path) == []


async def test_an_unmapped_subject_round_trips_with_the_default_parts(core, tmp_path):
    _app, client = core
    folder = tmp_path / "corpus"
    folder.mkdir()
    shutil.copy(PDF, folder / PDF.name)
    await indexed(client, "demo", path=str(folder))
    job = await _imported(client, await _export(client, tmp_path), name="copy")
    assert job["state"] == "succeeded", job
    assert await _hits(client, "copy") == await _hits(client, "demo")
    assert (await _tree(client, "copy"))["topics"] == []


async def test_index_and_map_only_imports_with_unavailable_sources_and_an_empty_bank(
    core, tmp_path
):
    app, _ = core
    async with _course(core, tmp_path) as (_mcp, client, *_):
        path = await _export(client, tmp_path, parts="index,map")
        job = await _imported(client, path, name="copy")
        assert job["state"] == "succeeded", job
        assert await _hits(client, "copy") == await _hits(client, "demo")
        (listed,) = [
            s for s in (await client.get("/api/subjects")).json()["subjects"] if s["name"] == "copy"
        ]
        assert [s["available"] for s in listed["sources"]] == [False]
        assert not (tmp_path / "home/subjects/copy/materials").exists()
        tree = await _tree(client, "copy")
        topic = tree["topics"][0]
        async with Client(app.state.mcp) as mcp:
            stored = await mcp.call_tool(
                "submit_tree",
                {
                    "subject": "copy",
                    "tree": [{"title": topic["title"], "summary": topic["summary"]}],
                },
            )
            assert stored.structured_content["topics"], stored
            new_id = stored.structured_content["topics"][0]["id"]
            read = await mcp.call_tool("topic", {"subject": "copy", "topic_id": new_id})
        assert read.structured_content["questions"] == []


async def test_materials_only_imports_copies_and_then_indexes(core, tmp_path):
    async with _course(core, tmp_path) as (_mcp, client, *_):
        path = await _export(client, tmp_path, parts="materials")
        job = await _imported(client, path, name="copy")
        assert job["state"] == "succeeded", job
        assert [i["status"] for i in job["items"]] == ["skipped"]
        done = await indexed(client, "copy")
        assert done["state"] == "succeeded", done
        assert [(t, s) for _, t, s in await _hits(client, "copy")] == [
            (t, s) for _, t, s in await _hits(client, "demo")
        ]


async def test_a_bundle_of_9a_imports_with_its_confirmations(core, tmp_path, monkeypatch):
    """A confirmation as an export wrote it before citations had handles of their own."""
    _app, client = core

    def confirmed(position: int) -> dict:
        row = _evidence(position)
        if position == 1:
            confirmation = {"sha256": SHA, "page": 2, "handle": row["handle"]}
            row |= {"sha256": "1" * 64, "page": 1, "confirmation": confirmation}
        return row

    monkeypatch.setattr("tests.server.bundles._evidence", confirmed)
    job = await _imported(client, sound_bundle(tmp_path))
    assert job["state"] == "succeeded", job
    (topic,) = (await _tree(client, "apd"))["topics"]
    (source,) = topic["subtopics"][0]["sources"]
    assert (source["state"], source["page"]) == ("current", 2)


async def test_new_ids_start_above_the_highest_ever_given(core, tmp_path):
    app, _ = core
    async with _course(core, tmp_path) as (mcp, client, topic_id, ids):
        last = (await _shown_questions(mcp))[-1]
        removed = await mcp.call_tool(
            "remove_questions", {"subject": "demo", "question_ids": [last]}
        )
        assert not removed.is_error
        await _imported(client, await _export(client, tmp_path), name="copy")
        async with Client(app.state.mcp) as fresh:
            topic_id = await own_topic(fresh, "copy")
            read = (
                await fresh.call_tool("topic", {"subject": "copy", "topic_id": topic_id})
            ).structured_content
            passage = read["sources"][0]
            added = await fresh.call_tool(
                "submit_questions",
                {
                    "subject": "copy",
                    "topic_id": topic_id,
                    "questions": [
                        {
                            "kind": "open",
                            "stem": " ".join(passage["text"].split()[:12]) + " AGAIN",
                            "reference_answer": "a",
                            "handles": [passage["handle"]],
                        }
                    ],
                },
            )
        (accepted,) = added.structured_content["accepted"]
        assert number(accepted["id"]) > ids[-1]


async def test_an_existing_name_is_refused_and_as_imports_beside_it(core, tmp_path):
    async with _course(core, tmp_path) as (_mcp, client, *_):
        path = await _export(client, tmp_path)
        info = await client.post("/api/import/info", json={"path": str(path)})
        assert info.status_code == 200, info.text
        assert (info.json()["exists"], info.json()["existing_questions"]) == (True, 3)
        r = await _post(client, path)
        assert r.status_code == 409
        assert "--as" in r.json()["detail"] and "--replace" in r.json()["detail"]
        assert (await _imported(client, path, name="copy"))["state"] == "succeeded"
        missing = await _post(client, tmp_path / "none.groundly")
        assert missing.status_code == 404
        (tmp_path / "bad.groundly").write_bytes(b"no")
        assert (await _post(client, tmp_path / "bad.groundly")).status_code == 422


def _bytes(folder) -> dict:
    return {p.relative_to(folder): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


async def test_a_failed_replacing_import_is_not_retried_over_the_subject(
    core, tmp_path, monkeypatch
):
    _app, client = core
    path = sound_bundle(tmp_path)
    assert (await _imported(client, path))["state"] == "succeeded"
    subject = tmp_path / "home/subjects/apd"
    before = _bytes(subject)

    def full(*args, **kwargs):
        raise OSError(28, "No space left on device")

    with monkeypatch.context() as patch:
        patch.setattr(ZipBundles, "extract", full)
        failed = await _imported(client, path, replace=True)
    assert failed["state"] == "failed", failed
    r = await client.post(f"/api/jobs/{failed['id']}/retry", json={})
    assert r.status_code == 409 and "--replace`" in r.json()["detail"]
    assert _bytes(subject) == before


async def test_a_subject_with_a_damaged_manifest_name_can_be_replaced(core, tmp_path):
    _app, client = core
    path = sound_bundle(tmp_path)
    assert (await _imported(client, path))["state"] == "succeeded"
    manifest = tmp_path / "home/subjects/apd/manifest.json"
    manifest.write_text(manifest.read_text().replace('"apd"', '"other"'))
    info = await client.post("/api/import/info", json={"path": str(path)})
    assert info.json()["exists"], info.text  # so the CLI asks
    refused = await _post(client, path)
    assert refused.status_code == 409 and refused.json()["detail"].startswith("apd already")
    assert (await _imported(client, path, replace=True))["state"] == "succeeded"
    assert json.loads(manifest.read_text())["name"] == "apd"


async def _attempt(client, token: str) -> None:
    """Draw from the whole subject and submit the first choice question."""
    drawn = await _draw(client)
    question = next(q for q in drawn["questions"] if q["kind"] == "single")
    r = await client.post(
        "/api/subjects/demo/attempts",
        json={
            "token": token,
            "bank": drawn["bank"],
            "answers": [{"question_id": question["id"], "selected": [0]}],
        },
        headers=ORIGIN,
    )
    assert r.status_code == 200, r.text


async def _attempts(client) -> list:
    r = await client.get("/api/subjects/demo/attempts")
    assert r.status_code == 200, r.text
    return r.json()["attempts"]


async def test_replace_replaces_and_drops_the_old_history(core, tmp_path):
    async with _course(core, tmp_path) as (_mcp, client, *_):
        before_hits, before_tree = await _hits(client, "demo"), await _tree(client, "demo")
        assert before_hits and before_tree["topics"]
        await _attempt(client, "old")
        assert len(await _attempts(client)) == 1
        progress = tmp_path / "home/subjects/demo/progress.db"
        assert progress.is_file()
        path = sound_bundle(tmp_path, subject="demo", title="Replaced")
        job = await _imported(client, path, replace=True)
        assert job["state"] == "succeeded", job
        assert not progress.exists()
        assert await _attempts(client) == []
        assert [t["title"] for t in (await _tree(client, "demo"))["topics"]] == ["Scheduling"]
        r = await client.get("/api/subjects/demo/search", params={"q": "deadlock circular wait"})
        assert "mutual exclusion" in r.json()["hits"][0]["text"]
        await _attempt(client, "new")
        assert len(await _attempts(client)) == 1
        assert not list((tmp_path / "home/transfers").glob("set-aside-*"))


async def test_a_test_drawn_before_the_replace_is_refused_at_check_and_submit(core, tmp_path):
    async with _course(core, tmp_path) as (_mcp, client, topic_id, ids):
        path = await _export(client, tmp_path)
        drawn = await _draw(client, topic=topic_id)
        assert (await _imported(client, path, replace=True))["state"] == "succeeded"
        checked = await client.post(
            f"/api/subjects/demo/questions/{ids[0]}/check",
            json={"bank": drawn["bank"], "selected": [0]},
            headers=ORIGIN,
        )
        sent = await client.post(
            "/api/subjects/demo/attempts",
            json={
                "token": "t",
                "bank": drawn["bank"],
                "answers": [{"question_id": ids[0], "selected": [0]}],
            },
            headers=ORIGIN,
        )
        assert (checked.status_code, sent.status_code) == (409, 409)


@asynccontextmanager
async def _held_build(monkeypatch):
    """The index build waits, in its own thread, until released."""
    started, release = asyncio.Event(), threading.Event()
    loop = asyncio.get_running_loop()
    validate = transfer.validate

    def held(folder, files):
        loop.call_soon_threadsafe(started.set)
        release.wait(30)
        return validate(folder, files)

    with monkeypatch.context() as patch:
        patch.setattr(transfer, "validate", held)
        try:
            yield started, release
        finally:
            release.set()


async def test_a_working_import_says_how_far_it_is_and_an_ended_one_does_not(
    core, tmp_path, monkeypatch
):
    _app, client = core
    held, release = asyncio.Event(), threading.Event()
    loop, extract = asyncio.get_running_loop(), ZipBundles.extract

    def slowly(self, path, manifest, data, materials, stop, progress):
        def step(done, total):
            progress(done, total)
            if done:
                loop.call_soon_threadsafe(held.set)
                release.wait(10)

        extract(self, path, manifest, data, materials, stop, step)

    monkeypatch.setattr(ZipBundles, "extract", slowly)
    job = (await _post(client, sound_bundle(tmp_path))).json()
    try:
        await asyncio.wait_for(held.wait(), 10)
        route = f"/api/jobs/{job['id']}"
        detail = (await client.get(route)).json()
        [listed] = (await client.get("/api/jobs")).json()["jobs"]
        cancelled = (await client.post(f"{route}/cancel", json={})).json()
    finally:
        release.set()
    assert 0 < detail["progress"]["done"] < detail["progress"]["total"]
    assert listed["progress"] == cancelled["progress"] == detail["progress"]
    assert cancelled["state"] == "cancelling"
    ended = await wait_job(client, job["id"])
    assert (ended["state"], ended["progress"]) == ("cancelled", None)


async def test_an_index_request_is_refused_while_an_import_is_queued_or_running(
    core, tmp_path, monkeypatch
):
    _app, client = core
    path = sound_bundle(tmp_path, subject="other")
    queued = sound_bundle(tmp_path, subject="waiting")
    async with _held_build(monkeypatch) as (started, release):
        job = (await _post(client, path)).json()
        await started.wait()
        later = (await _post(client, queued)).json()
        for subject, blocking in (("other", job), ("waiting", later)):
            r = await client.post(f"/api/subjects/{subject}/index", json={})
            assert r.status_code == 409 and f"job {blocking['id']}" in r.json()["detail"]
        again = await _post(client, path)
        assert again.status_code == 409 and f"job {job['id']}" in again.json()["detail"]
        release.set()
        assert (await wait_job(client, job["id"]))["state"] == "succeeded"
        assert (await wait_job(client, later["id"]))["state"] == "succeeded"


async def test_an_import_is_refused_while_an_index_job_is_queued_or_running(
    core, tmp_path, monkeypatch
):
    _app, client = core
    held = sound_bundle(tmp_path, subject="other")
    folder = tmp_path / "corpus"
    folder.mkdir()
    shutil.copy(PDF, folder / PDF.name)
    async with _held_build(monkeypatch) as (started, release):
        first = (await _post(client, held)).json()
        await started.wait()
        r = await client.post("/api/subjects/apd/index", json={"path": str(folder)})
        assert r.status_code == 202, r.text
        refused = await _post(client, sound_bundle(tmp_path), replace=True)
        assert refused.status_code == 409 and f"job {r.json()['id']}" in refused.json()["detail"]
        release.set()
        await wait_job(client, first["id"])
        await wait_job(client, r.json()["id"])


async def test_a_cancelled_a_failed_and_an_interrupted_import_place_nothing_and_a_retry_imports(
    tmp_path, cached_models, monkeypatch
):
    rag_client = httpx.AsyncClient(
        transport=httpx.ASGITransport(
            create_rag(
                models=cached_models,
                token="t",
                home=tmp_path / "home",
                embedder=HashEmbedder(),
                reranker=OverlapReranker(),
            )
        ),
        base_url="http://rag",
        headers={"Authorization": "Bearer t"},
    )

    @asynccontextmanager
    async def started_core():
        app = build_app(
            Settings(home=tmp_path / "home", port=8765), FixedWorker(rag_client), *no_agents()
        )
        async with (
            running(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app), base_url="http://127.0.0.1:8765"
            ) as client,
        ):
            yield client

    path = sound_bundle(tmp_path)
    async with started_core() as client:
        async with _held_build(monkeypatch) as (started, release):
            job = (await _post(client, path)).json()
            await started.wait()
            await client.post(f"/api/jobs/{job['id']}/cancel", json={})
            await asyncio.sleep(0.1)
            release.set()
            assert (await wait_job(client, job["id"]))["state"] == "cancelled"
        assert not (tmp_path / "home/subjects/apd").exists() and _transfers(tmp_path) == []

        def full(*args, **kwargs):
            raise OSError(28, "No space left on device")

        with monkeypatch.context() as patch:
            patch.setattr(ZipBundles, "extract", full)
            r = await client.post(f"/api/jobs/{job['id']}/retry", json={})
            failed = await wait_job(client, r.json()["id"])
        assert (failed["state"], failed["error"]) == ("failed", "the disk is full")
        assert not (tmp_path / "home/subjects/apd").exists()

    async with _held_build(monkeypatch) as (started, release):
        async with started_core() as client:
            r = await client.post(f"/api/jobs/{failed['id']}/retry", json={})
            job = r.json()
            await started.wait()
        assert not (tmp_path / "home/subjects/apd").exists()
        assert _transfers(tmp_path), "left for the next start"
        release.set()
        while (await rag_client.get("/health")).json()["working"]:
            await asyncio.sleep(0.05)

    async with started_core() as client:
        found = (await client.get(f"/api/jobs/{job['id']}")).json()
        assert found["state"] == "interrupted", found
        assert _transfers(tmp_path) == []
        r = await client.post(f"/api/jobs/{job['id']}/retry", json={})
        assert (await wait_job(client, r.json()["id"]))["state"] == "succeeded"
    assert (tmp_path / "home/subjects/apd/manifest.json").is_file()


def _case_insensitive(folder) -> bool:
    (folder / "probe").touch()
    return (folder / "PROBE").exists()


async def test_another_spelling_of_a_busy_subject_is_refused(core, tmp_path, monkeypatch):
    """With apd's index job queued, and then with an import of apd running."""
    _app, client = core
    folder = tmp_path / "corpus"
    folder.mkdir()
    shutil.copy(PDF, folder / PDF.name)
    assert (await indexed(client, "apd", path=str(folder)))["state"] == "succeeded"
    one_folder = _case_insensitive(tmp_path)

    async def refused(response, job: int) -> None:
        assert response.status_code == 409, response.text
        assert response.json()["detail"].startswith(f"apd has job {job} "), response.text

    async with _held_build(monkeypatch) as (started, release):
        first = (await _post(client, sound_bundle(tmp_path, subject="other"))).json()
        await started.wait()
        queued = (await client.post("/api/subjects/apd/index", json={})).json()["id"]
        replacing = await _post(client, sound_bundle(tmp_path), name="APD", replace=True)
        # the name is refused before the job is looked at
        assert replacing.status_code == 409 and "differs" in replacing.json()["detail"]
        if one_folder:
            await refused(await client.get("/api/subjects/APD/export/info"), queued)
            await refused(await client.post("/api/subjects/APD/remove", json={}), queued)
        release.set()
        await wait_job(client, first["id"])
        assert (await wait_job(client, queued))["state"] == "succeeded"

    async with _held_build(monkeypatch) as (started, release):
        running = (await _post(client, sound_bundle(tmp_path), replace=True)).json()["id"]
        await started.wait()
        await refused(await client.post("/api/subjects/APD/index", json={}), running)
        linking = await client.post("/api/subjects/APD/index", json={"path": str(folder)})
        await refused(linking, running)
        if one_folder:
            await refused(await client.post("/api/subjects/APD/remove", json={}), running)
        release.set()
        assert (await wait_job(client, running))["state"] == "succeeded"
    listed = (await client.get("/api/subjects")).json()["subjects"]
    assert sorted(s["name"] for s in listed) == ["apd", "other"]


async def test_index_copy_refuses_a_copy_it_has_no_origin_for(core, tmp_path):
    """An imported copy, and a copy a replace brought in over one this computer had made."""
    _app, client = core
    folder = tmp_path / "lectures"
    folder.mkdir()
    shutil.copy(PDF, folder / PDF.name)

    async def refused(subject: str) -> None:
        r = await client.post(
            f"/api/subjects/{subject}/index", json={"path": str(folder), "copy": True}
        )
        assert r.status_code == 422 and "`--name lectures`" in r.json()["detail"], r.text

    assert (await _imported(client, sound_bundle(tmp_path)))["state"] == "succeeded"
    await refused("apd")
    made = await indexed(client, "os", path=str(folder), copy=True)
    assert made["state"] == "succeeded"
    await refused("apd")  # another subject's mirror of the same source proves nothing
    replaced = await _imported(client, sound_bundle(tmp_path), name="os", replace=True)
    assert replaced["state"] == "succeeded"
    await refused("os")
    named = await indexed(client, "os", path=str(folder), name="lectures", copy=True)
    assert named["state"] == "succeeded"
    assert (await indexed(client, "os", path=str(folder), copy=True))["state"] == "succeeded"


def _rewritten(source, target, name: str, change) -> None:
    """The bundle at `source` with one data entry changed and its checksum corrected."""
    with zipfile.ZipFile(source) as bundle:
        entries = {n: bundle.read(n) for n in bundle.namelist()}
    entries[name] = change(entries[name])
    manifest = read_manifest(entries["bundle.json"])
    digest = hashlib.sha256(entries[name]).hexdigest()
    listed = tuple(
        Entry(name, digest, len(entries[name])) if e.path == name else e for e in manifest.entries
    )
    entries["bundle.json"] = manifest_bytes(dataclasses.replace(manifest, entries=listed))
    with zipfile.ZipFile(target, "w") as bundle:
        for entry, content in entries.items():
            bundle.writestr(entry, content)


def _without_marks(lines: bytes) -> bytes:
    rows = [json.loads(line) for line in lines.splitlines()]
    assert [m for row in rows if (m := row.pop("not_found_at", None))]
    return "".join(json.dumps(row) + "\n" for row in rows).encode()


async def test_an_unmarked_citation_without_its_text_is_still_refused(core, tmp_path):
    async with _course(core, tmp_path) as (_mcp, client, *_):
        database = tmp_path / "home/subjects/demo/subject.db"
        with contextlib.closing(sqlite3.connect(database)) as db, db:
            db.execute("UPDATE evidence SET text = 'in no index'")
            db.execute("DELETE FROM evidence_handles")
        marked = await _export(client, tmp_path)
        job = await _imported(client, marked, name="kept")
        assert job["state"] == "succeeded", job

        stripped = tmp_path / "stripped.groundly"
        _rewritten(marked, stripped, "map/evidence.jsonl", _without_marks)
        job = await _imported(client, stripped, name="copy")
        assert job["state"] == "failed", job
        assert "index doesn't have on the page" in json.dumps(job), job
        assert not (tmp_path / "home/subjects/copy").exists()


async def test_a_bundle_from_before_marks_imports(core, tmp_path):
    _app, client = core
    path = sound_bundle(tmp_path)
    with zipfile.ZipFile(path) as bundle:
        assert b"not_found_at" not in bundle.read("map/evidence.jsonl")
    job = await _imported(client, path)
    assert job["state"] == "succeeded", job
    (topic,) = (await _tree(client, "apd"))["topics"]
    assert [s["state"] for s in topic["subtopics"][0]["sources"]] == ["current"]
