"""A course on an engine that reads its PDF with other words, carried to another place."""

import json
import shutil
import sqlite3
import sys
from contextlib import asynccontextmanager
from dataclasses import replace
from importlib.metadata import PackageNotFoundError
from pathlib import Path

import httpx
import pypdfium2
import pytest
from fastmcp import Client

from tests.conftest import indexed
from tests.ids import number
from tests.integration.test_backup_http import (
    _back_up,
    _backed_up,
    _folder,
    _home,
    _json,
    _restored,
    _state,
)
from tests.integration.test_import_http import _imported
from tests.integration.test_practice_http import ORIGIN
from tests.integration.test_questions import _three
from tests.integration.test_topic_map import PDF
from tests.presets import THROWAWAY, THROWAWAY_PRESET

WORKER = Path(__file__).parents[1] / "rag/engine_worker.py"
WITH_ENGINE = {
    "extractor_argv": [sys.executable, str(WORKER)],
    "extra_presets": [THROWAWAY_PRESET],
    "extra_engines": [THROWAWAY],
}


@asynccontextmanager
async def _studied(tmp_path, cached_models, failing=False):
    """A PDF and a note, mapped, asked about and tested on `default`. With `failing`, also a
    PDF of two pages whose second the engine's reader fails on."""
    folder = _folder(tmp_path, "notes")
    shutil.copy(PDF, folder / "slides.pdf")
    if failing:
        _two_pages(folder / "error-2.pdf")
    async with _home(tmp_path / "home", cached_models, **WITH_ENGINE) as (app, client):
        job = await indexed(client, "demo", path=str(folder))
        assert job["state"] == "succeeded", job
        await _study(app, client, failing)
        yield app, client


def _two_pages(path: Path) -> None:
    """The memory lecture's page, then the slides' second: text a PDF's reader really reads."""
    out = pypdfium2.PdfDocument.new()
    out.import_pages(pypdfium2.PdfDocument(PDF.with_name("02-memory.pdf")))
    out.import_pages(pypdfium2.PdfDocument(PDF), pages=[1])
    out.save(path)


async def _switch(client, subject="demo") -> None:
    """Builds `throwaway` and makes it the active index."""
    job = await indexed(client, subject, index="throwaway")
    assert job["state"] == "succeeded", job
    await _use(client, subject, "throwaway")


async def _use(client, subject: str, index: str) -> None:
    switched = await client.post(f"/api/subjects/{subject}/indexes/{index}/use", json={})
    assert switched.status_code == 200, switched.text


@asynccontextmanager
async def _studied_and_switched(tmp_path, cached_models, failing=False):
    async with _studied(tmp_path, cached_models, failing) as (app, client):
        await _switch(client)
        yield app, client


async def _study(app, client, failing: bool) -> None:
    """A topic for each file, questions on each, and one test."""
    asked = {"notes.md": "circular wait deadlock", "slides.pdf": "process program execution"}
    if failing:
        asked["error-2.pdf"] = "page fault resident"
    texts = {}
    for name, query in asked.items():
        found = await _json(client, "/api/subjects/demo/search", q=query)
        texts[name] = next(h["text"] for h in found["hits"] if f"/{name}#" in h["uri"] + "#")
    async with Client(app.state.mcp) as mcp:

        async def call(tool, **arguments):
            result = await mcp.call_tool(tool, {"subject": "demo", **arguments})
            return result.structured_content

        tree = [
            {"title": " ".join(w[:3]), "summary": " ".join(w[:12])}
            for w in (t.split() for t in texts.values())
        ]
        topics = (await call("submit_tree", tree=tree))["topics"]
        for topic, name in zip(topics, texts, strict=True):
            sources = (await call("topic", topic_id=topic["id"]))["sources"]
            passage = next(s for s in sources if s["relative_path"] == name)
            added = await call("submit_questions", topic_id=topic["id"], questions=_three(passage))
            assert added["rejected"] == [], added
    drawn = await _json(client, "/api/subjects/demo/test", n=20)
    answers = [
        {"question_id": q["id"], "text": "mine"}
        if q["kind"] == "open"
        else {"question_id": q["id"], "selected": [0]}
        for q in drawn["questions"]
    ]
    body = {"token": "one", "bank": drawn["bank"], "answers": answers}
    made = await client.post("/api/subjects/demo/attempts", json=body, headers=ORIGIN)
    assert made.status_code == 200, made.text


