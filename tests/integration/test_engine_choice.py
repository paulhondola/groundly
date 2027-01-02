"""A course on an engine that reads its PDF with other words, carried to another place."""

import json
import shutil
import sqlite3
import sys
from contextlib import asynccontextmanager
from pathlib import Path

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
async def _studied_and_switched(tmp_path, cached_models):
    """A PDF and a note, mapped, asked about and tested on `default`, then switched."""
    folder = _folder(tmp_path, "notes")
    shutil.copy(PDF, folder / "slides.pdf")
    async with _home(tmp_path / "home", cached_models, **WITH_ENGINE) as (app, client):
        job = await indexed(client, "demo", path=str(folder))
        assert job["state"] == "succeeded", job
        await _study(app, client)
        job = await indexed(client, "demo", index="throwaway")
        assert job["state"] == "succeeded", job
        switched = await client.post("/api/subjects/demo/indexes/throwaway/use", json={})
        assert switched.status_code == 200, switched.text
        yield app, client


async def _study(app, client) -> None:
    """A topic for the PDF and one for the note, questions on each, and one test."""
    note = await _json(client, "/api/subjects/demo/search", q="circular wait deadlock")
    pdf = await _json(client, "/api/subjects/demo/search", q="process program execution")
    texts = {}
    for suffix, found in ((".md", note), (".pdf", pdf)):
        texts[suffix] = next(h["text"] for h in found["hits"] if f"{suffix}#" in h["uri"] + "#")
    async with Client(app.state.mcp) as mcp:

        async def call(tool, **arguments):
            result = await mcp.call_tool(tool, {"subject": "demo", **arguments})
            return result.structured_content

        tree = [
            {"title": " ".join(w[:3]), "summary": " ".join(w[:12])}
            for w in (t.split() for t in texts.values())
        ]
        topics = (await call("submit_tree", tree=tree))["topics"]
        for topic, suffix in zip(topics, texts, strict=True):
            sources = (await call("topic", topic_id=topic["id"]))["sources"]
            passage = next(s for s in sources if s["relative_path"].endswith(suffix))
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
