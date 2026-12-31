"""Two indexes of a course through Core and the real RAG application with stub models."""

import asyncio
import json
import sqlite3
import zipfile
from dataclasses import replace

import httpx
from fastmcp import Client
from groundly_rag.app import create_app as create_rag
from groundly_rag.embedder import HashEmbedder
from groundly_rag.extraction.extract import SubprocessExtractor
from groundly_rag.reranker import OverlapReranker

from tests.conftest import indexed, wait_job
from tests.ids import own_topic
from tests.integration.test_import_http import _export, _held_build, _imported
from tests.integration.test_index_presets import (
    LINES,
    PASSAGES,
    _call,
    _indexes,
    _listed,
    _mapped_course,
    _question,
    _topic,
    app_transport,
    course,
    presets_core,
)
from tests.presets import BY_LINE

__all__ = ["presets_core"]

ORIGIN = {"Origin": "http://127.0.0.1:8765"}


async def _use(client, subject: str, index: str) -> httpx.Response:
    return await client.post(f"/api/subjects/{subject}/indexes/{index}/use", json={})


async def _delete(client, subject: str, index: str) -> httpx.Response:
    return await client.post(f"/api/subjects/{subject}/indexes/{index}/delete", json={})


async def _take_test(client, subject: str = "demo", token: str = "tab-1") -> int:
    drawn = (await client.get(f"/api/subjects/{subject}/test")).json()
    assert drawn["questions"], drawn
    q = drawn["questions"][0]
    r = await client.post(
        f"/api/subjects/{subject}/attempts",
        json={
            "token": token,
            "bank": drawn["bank"],
            "topic_id": q["topic_id"],
            "answers": [{"question_id": q["id"], "text": "at dusk"}],
        },
        headers=ORIGIN,
    )
    assert r.status_code == 200, r.text
    return r.json()["id"]


async def test_switching_there_and_back_restores_everything(presets_core, tmp_path, monkeypatch):
    app, client, *_ = presets_core
    topic_id = await _mapped_course(app, client, tmp_path, index="default")
    attempt_id = await _take_test(client)

    before_search = (
        await client.get("/api/subjects/demo/search", params={"q": "page fault resident"})
    ).json()
    before_tree = (await client.get("/api/subjects/demo/tree")).json()
    before_attempts = (await client.get("/api/subjects/demo/attempts")).json()
    before_attempt = (await client.get(f"/api/subjects/demo/attempts/{attempt_id}")).json()
    async with Client(app.state.mcp) as mcp:
        before_topic = await _call(mcp, "topic", topic_id=topic_id)

    def no_extract(*args, **kwargs):
        raise AssertionError("extractor must not be started when building a second index")

    monkeypatch.setattr(SubprocessExtractor, "extract_document", no_extract)
    built = await indexed(client, "demo", index="by-line")
    assert built["state"] == "succeeded", built
    assert built["cache"]["hits"] >= 1 and built["cache"]["misses"] == 0

    # Until the switch, searches and handles are unchanged.
    assert (
        await client.get("/api/subjects/demo/search", params={"q": "page fault resident"})
    ).json() == before_search
    async with Client(app.state.mcp) as mcp:
        assert await _call(mcp, "topic", topic_id=topic_id) == before_topic

    # Switch to by-line: every search hit is a passage of by-line.
    assert (await _use(client, "demo", "by-line")).status_code == 200
    after_search = (
        await client.get("/api/subjects/demo/search", params={"q": "page fault resident"})
    ).json()
    assert after_search["hits"]
    assert all(hit["text"] in PASSAGES["by-line"] for hit in after_search["hits"])
    assert after_search["hits"][0]["text"] == LINES[1]

    # Switch back to default: search, handles, map, questions and test history equal the start.
    assert (await _use(client, "demo", "default")).status_code == 200
    assert (
        await client.get("/api/subjects/demo/search", params={"q": "page fault resident"})
    ).json() == before_search
    assert (await client.get("/api/subjects/demo/tree")).json() == before_tree
    assert (await client.get("/api/subjects/demo/attempts")).json() == before_attempts
    assert (await client.get(f"/api/subjects/demo/attempts/{attempt_id}")).json() == before_attempt
    async with Client(app.state.mcp) as mcp:
        assert await _call(mcp, "topic", topic_id=topic_id) == before_topic