async def _read(app, client, subject="demo") -> dict:
    """`_state`, and each topic's passages as an agent gets them, with whether each has a handle.
    A course's name is written `demo`, so that two courses compare."""
    state = await _state(app, client, subject)
    async with Client(app.state.mcp) as mcp:
        outline = (await mcp.call_tool("outline", {"subject": subject})).structured_content
        state["cited"] = []
        for topic in outline["topics"]:
            read = await mcp.call_tool("topic", {"subject": subject, "topic_id": topic["id"]})
            sources = read.structured_content["sources"]
            state["cited"] += [s | {"handle": s["handle"] is not None} for s in sources]
            state.setdefault("asked", []).extend(
                q | {"id": number(q["id"])} for q in read.structured_content["questions"]
            )
    state["tree"]["subject"] = "demo"
    return json.loads(json.dumps(state).replace(f"groundly://{subject}/", "groundly://demo/"))


def _lost(value, asked_on: list[str]):
    """`value` with every citation of the PDF changed: no link and no handle, its text kept.
    A question says so too; its stem begins with the words of the passage in `asked_on`."""
    if isinstance(value, list):
        return [_lost(v, asked_on) for v in value]
    if not isinstance(value, dict):
        return value
    found = {k: _lost(v, asked_on) for k, v in value.items()}
    if "state" in found and found.get("relative_path", "").endswith(".pdf"):
        assert found["text"]
        found |= {"state": "changed", "uri": None}
        if "handle" in found:
            found["handle"] = False
    title = found.get("title")  # the map and the progress count a topic's changed questions
    if "changed_question_count" in found and any(w.startswith(title) for w in asked_on):
        found["changed_question_count"] = found["question_count"]
    if "source_changed" in found:
        if "sources" in found:  # a topic: any of its sources changed
            found["source_changed"] = any(s["state"] != "current" for s in found["sources"])
        elif any(found["stem"].startswith(words) for words in asked_on):
            found["source_changed"] = True
    return found


def _of_the_pdf(state) -> list[dict]:
    return [s for s in state["cited"] if s["relative_path"].endswith(".pdf")]


def _assert_only_the_pdf_changed(before, after, *keys) -> None:
    assert _of_the_pdf(before) and len(_of_the_pdf(before)) < len(before["cited"])
    assert {s["state"] for s in before["cited"]} == {"current"}
    asked_on = [" ".join(s["text"].split()[:12]) for s in _of_the_pdf(before)]
    for key in keys:
        assert after[key] == _lost(before, asked_on)[key], key
    return asked_on


def _answers(state) -> list:
    """The attempts' answers; their topics' figures count the questions that changed."""
    return [result["answers"] for result in state["results"]]


async def test_a_backup_of_a_switched_course_restores(tmp_path, cached_models):
    drive = tmp_path / "drive"
    async with _studied_and_switched(tmp_path, cached_models) as (app, client):
        before = await _read(app, client)
        await _backed_up(client, drive)
        assert await _read(app, client) == before
        [course] = (await _back_up(client, drive))["courses"]
        assert course["state"] == "unchanged", course
    async with _home(tmp_path / "restored", cached_models, **WITH_ENGINE) as (app, client):
        await _restored(client, drive, "demo")
        after = await _read(app, client)
    keys = ("tree", "cited", "asked", "questions", "attempts", "progress", "hits", "pages")
    asked_on = _assert_only_the_pdf_changed(before, after, *keys)
    assert before["results"] and _answers(after) == _lost(_answers(before), asked_on)


