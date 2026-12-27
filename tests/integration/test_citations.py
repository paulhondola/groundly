"""A citation holds as long as its text is in its file, with the handle of a passage that holds
it, whichever way the index splits the file."""

import asyncio
import shutil
import sqlite3
from contextlib import asynccontextmanager

import httpx
import pytest
from fastmcp import Client
from groundly_rag.app import create_app as create_rag
from groundly_rag.chunking import FixedChunker
from groundly_rag.embedder import HashEmbedder
from groundly_rag.presets import BuiltWith, Preset
from groundly_rag.reranker import OverlapReranker
from groundly_server.app import build_app
from groundly_server.infra.rag import HttpRag
from groundly_server.infra.workers import RagFailed
from groundly_server.settings import Settings

from tests.conftest import indexed, running, wait_job
from tests.integration import test_current_files as current
from tests.integration.test_current_files import (
    BASE,
    PDF,
    call,
    cite,
    pdf_words,
    stored,
)
from tests.integration.test_topic_map import _insert_blank_first_page
from tests.worker import FixedWorker, no_agents

both = pytest.mark.parametrize("index", ["default", "fixed"])
# fixtures of the held runs
gate, stops, index_runs_end = current.gate, current.stops, current.index_runs_end

# One cited text a file. Each set of words stands in one file only.
NOTES = "pelican abacus marigold tundra\nwalrus compass orchid meridian"
CODE = 'def zebrafish_quorum():\n    return "ledger harmonica lantern"'
EDITED = "gannet thimble cobalt prairie"
ONE = "kestrel binnacle saffron juniper"
INSIDE = "quokka marmalade breakfast otter"
FILES = {
    "notes.md": f"# Notes\n\n{NOTES}\n",
    "code.py": f"{CODE}\n",
    "edited.md": f"# Edited\n\n{EDITED}\n",
    "one.md": f"{ONE}\n",
    "inside.md": f"{INSIDE}\n",
}
CITED = [NOTES, CODE, EDITED, ONE, INSIDE]


def corpus(tmp_path, *names, pdf=True):
    folder = tmp_path / "corpus"
    folder.mkdir()
    for name in names or FILES:
        (folder / name).write_text(FILES[name])
    if pdf:
        shutil.copy(PDF, folder / "slides.pdf")
    return folder


async def run(client, **body) -> dict:
    job = await indexed(client, "demo", **body)
    assert job["state"] == "succeeded", job
    return job


def edit(folder) -> None:
    """Every file changes; only `edited.md` and `inside.md` change their cited text."""
    notes, code = folder / "notes.md", folder / "code.py"
    notes.write_text(notes.read_text() + "\n# Later\n\nplain filler line\n")
    code.write_text("# a new first line\n\n" + code.read_text() + "\n\ndef added():\n    pass\n")
    (folder / "edited.md").write_text(FILES["edited.md"].replace("cobalt", "crimson"))
    (folder / "one.md").write_text(f"{ONE}\na second line\n")
    (folder / "inside.md").write_text(f"a {INSIDE} table\n")
    _insert_blank_first_page(folder / "slides.pdf")


async def cite_all(client, mcp) -> list[int]:
    """A topic for each cited text, the slides' last."""
    return [await cite(mcp, words) for words in [*CITED, await pdf_words(client)]]


async def cited(client, mcp, topics) -> list[list[tuple[dict, str | None]]]:
    return [await stored(client, mcp, topic) for topic in topics]


async def passages(client, source: dict) -> list[dict]:
    r = await client.get("/api/page", params={"uri": source["uri"]})
    assert r.status_code == 200, r.text
    return r.json()["chunks"]


async def assert_handles(client, found) -> None:
    """Each current citation shows the handle of the shortest passage of its page that holds its
    text, the first of equals, and none when no passage does."""
    for source, handle in (pair for topic in found for pair in topic):
        if source["state"] != "current":
            assert handle is None
            continue
        holders = [c for c in await passages(client, source) if source["text"] in c["text"]]
        expected = min(holders, key=lambda c: len(c["text"]))["handle"] if holders else None
        assert handle == expected, source


def states(found) -> list[str]:
    return [topic[0][0]["state"] for topic in found]


AFTER = ["current", "current", "changed", "current", "changed", "current"]


@both
async def test_edited_files_keep_their_citations(core, tmp_path, index):
    app, client = core
    folder = corpus(tmp_path)
    await run(client, path=str(folder), index=index)
    async with Client(app.state.mcp) as mcp:
        topics = await cite_all(client, mcp)
        before = await cited(client, mcp, topics)
        assert all(handle for topic in before for _, handle in topic)

        edit(folder)
        await run(client)
        after = await cited(client, mcp, topics)

    assert states(after) == AFTER
    await assert_handles(client, after)
    ((slide, _), *_), ((moved, handle), *_) = before[-1], after[-1]
    assert (moved["page"], moved["text"], bool(handle)) == (slide["page"] + 1, slide["text"], True)


@both
async def test_a_containing_passage_is_cited_as_itself(core, tmp_path, index):
    app, client = core
    folder = corpus(tmp_path, "one.md", pdf=False)
    await run(client, path=str(folder), index=index)
    async with Client(app.state.mcp) as mcp:
        topic = await cite(mcp, ONE)
        ((_, old),) = await stored(client, mcp, topic)
        (folder / "one.md").write_text(f"{ONE}\na second line\n")
        await run(client)
        ((source, handle),) = await stored(client, mcp, topic)
        (holder,) = await passages(client, source)
        assert handle == holder["handle"] != old and holder["text"] != source["text"]

        question = {
            "kind": "single",
            "stem": ONE,
            "options": [{"text": "yes", "correct": True}, {"text": "no", "correct": False}],
            "handles": [handle],
        }
        result = await call(mcp, "submit_questions", topic_id=topic, questions=[question])
    assert result["accepted"], result
    database = tmp_path / "home/subjects/demo/subject.db"
    with sqlite3.connect(database) as conn:
        query = "SELECT text FROM evidence WHERE handle = ?"
        assert conn.execute(query, (handle,)).fetchall() == [(holder["text"],)]