async def test_work_under_way_finishes_on_its_index(presets_core, tmp_path, monkeypatch):
    app, client, *_ = presets_core
    folder = course(tmp_path)
    assert (await indexed(client, "demo", path=str(folder)))["state"] == "succeeded"
    assert (await indexed(client, "demo", index="by-line"))["state"] == "succeeded"
    async with Client(app.state.mcp) as mcp:
        mapped = await _call(mcp, "submit_tree", tree=[_topic(LINES[0])])
        assert mapped["accepted"], mapped
        topic_id = mapped["topics"][0]["id"]
        q_default = await _question(mcp, topic_id, LINES[0], 10)

    rag = app_transport[-1]
    send = rag.handle_async_request

    # 1. Search held in RAG while switching default -> by-line finishes on default.
    entered, release = asyncio.Event(), asyncio.Event()

    async def hold(path: str, request: httpx.Request) -> httpx.Response:
        if request.url.path == path and not entered.is_set():
            entered.set()
            await release.wait()
        return await send(request)

    with monkeypatch.context() as patch:
        patch.setattr(rag, "handle_async_request", lambda req: hold("/search", req))
        searching = asyncio.create_task(
            client.get("/api/subjects/demo/search", params={"q": "page fault resident"})
        )
        await asyncio.wait_for(entered.wait(), 30)
        assert (await _use(client, "demo", "by-line")).status_code == 200
        release.set()
        found = await searching
    assert found.status_code == 200
    assert found.json()["hits"][0]["text"] != LINES[1]  # default kept both lines in one passage

    # Switch back to default for the question submission test.
    assert (await _use(client, "demo", "default")).status_code == 200

    # 2. Question gate held in RAG (/search/batch) while switching default -> by-line finishes on
    # default and stores its handle under default only.
    entered, release = asyncio.Event(), asyncio.Event()
    with monkeypatch.context() as patch:
        patch.setattr(rag, "handle_async_request", lambda req: hold("/search/batch", req))
        async with Client(app.state.mcp) as mcp:
            submitting = asyncio.create_task(
                _call(mcp, "submit_questions", topic_id=topic_id, questions=[q_default])
            )
            await asyncio.wait_for(entered.wait(), 30)
            assert (await _use(client, "demo", "by-line")).status_code == 200
            release.set()
            written = await submitting
    assert written["rejected"] == [] and len(written["accepted"]) == 1, written
    with sqlite3.connect(tmp_path / "home/subjects/demo/subject.db") as c:
        reps = c.execute(
            "SELECT DISTINCT representation FROM evidence WHERE handle = ?",
            (q_default["handles"][0],),
        ).fetchall()
    assert reps == [("default",)]

    # 3. Index job for default held in RAG (/index) while switching by-line -> default -> by-line:
    # finishes on default and leaves by-line active with the new file waiting.
    (folder / "extra.md").write_text("# Extra\n\nsaffron gondola thimble\n")
    entered, release = asyncio.Event(), asyncio.Event()
    with monkeypatch.context() as patch:
        patch.setattr(rag, "handle_async_request", lambda req: hold("/index", req))
        queued = await client.post("/api/subjects/demo/index", json={"index": "default"})
        assert queued.status_code == 202
        await asyncio.wait_for(entered.wait(), 30)
        assert (await _use(client, "demo", "default")).status_code == 200
        assert (await _use(client, "demo", "by-line")).status_code == 200
        release.set()
        done = await wait_job(client, queued.json()["id"])
    assert done["state"] == "succeeded"
    listed = {i["name"]: i for i in await _listed(client, "demo")}
    assert listed["by-line"]["active"] is True and listed["by-line"]["waiting"] == 1
    assert listed["default"]["active"] is False and listed["default"]["waiting"] == 0