async def test_a_restored_course_is_exported_and_imported(tmp_path, cached_models):
    drive = tmp_path / "drive"
    async with _studied_and_switched(tmp_path, cached_models) as (app, client):
        before = await _read(app, client)
        await _backed_up(client, drive)
    home = tmp_path / "restored"
    async with _home(home, cached_models, **WITH_ENGINE) as (app, client):
        await _restored(client, drive, "demo")
        route = "/api/subjects/demo/export"
        prepared = await client.post(route, json={}, headers=ORIGIN)
        assert prepared.status_code == 200, prepared.text
        bundle = tmp_path / "demo.groundly"
        bundle.write_bytes((await client.get(f"/api/exports/{prepared.json()['id']}")).content)
        job = await _imported(client, bundle, name="other")
        assert job["state"] == "succeeded", job
        after = await _read(app, client, "other")
    db = sqlite3.connect(home / "subjects/demo/subject.db")
    (of_the_pdf,) = db.execute(
        "SELECT count(*) FROM evidence WHERE relative_path LIKE '%.pdf'"
    ).fetchone()
    db.close()
    assert prepared.json()["marked"] == of_the_pdf > 0
    keys = ("tree", "cited", "asked", "questions", "hits", "pages")
    _assert_only_the_pdf_changed(before, after, *keys)


async def _export(client, tmp_path, subject="demo") -> tuple[Path, dict]:
    route = f"/api/subjects/{subject}/export"
    prepared = await client.post(route, json={}, headers=ORIGIN)
    assert prepared.status_code == 200, prepared.text
    bundle = tmp_path / f"{subject}.groundly"
    bundle.write_bytes((await client.get(f"/api/exports/{prepared.json()['id']}")).content)
    return bundle, prepared.json()