def _windows(size: int, overlap: int) -> Preset:
    built = BuiltWith("fixed", 1, {"size": size, "overlap": overlap})
    return Preset(
        "windows",
        "Windows",
        built,
        lambda tokenizer, _embedder: FixedChunker(tokenizer, size=size, overlap=overlap),
    )


@asynccontextmanager
async def core_with(tmp_path, models, preset):
    """`core`, with a preset of the test's own."""
    home = tmp_path / "home"
    rag_app = create_rag(
        models=models,
        token="t",
        home=home,
        embedder=HashEmbedder(),
        reranker=OverlapReranker(),
        extra_presets=[preset],
    )
    rag_client = httpx.AsyncClient(
        transport=httpx.ASGITransport(rag_app),
        base_url="http://rag",
        headers={"Authorization": "Bearer t"},
    )
    app = build_app(Settings(home=home, port=8765), FixedWorker(rag_client), *no_agents())
    async with (
        running(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url="http://127.0.0.1:8765"
        ) as client,
    ):
        yield app, client


async def test_a_rebuilt_index_drops_the_handles_of_its_earlier_passages(
    tmp_path, cached_models, monkeypatch
):
    folder = corpus(tmp_path)
    async with core_with(tmp_path, cached_models, _windows(512, 64)) as (app, client):
        await run(client, path=str(folder), index="windows")
        async with Client(app.state.mcp) as mcp:
            topics = await cite_all(client, mcp)
            before = await cited(client, mcp, topics)

    async with core_with(tmp_path, cached_models, _windows(12, 2)) as (app, client):
        during = []
        prune = HttpRag.prune_cache
        async with Client(app.state.mcp) as mcp:

            async def look(self, *args):
                during.extend(await cited(client, mcp, topics))  # rebuilt, not yet looked up
                return await prune(self, *args)

            monkeypatch.setattr(HttpRag, "prune_cache", look)
            await run(client)
            after = await cited(client, mcp, topics)

        assert during and not any(handle for topic in during for _, handle in topic)
        assert states(after) == states(before)
        await assert_handles(client, after)
    old = {handle for topic in before for _, handle in topic}
    new = {handle for topic in after for _, handle in topic}
    assert new - old, "the other settings split the files the same way"


def _sql(tmp_path, statement: str) -> list:
    with sqlite3.connect(tmp_path / "home/subjects/demo/subject.db") as conn:
        return conn.execute(statement).fetchall()


@both
async def test_one_run_repairs_a_changed_citation_without_an_edit(core, tmp_path, index):
    app, client = core
    folder = corpus(tmp_path)
    await run(client, path=str(folder), index=index)
    async with Client(app.state.mcp) as mcp:
        topics = await cite_all(client, mcp)
        edit(folder)
        await run(client)
        _sql(tmp_path, "DELETE FROM evidence_confirmations")
        _sql(tmp_path, "DELETE FROM evidence_handles")
        lost = await cited(client, mcp, topics)
        assert set(states(lost)) == {"changed"}

        await run(client)
        after = await cited(client, mcp, topics)
    assert states(after) == AFTER
    await assert_handles(client, after)


async def stop(client, gate, stops, body) -> None:
    """A run held at its first file, then cancelled."""
    gate.close()
    stops.clear()
    r = await client.post(f"{BASE}/index", json=body)
    assert r.status_code == 202, r.text
    try:
        assert await asyncio.to_thread(gate.reached.wait, 60), "the run never reached a file"
        cancel = await client.post(f"/api/jobs/{r.json()['id']}/cancel", json={})
        assert cancel.status_code == 200, cancel.text
        async with asyncio.timeout(30):
            await stops.wait()
    finally:
        gate.opened.set()
    job = await wait_job(client, r.json()["id"])
    assert job["state"] == "cancelled", job


def _new_files(folder, word: str) -> None:
    for name in ("a", "b"):
        (folder / f"{word}-{name}.md").write_text(f"{word} {name} plain filler\n")


@both
@pytest.mark.parametrize("copy", [False, True], ids=["linked", "copied"])
async def test_a_stopped_run_leaves_every_handle(
    core, tmp_path, monkeypatch, gate, stops, copy, index
):
    app, client = core
    folder = corpus(tmp_path)
    body = {"path": str(folder), "copy": True} if copy else {}
    await run(client, path=str(folder), index=index, copy=copy)
    async with Client(app.state.mcp) as mcp:
        topics = await cite_all(client, mcp)
        before = await cited(client, mcp, topics)
        rows = _sql(tmp_path, "SELECT * FROM evidence_handles ORDER BY 1, 2")
        assert rows

        async def unchanged() -> None:
            assert _sql(tmp_path, "SELECT * FROM evidence_handles ORDER BY 1, 2") == rows
            assert await cited(client, mcp, topics) == before

        _new_files(folder, "cancelled")
        await stop(client, gate, stops, body)
        await unchanged()

        def broken(self, request, accepted=None):
            raise RagFailed("the disk gave out")

        _new_files(folder, "failed")
        with monkeypatch.context() as patch:
            patch.setattr(HttpRag, "index", broken)
            job = await indexed(client, "demo", **body)
        assert job["state"] == "failed", job
        await unchanged()