async def test_a_switch_waits_for_an_export(presets_core, tmp_path, monkeypatch):
    app, client, *_ = presets_core
    await _mapped_course(app, client, tmp_path, index="default")
    assert (await indexed(client, "demo", index="by-line"))["state"] == "succeeded"

    rag = app_transport[-1]
    send = rag.handle_async_request
    export_entered, release_export, lookup_done = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def intercept(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/export"):
            export_entered.set()
            await release_export.wait()
            return await send(request)
        reply = await send(request)
        if request.url.path.endswith("/citations"):
            lookup_done.set()
        return reply

    with monkeypatch.context() as patch:
        patch.setattr(rag, "handle_async_request", intercept)
        exporting = asyncio.create_task(client.get("/api/subjects/demo/export"))
        await asyncio.wait_for(export_entered.wait(), 30)
        switching = asyncio.create_task(_use(client, "demo", "by-line"))
        await asyncio.wait_for(lookup_done.wait(), 30)
        await asyncio.sleep(0.05)
        assert not switching.done()  # waiting on the admission held by export
        assert _indexes(tmp_path, "demo") == [("default", 1), ("by-line", 0)]
        release_export.set()
        exported, switched = await asyncio.gather(exporting, switching)

    assert exported.status_code == 200 and switched.status_code == 200
    assert _indexes(tmp_path, "demo") == [("default", 0), ("by-line", 1)]
    bundle_path = tmp_path / "demo.groundly"
    bundle_path.write_bytes(exported.content)
    with zipfile.ZipFile(bundle_path) as zf:
        manifest = json.loads(zf.read("bundle.json"))
        assert manifest["representation"] == "default"
        passages = [
            json.loads(line) for line in zf.read("index/passages.jsonl").decode().splitlines()
        ]
        assert len(passages) == 1 and LINES[0] in passages[0]["text"]


async def test_a_switch_during_a_replacing_import_is_refused(presets_core, tmp_path, monkeypatch):
    app, client, *_ = presets_core
    await _mapped_course(app, client, tmp_path, index="default")
    assert (await indexed(client, "demo", index="by-line"))["state"] == "succeeded"
    bundle = await _export(client, tmp_path)

    async with _held_build(monkeypatch) as (started, release):
        imp = await client.post(
            "/api/import", json={"path": str(bundle), "name": "demo", "replace": True}
        )
        assert imp.status_code == 202, imp.text
        await asyncio.wait_for(started.wait(), 30)
        refused = await _use(client, "demo", "by-line")
        assert refused.status_code == 409
        assert str(imp.json()["id"]) in refused.json()["detail"]
        assert _indexes(tmp_path, "demo") == [("default", 1), ("by-line", 0)]
        release.set()
        done = await wait_job(client, imp.json()["id"])
    assert done["state"] == "succeeded"
    assert _indexes(tmp_path, "demo") == [("default", 1)]


async def test_a_switch_to_an_index_that_is_behind(presets_core, tmp_path):
    app, client, *_ = presets_core
    folder = course(tmp_path)
    (folder / "other.md").write_text("# Other\n\ncormorant sundial paprika\n")
    assert (await indexed(client, "demo", path=str(folder)))["state"] == "succeeded"
    assert (await indexed(client, "demo", index="by-line"))["state"] == "succeeded"

    async with Client(app.state.mcp) as mcp:
        mapped = await _call(mcp, "submit_tree", tree=[_topic(LINES[0])])
        assert mapped["accepted"], mapped
        topic_id = mapped["topics"][0]["id"]
        written = await _call(
            mcp,
            "submit_questions",
            topic_id=topic_id,
            questions=[await _question(mcp, topic_id, LINES[0], 10)],
        )
        assert written["rejected"] == [], written
        page_uri = (await _call(mcp, "topic", topic_id=topic_id))["sources"][0]["uri"]

    # Edit notes.md keeping the cited text, and update only active default so citation is confirmed.
    (folder / "notes.md").write_text("# Notes\n\n" + "\n".join(LINES) + "\n\nAdded paragraph.\n")
    assert (await indexed(client, "demo"))["state"] == "succeeded"

    # Switch to by-line, which is now behind on notes.md (other.md is still searchable).
    switched = await _use(client, "demo", "by-line")
    assert switched.status_code == 200 and switched.json()["waiting"] == 1

    # None of notes.md's old text is found by search, page, or headings.
    found = (await client.get("/api/subjects/demo/search", params={"q": "zebrafish quorum"})).json()
    assert not any(h["relative_path"] == "notes.md" for h in found["hits"])
    assert found["waiting"] == 1
    page = await client.get("/api/page", params={"uri": page_uri})
    assert page.status_code == 409
    async with Client(app.state.mcp) as mcp:
        headings = await _call(mcp, "outline", path="notes/notes.md")
        assert headings["headings"] == [] and "notes/notes.md" in headings["not_indexed"]
        # Citation is current without a handle or link.
        source = (await _call(mcp, "topic", topic_id=topic_id))["sources"][0]
        assert source["state"] == "current" and source["uri"] is None and source["handle"] is None

    # The question can still be drawn in a test.
    drawn = (await client.get("/api/subjects/demo/test")).json()
    assert len(drawn["questions"]) == 1


def _index_bytes(home, subject: str, index: str) -> bytes:
    with sqlite3.connect(home / "subjects" / subject / "representations" / index / "index.db") as c:
        texts = c.execute("SELECT text FROM chunks").fetchall()
        blocks = c.execute("SELECT block FROM chunks_fts_data").fetchall()
    return b"".join([r[0].encode() for r in texts] + [bytes(r[0]) for r in blocks])


async def test_a_removed_file_is_gone_from_both(presets_core, tmp_path):
    _app, client, *_ = presets_core
    folder = course(tmp_path)
    gone_text = "# Gone\n\nThe zyzzogeton paragraph.\n"
    (folder / "gone.md").write_text(gone_text)
    assert (await indexed(client, "demo", path=str(folder)))["state"] == "succeeded"
    assert (await indexed(client, "demo", index="by-line"))["state"] == "succeeded"
    home = tmp_path / "home"
    assert b"yzzogeton" in _index_bytes(home, "demo", "default")
    assert b"yzzogeton" in _index_bytes(home, "demo", "by-line")

    (folder / "gone.md").unlink()
    assert (await indexed(client, "demo"))["state"] == "succeeded"
    assert b"yzzogeton" not in _index_bytes(home, "demo", "default")
    assert b"yzzogeton" not in _index_bytes(home, "demo", "by-line")

    # Bring the file back unchanged and run only default: it counts as waiting in by-line.
    (folder / "gone.md").write_text(gone_text)
    assert (await indexed(client, "demo"))["state"] == "succeeded"
    listed = {i["name"]: i for i in await _listed(client, "demo")}
    assert listed["default"]["searchable"] == 2 and listed["default"]["waiting"] == 0
    assert listed["by-line"]["searchable"] == 1 and listed["by-line"]["waiting"] == 1


async def test_an_undone_edit_keeps_its_citations(presets_core, tmp_path):
    app, client, *_ = presets_core
    folder = course(tmp_path)
    original = (folder / "notes.md").read_text()
    assert (await indexed(client, "demo", path=str(folder)))["state"] == "succeeded"
    assert (await indexed(client, "demo", index="by-line"))["state"] == "succeeded"
    async with Client(app.state.mcp) as mcp:
        mapped = await _call(mcp, "submit_tree", tree=[_topic(LINES[0])])
        assert mapped["accepted"], mapped
        topic_id = mapped["topics"][0]["id"]
        before_handle = (await _call(mcp, "topic", topic_id=topic_id))["sources"][0]["handle"]
        assert before_handle

    # Edit notes.md and run the other index (by-line).
    (folder / "notes.md").write_text("# Notes\n\ncompletely different text\n")
    assert (await indexed(client, "demo", index="by-line"))["state"] == "succeeded"

    # Undo the edit and run default: citations are current with a handle.
    (folder / "notes.md").write_text(original)
    assert (await indexed(client, "demo"))["state"] == "succeeded"
    async with Client(app.state.mcp) as mcp:
        source = (await _call(mcp, "topic", topic_id=topic_id))["sources"][0]
    assert source["state"] == "current" and source["handle"] == before_handle


async def test_an_index_with_outdated_settings_stays_usable(presets_core, tmp_path, cached_models):
    app, client, *_ = presets_core
    await _mapped_course(app, client, tmp_path, index="default")
    assert (await indexed(client, "demo", index="by-line"))["state"] == "succeeded"

    newer_by_line = replace(BY_LINE, built_with=replace(BY_LINE.built_with, version=2))
    updated_rag = create_rag(
        models=cached_models,
        token="t",
        home=tmp_path / "home",
        embedder=HashEmbedder(),
        reranker=OverlapReranker(),
        extra_presets=[newer_by_line],
    )
    app_transport[-1]._inner = httpx.ASGITransport(updated_rag)

    # A completed run of default leaves the outdated by-line index searchable.
    assert (await indexed(client, "demo"))["state"] == "succeeded"
    assert (await _use(client, "demo", "by-line")).status_code == 200
    found = (await client.get("/api/subjects/demo/search", params={"q": "page fault"})).json()
    assert found["hits"][0]["text"] == LINES[1]
    async with Client(app.state.mcp) as mcp:
        topics = (await _call(mcp, "outline"))["topics"]
        sources = (await _call(mcp, "topic", topic_id=topics[0]["id"]))["sources"]
        assert sources[0]["state"] == "current"


async def test_an_index_that_is_no_longer_offered_is_switched_to_and_deleted(
    presets_core, tmp_path, cached_models
):
    _app, client, *_ = presets_core
    assert (await indexed(client, "demo", path=str(course(tmp_path))))["state"] == "succeeded"
    assert (await indexed(client, "demo", index="by-line"))["state"] == "succeeded"
    without = create_rag(
        models=cached_models,
        token="t",
        home=tmp_path / "home",
        embedder=HashEmbedder(),
        reranker=OverlapReranker(),
    )
    app_transport[-1]._inner = httpx.ASGITransport(without)

    assert (await _use(client, "demo", "by-line")).status_code == 200
    found = (await client.get("/api/subjects/demo/search", params={"q": "page fault"})).json()
    assert found["hits"][0]["text"] == LINES[1]

    assert (await _use(client, "demo", "default")).status_code == 200
    deleted = await _delete(client, "demo", "by-line")
    assert deleted.status_code == 200 and [i["name"] for i in deleted.json()["items"]] == [
        "default"
    ]
    assert not (tmp_path / "home/subjects/demo/representations/by-line").exists()


async def test_citations_after_a_switch(presets_core, tmp_path):
    app, client, *_ = presets_core
    folder = course(tmp_path)
    assert (await indexed(client, "demo", path=str(folder), index="by-line"))[
        "state"
    ] == "succeeded"
    assert (await indexed(client, "demo", index="default"))["state"] == "succeeded"

    async with Client(app.state.mcp) as mcp:
        # Topic 1 mapped on by-line: single-line citation (contained in default's passage).
        m1 = await _call(mcp, "submit_tree", tree=[_topic(LINES[0])])
        assert m1["accepted"], m1
        t1 = m1["topics"][0]["id"]
        # Switch to default: t1 gets a handle in default, and a question saved on default cites
        # default's multi-line passage (not contained in any single by-line passage).
        assert (await _use(client, "demo", "default")).status_code == 200
        assert (await _call(mcp, "topic", topic_id=t1))["sources"][0]["handle"] is not None
        q_hit = (await _call(mcp, "search", query="page fault resident"))["hits"][0]
        written = await _call(
            mcp,
            "submit_questions",
            topic_id=t1,
            questions=[
                {
                    "kind": "open",
                    "stem": " ".join(LINES[1].split()[:10]),
                    "reference_answer": "not resident",
                    "handles": [q_hit["handle"]],
                }
            ],
        )
        assert written["rejected"] == [], written

        # Switch back to by-line: t1's 1-line citation has a handle, default's multi-line one does not.
        assert (await _use(client, "demo", "by-line")).status_code == 200
        s1 = (await _call(mcp, "topic", topic_id=t1))["sources"][0]
        assert s1["state"] == "current" and s1["handle"] is not None
        with sqlite3.connect(tmp_path / "home/subjects/demo/subject.db") as c:
            by_line_handles = {
                row[0]
                for row in c.execute(
                    "SELECT e.handle FROM evidence_handles h "
                    "JOIN evidence e ON e.id = h.evidence_id WHERE h.representation = 'by-line'"
                )
            }
            default_handles = {
                row[0]
                for row in c.execute(
                    "SELECT e.handle FROM evidence_handles h "
                    "JOIN evidence e ON e.id = h.evidence_id WHERE h.representation = 'default'"
                )
            }
        assert q_hit["handle"] in default_handles and q_hit["handle"] not in by_line_handles
        assert len(default_handles) == 2 and len(by_line_handles) == 1


async def test_an_old_handle_after_a_switch(presets_core, tmp_path):
    app, client, *_ = presets_core
    folder = course(tmp_path)
    (folder / "other.md").write_text("# Other\n\ncormorant sundial paprika\n")
    assert (await indexed(client, "demo", path=str(folder), index="by-line"))[
        "state"
    ] == "succeeded"
    assert (await indexed(client, "demo", index="default"))["state"] == "succeeded"

    async with Client(app.state.mcp) as mcp:
        mapped = await _call(mcp, "submit_tree", tree=[_topic(LINES[0])])
        assert mapped["accepted"], mapped
        topic_id = mapped["topics"][0]["id"]
        old_q = await _question(mcp, topic_id, LINES[0], 10)

        assert (await _use(client, "demo", "default")).status_code == 200
        refused = await _call(mcp, "submit_questions", topic_id=topic_id, questions=[old_q])
        assert refused["accepted"] == [] and refused["rejected"][0]["reason"] == "unknown_passage"
        assert "index may have changed" in refused["rejected"][0]["detail"]

        # With a file waiting in active default, the same old handle returns index_incomplete.
        (folder / "other.md").write_text("# Other\n\nupdated text\n")
        assert (await indexed(client, "demo", index="by-line"))["state"] == "succeeded"
        incomplete = await _call(mcp, "submit_questions", topic_id=topic_id, questions=[old_q])
        assert incomplete["rejected"][0]["reason"] == "index_incomplete"
        assert "index may have changed" in incomplete["rejected"][0]["detail"]

        # Calling `topic` again gives handles the gate accepts.
        fresh_q = await _question(mcp, topic_id, LINES[0], 10)
        accepted = await _call(mcp, "submit_questions", topic_id=topic_id, questions=[fresh_q])
        assert accepted["rejected"] == [] and len(accepted["accepted"]) == 1


async def test_a_bundle_with_citations_of_another_index(presets_core, tmp_path):
    app, client, *_ = presets_core
    topic_id = await _mapped_course(app, client, tmp_path, index="default")
    assert (await indexed(client, "demo", index="by-line"))["state"] == "succeeded"
    assert (await _use(client, "demo", "by-line")).status_code == 200
    bundle = await _export(client, tmp_path)
    assert (await _delete(client, "demo", "default")).status_code == 200

    for name, replace_flag in (("copy", False), ("demo", True)):
        done = await _imported(client, bundle, name=name, replace=replace_flag)
        assert done["state"] == "succeeded", done
        assert _indexes(tmp_path, name) == [("by-line", 1)]
        (node,) = (await client.get(f"/api/subjects/{name}/tree")).json()["topics"]
        assert [s["state"] for s in node["sources"]] == ["current"]
        async with Client(app.state.mcp) as mcp:
            topic_id = await own_topic(mcp, name)
            q_hit = (
                await mcp.call_tool("search", {"subject": name, "query": "zebrafish quorum"})
            ).structured_content["hits"][0]
            q = {
                "kind": "open",
                "stem": " ".join(LINES[0].split()[:11]),
                "reference_answer": "at dusk",
                "handles": [q_hit["handle"]],
            }
            written = (
                await mcp.call_tool(
                    "submit_questions",
                    {"subject": name, "topic_id": topic_id, "questions": [q]},
                )
            ).structured_content
            assert written["rejected"] == [], written
            remapped = (
                await mcp.call_tool(
                    "submit_tree",
                    {"subject": name, "tree": [{**_topic(LINES[0]), "id": topic_id}]},
                )
            ).structured_content
            assert remapped["accepted"], remapped


async def test_a_deletion_leaves_the_course_whole(presets_core, tmp_path):
    app, client, *_ = presets_core
    topic_id = await _mapped_course(app, client, tmp_path, index="default")
    assert (await indexed(client, "demo", index="by-line"))["state"] == "succeeded"
    assert (await _use(client, "demo", "by-line")).status_code == 200
    async with Client(app.state.mcp) as mcp:
        q_hit = (await _call(mcp, "search", query="page fault resident"))["hits"][0]
        written = await _call(
            mcp,
            "submit_questions",
            topic_id=topic_id,
            questions=[
                {
                    "kind": "open",
                    "stem": " ".join(LINES[1].split()[:10]),
                    "reference_answer": "not resident",
                    "handles": [q_hit["handle"]],
                }
            ],
        )
        assert written["rejected"] == [], written
    attempt_id = await _take_test(client)
    assert (await _use(client, "demo", "default")).status_code == 200

    subject_dir = tmp_path / "home/subjects/demo"
    before_tree = (await client.get("/api/subjects/demo/tree")).json()
    before_attempts = (await client.get("/api/subjects/demo/attempts")).json()
    before_attempt = (await client.get(f"/api/subjects/demo/attempts/{attempt_id}")).json()
    before_cache = sorted(
        p.relative_to(subject_dir).as_posix()
        for p in (subject_dir / "extraction-cache").rglob("*.jsonl.zst")
    )
    with sqlite3.connect(subject_dir / "subject.db") as c:
        before_evidence = c.execute(
            "SELECT handle, representation, text FROM evidence ORDER BY handle"
        ).fetchall()
    assert any(rep == "by-line" for _, rep, _ in before_evidence)

    deleted = await _delete(client, "demo", "by-line")
    assert deleted.status_code == 200 and [i["name"] for i in deleted.json()["items"]] == [
        "default"
    ]
    assert not (subject_dir / "representations/by-line").exists()
    assert (await client.get("/api/subjects/demo/tree")).json() == before_tree
    assert (await client.get("/api/subjects/demo/attempts")).json() == before_attempts
    assert (await client.get(f"/api/subjects/demo/attempts/{attempt_id}")).json() == before_attempt
    after_cache = sorted(
        p.relative_to(subject_dir).as_posix()
        for p in (subject_dir / "extraction-cache").rglob("*.jsonl.zst")
    )
    assert after_cache == before_cache and after_cache
    with sqlite3.connect(subject_dir / "subject.db") as c:
        after_evidence = c.execute(
            "SELECT handle, representation, text FROM evidence ORDER BY handle"
        ).fetchall()
    assert after_evidence == before_evidence