def _rows(db: Path) -> dict:
    conn = sqlite3.connect(db)
    tables = [n for (n,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
    rows = {t: sorted(map(repr, conn.execute(f'SELECT * FROM "{t}"'))) for t in tables}
    conn.close()
    return rows


def _cited_in(db: Path, relative_path: str) -> int:
    conn = sqlite3.connect(db)
    query = "SELECT count(*) FROM evidence WHERE relative_path = ?"
    (found,) = conn.execute(query, (relative_path,)).fetchone()
    conn.close()
    return found


def _by_file(state) -> dict[str, set[str]]:
    """The states of each file's citations."""
    found = {}
    for source in state["cited"]:
        found.setdefault(source["relative_path"], set()).add(source["state"])
    return found


async def _drawn(client, subject="demo") -> set[int]:
    drawn = await _json(client, f"/api/subjects/{subject}/test", n=20)
    return {q["id"] for q in drawn["questions"]}


async def _asked_on(app, subject: str) -> dict[str, set[int]]:
    """The question numbers that rest on each file."""
    found = {}
    async with Client(app.state.mcp) as mcp:
        outline = (await mcp.call_tool("outline", {"subject": subject})).structured_content
        for topic in outline["topics"]:
            arguments = {"subject": subject, "topic_id": topic["id"]}
            read = (await mcp.call_tool("topic", arguments)).structured_content
            [name] = {s["relative_path"] for s in read["sources"]}
            found[name] = {number(q["id"]) for q in read["questions"]}
    return found


async def _both_gates_accept_a_held_passage(app, subject: str) -> None:
    """A topic of a passage the engine's index holds, and questions that cite it. A map is
    checked whole, so the questions of the PDFs' topics, which that index can't carry, go first."""
    async with Client(app.state.mcp) as mcp:

        async def call(tool, **arguments):
            result = await mcp.call_tool(tool, {"subject": subject, **arguments})
            return result.structured_content

        note, gone = None, []
        for topic in (await call("outline"))["topics"]:
            read = await call("topic", topic_id=topic["id"])
            if read["sources"][0]["relative_path"] == "notes.md":
                note = topic | {"summary": read["summary"]}
            else:
                gone += [q["id"] for q in read["questions"]]
        await call("remove_questions", question_ids=gone)
        tree = [
            {"id": note["id"], "title": note["title"], "summary": note["summary"]},
            {"title": "throwaway alpha", "summary": "throwaway alpha"},
        ]
        mapped = await call("submit_tree", tree=tree)
        assert mapped["accepted"], mapped
        new = next(t for t in mapped["topics"] if t["title"] == "throwaway alpha")
        source = (await call("topic", topic_id=new["id"]))["sources"][0]
        assert source["text"] == "throwaway alpha"
        added = await call("submit_questions", topic_id=new["id"], questions=_three(source))
        assert added["rejected"] == [] and added["accepted"], added


async def test_switching_to_an_engine_and_back_changes_nothing(tmp_path, cached_models):
    async with _studied(tmp_path, cached_models, failing=True) as (app, client):
        before = await _read(app, client)
        assert set(_by_file(before)) == {"notes.md", "slides.pdf", "error-2.pdf"}
        asked = await _asked_on(app, "demo")
        await _switch(client)
        during = await _read(app, client)
        cited = [s for s in during["cited"] if s["relative_path"].endswith(".pdf")]
        assert cited
        for source in cited:
            assert (source["state"], source["handle"]) == ("current", False), source
        # A citation has a link only while the active index can search its file.
        tree = await _json(client, "/api/subjects/demo/tree")
        links = {s["relative_path"]: s["uri"] for t in tree["topics"] for s in t["sources"]}
        assert links["error-2.pdf"] is None
        assert links["slides.pdf"] == "groundly://demo/notes/slides.pdf#page=1"
        assert {s["relative_path"]: s["uri"] for s in cited} == {
            name: uri for name, uri in links.items() if name.endswith(".pdf")
        }
        assert (await client.get("/s/demo/materials/notes/slides.pdf")).status_code == 200
        assert await _drawn(client) >= asked["slides.pdf"] | asked["error-2.pdf"]
        await _use(client, "demo", "default")
        after = await _read(app, client)
    for key in ("tree", "cited", "asked", "questions", "attempts", "results", "progress"):
        assert after[key] == before[key], key


async def _round_trip(client, tmp_path, subject: str, name: str) -> int:
    """Exports `subject` and imports it as `name`; how many citations the export said it marked."""
    bundle, prepared = await _export(client, tmp_path, subject)
    job = await _imported(client, bundle, name=name)
    assert job["state"] == "succeeded", job
    return prepared["marked"]


async def _said_marked(client, tmp_path, subject: str) -> int:
    """The count Share shows, which `groundly export` reads from the other route."""
    _, prepared = await _export(client, tmp_path, subject)
    downloaded = await client.get(f"/api/subjects/{subject}/export")
    assert downloaded.headers["x-groundly-marked"] == str(prepared["marked"])
    return prepared["marked"]


async def test_a_course_on_an_engine_round_trips(tmp_path, cached_models, monkeypatch):
    home = tmp_path / "home"
    db = home / "subjects/demo/subject.db"
    asked_of_rag = []
    send = httpx.ASGITransport.handle_async_request

    async def record(transport, request):
        if request.url.path.endswith("/citations"):
            asked_of_rag.append(request.content.decode())
        return await send(transport, request)

    async with _studied_and_switched(tmp_path, cached_models, failing=True) as (app, client):
        before, rows = await _read(app, client), _rows(db)
        with monkeypatch.context() as patch:
            patch.setattr(httpx.ASGITransport, "handle_async_request", record)
            bundle, prepared = await _export(client, tmp_path)
        assert asked_of_rag and not any("error-2" in body for body in asked_of_rag)
        assert prepared["marked"] == _cited_in(db, "slides.pdf") > 0
        assert prepared["unread"] == _cited_in(db, "error-2.pdf") > 0
        assert _rows(db) == rows

        job = await _imported(client, bundle, name="other")
        assert job["state"] == "succeeded", job
        after = await _read(app, client, "other")
        assert _by_file(after) == {
            "notes.md": {"current"},
            "slides.pdf": {"changed"},
            "error-2.pdf": {"removed"},
        }
        texts = [s["text"] for s in before["cited"]]
        assert [s["text"] for s in after["cited"]] == texts
        of_the_note = [s for s in before["cited"] if s["relative_path"] == "notes.md"]
        assert [s for s in after["cited"] if s["relative_path"] == "notes.md"] == of_the_note

        await _both_gates_accept_a_held_passage(app, "other")


async def test_a_run_that_holds_a_marked_text_makes_it_current(tmp_path, cached_models):
    async with _studied_and_switched(tmp_path, cached_models, failing=True) as (app, client):
        await _round_trip(client, tmp_path, "demo", "other")
        asked = await _asked_on(app, "other")
        assert not await _drawn(client, "other") & asked["slides.pdf"]
        job = await indexed(client, "other", index="default")
        assert job["state"] == "succeeded", job
        assert _by_file(await _read(app, client, "other")) == {
            "notes.md": {"current"},
            "slides.pdf": {"current"},
            "error-2.pdf": {"removed"},
        }
        assert await _drawn(client, "other") >= asked["slides.pdf"]
        await _use(client, "other", "default")  # an export takes the active index
        assert await _said_marked(client, tmp_path, "other") == 0  # the run cleared the marks


async def test_a_second_round_trip_keeps_the_marks(tmp_path, cached_models):
    async with _studied_and_switched(tmp_path, cached_models, failing=True) as (app, client):
        marked = await _round_trip(client, tmp_path, "demo", "other")
        first = await _read(app, client, "other")
        assert await _said_marked(client, tmp_path, "other") == marked > 0
        assert await _round_trip(client, tmp_path, "other", "third") == marked
        second = await _read(app, client, "third")
    assert _by_file(first)["slides.pdf"] == {"changed"}
    for key in ("tree", "cited", "asked", "questions"):
        assert second[key] == first[key], key


@pytest.mark.parametrize(
    "cause",
    [
        "Throwaway needs a Mac with Apple Silicon and macOS 14, or an NVIDIA GPU",
        "Throwaway isn't part of this install — install `groundly[research]`",
    ],
    ids=["platform", "extra"],
)
async def test_a_bundle_of_an_engine_that_cannot_run_here(tmp_path, cached_models, cause):
    async with _studied_and_switched(tmp_path, cached_models) as (app, client):
        bundle, _ = await _export(client, tmp_path)

    def version():
        raise PackageNotFoundError("throwaway")

    engine = replace(THROWAWAY, version=version, cannot_run=lambda: cause)
    home = tmp_path / "elsewhere"
    there = WITH_ENGINE | {"extra_engines": [engine]}
    async with _home(home, cached_models, **there) as (app, client):
        job = await _imported(client, bundle)
        assert job["state"] == "succeeded", job
        found = await _json(client, "/api/subjects/demo/search", q="throwaway alpha")
        assert found["hits"][0]["text"] == "throwaway alpha"
        await _both_gates_accept_a_held_passage(app, "demo")

        index = home / "subjects/demo/representations/throwaway"
        stored = _rows(home / "subjects/demo/subject.db")
        files = {p.name: p.read_bytes() for p in index.iterdir() if not p.name.endswith("-shm")}
        job = await indexed(client, "demo", index="throwaway")
        assert job["state"] == "failed" and cause in job["error"], job
        assert _rows(home / "subjects/demo/subject.db") == stored
        assert {
            p.name: p.read_bytes() for p in index.iterdir() if not p.name.endswith("-shm")
        } == files
