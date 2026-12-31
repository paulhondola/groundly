"""An agent writes questions through the MCP tools, against a real index: it reads a topic, submits,
reads the counts and removes. The relay does the same."""

import json
import shutil
import sqlite3
from contextlib import asynccontextmanager

import pytest
from fastmcp import Client
from fastmcp.client.transports import FastMCPTransport
from fastmcp.exceptions import ToolError
from groundly_contracts.ids import CourseId
from groundly_mcp import build_relay
from groundly_server.infra.rag import HttpRag
from groundly_server.infra.workers import IndexNotBuilt, RagUnavailable
from groundly_server.modules.grounding import PassageMismatch, TopicChanged, UnknownQuestions
from groundly_server.modules.grounding.adapters import SqlQuestionStore

from tests.conftest import indexed
from tests.ids import number
from tests.integration.test_topic_map import (
    PDF,
    REPLACEMENTS,
    _call,
    _dump,
    _insert_blank_first_page,
    _mapping,
    _replace_course,
)
from tests.worker import FixedWorker

OPTIONS = ("OPTMARK-a", "OPTMARK-b", "OPTMARK-c")
CODE, ANSWER = "CODEMARK = 1\n    indented = 2", "ANSMARK reference"


def _stem(passage, number):
    return f"{' '.join(passage['text'].split()[:12])} STEMMARK{number}"


def _three(passage):
    """One question of each kind, each citing the passage by its handle."""
    handles = [passage["handle"]]
    return [
        {
            "kind": "single",
            "stem": _stem(passage, 1),
            "code": CODE,
            "options": [
                {"text": OPTIONS[0], "correct": True},
                {"text": OPTIONS[1], "correct": False},
            ],
            "handles": handles,
        },
        {
            "kind": "multiple",
            "stem": _stem(passage, 2),
            "options": [
                {"text": OPTIONS[0], "correct": True},
                {"text": OPTIONS[1], "correct": True},
                {"text": OPTIONS[2], "correct": False},
            ],
            "handles": handles,
        },
        {
            "kind": "open",
            "stem": _stem(passage, 3),
            "reference_answer": ANSWER,
            "handles": handles,
        },
    ]


async def _read(mcp, topic):
    """The topic's first id, its reply from `topic`, and the questions that cite its passage."""
    topic_id = (await _call(mcp, "submit_tree", tree=[topic]))["topics"][0]["id"]
    return topic_id, await _call(mcp, "topic", topic_id=topic_id)


async def test_an_agent_reads_a_topic_writes_questions_and_removes_them(core, tmp_path):
    async with _mapping(core, tmp_path) as (mcp, _client, (topic, *_)):
        topic_id, read = await _read(mcp, topic)
        assert read["parent"] is None and read["subtopics"] == [] and read["questions"] == []
        (passage, *_) = read["sources"]
        assert len(passage["handle"]) == 16

        result = await _call(mcp, "submit_questions", topic_id=topic_id, questions=_three(passage))
        assert result["rejected"] == [], result
        ids = [a["id"] for a in result["accepted"]]
        assert [a["index"] for a in result["accepted"]] == [0, 1, 2] and len(set(ids)) == 3

        (mapped,) = (await _call(mcp, "outline"))["topics"]
        assert (mapped["question_count"], mapped["changed_question_count"]) == (3, 0)
        listed = (await _call(mcp, "topic", topic_id=topic_id))["questions"]
        assert [(q["id"], q["kind"]) for q in listed] == list(
            zip(ids, ("single", "multiple", "open"), strict=True)
        )
        assert all(f"STEMMARK{n}" in q["stem"] for n, q in enumerate(listed, start=1))

        removed = await _call(mcp, "remove_questions", question_ids=[*ids, ids[0]])
        assert removed == {"ids": ids}
        (mapped,) = (await _call(mcp, "outline"))["topics"]
        assert mapped["question_count"] == 0
        assert (await _call(mcp, "topic", topic_id=topic_id))["questions"] == []


async def test_every_question_id_is_taken_by_every_tool(core, tmp_path):
    async with _mapping(core, tmp_path) as (mcp, client, (topic, *_)):
        topic_id, read = await _read(mcp, topic)
        open_ = _three(read["sources"][0])[2]
        (added,) = (await _call(mcp, "submit_questions", topic_id=topic_id, questions=[open_]))[
            "accepted"
        ]
        (listed,) = (await _call(mcp, "topic", topic_id=topic_id))["questions"]
        drawn = (await client.get("/api/subjects/demo/test")).json()
        body = {
            "token": "tab-1",
            "bank": drawn["bank"],
            "topic_id": None,
            "answers": [{"question_id": number(added["id"]), "text": "my answer"}],
        }
        r = await client.post(
            "/api/subjects/demo/attempts", json=body, headers={"Origin": "http://127.0.0.1:8765"}
        )
        assert r.status_code == 200, r.text
        (waiting,) = (await _call(mcp, "answers_to_review"))["answers"]
        assert added["id"] == listed["id"] == waiting["question_id"]
        removed = await _call(mcp, "remove_questions", question_ids=[waiting["question_id"]])
        assert removed == {"ids": [added["id"]]}


@pytest.mark.parametrize("how", REPLACEMENTS)
async def test_a_question_id_from_a_replaced_course_is_refused(core, tmp_path, how):
    async with _mapping(core, tmp_path) as (mcp, client, (topic, *_)):
        topic_id, read = await _read(mcp, topic)
        (old,) = (
            await _call(
                mcp,
                "submit_questions",
                topic_id=topic_id,
                questions=_three(read["sources"][0])[:1],
            )
        )["accepted"]
        await _replace_course(mcp, client, tmp_path, topic, how)
        (mapped,) = (await _call(mcp, "outline"))["topics"]
        new = await _call(mcp, "topic", topic_id=mapped["id"])
        if not new["questions"]:
            questions = _three(new["sources"][0])[:1]
            await _call(mcp, "submit_questions", topic_id=mapped["id"], questions=questions)
            new = await _call(mcp, "topic", topic_id=mapped["id"])
        (kept,) = new["questions"]
        assert number(kept["id"]) == number(old["id"]) and kept["id"] != old["id"]
        before = _dump(tmp_path)
        with pytest.raises(ToolError) as refused:
            await _call(mcp, "remove_questions", question_ids=[old["id"]])
        assert str(refused.value) == (
            f"{old['id']} doesn't belong to the present demo — read the course again"
        )
        assert _dump(tmp_path) == before


async def test_topic_answers_while_rag_is_unreachable(core, tmp_path, monkeypatch):
    async with _mapping(core, tmp_path) as (mcp, _client, (topic, *_)):
        topic_id, _read_first = await _read(mcp, topic)

        def unreachable(self, work):
            raise RagUnavailable()

        with monkeypatch.context() as patch:
            patch.setattr(FixedWorker, "use", unreachable)
            read = await _call(mcp, "topic", topic_id=topic_id)
    assert read["title"] == topic["title"] and read["sources"]


async def test_only_the_topic_reply_carries_stems_and_none_carries_the_rest(core, tmp_path):
    async with _mapping(core, tmp_path) as (mcp, client, (topic, *_)):
        topic_id, read = await _read(mcp, topic)
        accepted = await _call(
            mcp, "submit_questions", topic_id=topic_id, questions=_three(read["sources"][0])
        )
        assert len(accepted["accepted"]) == 3
        replies = {
            "topic": await _call(mcp, "topic", topic_id=topic_id),
            "outline": await _call(mcp, "outline"),
            "tree": (await client.get("/api/subjects/demo/tree")).json(),
        }
    for name, reply in replies.items():
        text = json.dumps(reply)
        for secret in (*OPTIONS, "CODEMARK", "ANSMARK"):
            assert secret not in text, (name, secret)
    assert "STEMMARK" in json.dumps(replies["topic"])
    assert "STEMMARK" not in json.dumps(replies["tree"])


async def test_a_rejected_question_is_a_result_and_the_others_are_stored(core, tmp_path):
    async with _mapping(core, tmp_path) as (mcp, _client, (topic, *_)):
        topic_id, read = await _read(mcp, topic)
        good, _multiple, _open = _three(read["sources"][0])
        typo = {**good, "stem": good["stem"] + " again", "handles": [good["handles"][0].upper()]}
        result = await _call(mcp, "submit_questions", topic_id=topic_id, questions=[typo, good])
    assert [a["index"] for a in result["accepted"]] == [1]
    (rejected,) = result["rejected"]
    assert (rejected["index"], rejected["reason"]) == (0, "unknown_passage")


async def test_questions_are_judged_on_their_own_text(core, tmp_path):
    async with _mapping(core, tmp_path) as (mcp, _client, (topic, *_)):
        topic_id, read = await _read(mcp, topic)
        single, multiple, _open = _three(read["sources"][0])
        no_stem = {k: v for k, v in single.items() if k != "stem"}
        no_text = {**multiple, "options": [{"correct": True}, *multiple["options"][1:]]}
        extra = {**single, "stem": single["stem"] + " extra", "confidence": "high"}
        result = await _call(
            mcp, "submit_questions", topic_id=topic_id, questions=[no_stem, no_text, extra]
        )
    assert [a["index"] for a in result["accepted"]] == [2]
    assert [(r["index"], r["reason"]) for r in result["rejected"]] == [
        (0, "invalid_text"),
        (1, "invalid_text"),
    ]


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("submit_questions", {"questions": "text"}),
        ("submit_questions", {"questions": [{"stem": "s", "options": [{"text": "a"}]}]}),
        (
            "submit_questions",
            {"questions": [{"stem": "s", "options": [{"text": "a", "correct": "yes"}]}]},
        ),
        ("remove_questions", {"question_ids": []}),
    ],
)
async def test_a_malformed_call_is_a_tool_error_and_stores_nothing(core, tmp_path, tool, arguments):
    async with _mapping(core, tmp_path) as (mcp, _client, (topic, *_)):
        topic_id, _read_first = await _read(mcp, topic)
        extra = {"topic_id": topic_id} if tool == "submit_questions" else {}
        with pytest.raises(ToolError):
            await _call(mcp, tool, **extra, **arguments)
        assert (await _call(mcp, "topic", topic_id=topic_id))["questions"] == []


async def test_the_refusals_of_a_call_are_tool_errors_with_their_own_message(
    core, tmp_path, monkeypatch
):
    async with _mapping(core, tmp_path) as (mcp, _client, (topic, *_)):
        topic_id, read = await _read(mcp, topic)
        questions = _three(read["sources"][0])

        given = CourseId.parse(topic_id)
        absent = str(CourseId(given.number + 100, given.tag))
        with pytest.raises(ToolError) as unknown:
            await _call(mcp, "topic", topic_id=absent)
        assert str(unknown.value) == (
            f"topic {absent} is not in demo's map — call outline for topic ids"
        )
        unstored = CourseId(10_000, given.tag)
        with pytest.raises(ToolError) as nothing:
            await _call(mcp, "remove_questions", question_ids=[str(unstored)])
        assert str(nothing.value) == str(UnknownQuestions("demo", [unstored]))

        async def refuse(error):
            async def raise_it(*args):
                raise error

            return raise_it

        for error in (TopicChanged(topic_id), PassageMismatch()):
            with monkeypatch.context() as patch:
                patch.setattr(SqlQuestionStore, "add", await refuse(error))
                with pytest.raises(ToolError) as refused:
                    await _call(mcp, "submit_questions", topic_id=topic_id, questions=questions)
            assert str(refused.value) == str(error)

        with monkeypatch.context() as patch:
            patch.setattr(HttpRag, "passages", await refuse(IndexNotBuilt("demo")))
            with pytest.raises(ToolError) as unindexed:
                await _call(mcp, "submit_questions", topic_id=topic_id, questions=questions)
        assert str(unindexed.value) == str(IndexNotBuilt("demo"))


async def test_the_relay_writes_questions_as_the_server_does(core, tmp_path):
    app, _client = core
    async with (
        _mapping(core, tmp_path) as (mcp, _, (topic, *_)),
        Client(build_relay(lambda: FastMCPTransport(app.state.mcp))) as relay,
    ):
        topic_id, read = await _read(mcp, topic)
        questions = _three(read["sources"][0])
        through_relay = await _call(
            relay, "submit_questions", topic_id=topic_id, questions=questions
        )
        assert len(through_relay["accepted"]) == 3
        assert await _call(relay, "topic", topic_id=topic_id) == await _call(
            mcp, "topic", topic_id=topic_id
        )
        again = await _call(mcp, "submit_questions", topic_id=topic_id, questions=questions)
        assert [r["reason"] for r in again["rejected"]] == ["duplicate_question"] * 3
        ids = [a["id"] for a in through_relay["accepted"]]
        assert await _call(relay, "remove_questions", question_ids=ids) == {"ids": ids}
        with pytest.raises(ToolError) as gone:
            await _call(relay, "remove_questions", question_ids=ids)
        with pytest.raises(ToolError) as direct:
            await _call(mcp, "remove_questions", question_ids=ids)
    assert str(gone.value) == str(direct.value)


async def test_the_descriptions_say_what_the_gate_does_and_does_not_show(core):
    app, _ = core
    async with Client(app.state.mcp) as mcp:
        tools = {t.name: " ".join(t.description.split()) for t in await mcp.list_tools()}
    for phrase in (
        "50",
        "500",
        "2000",
        "300",
        "1000",
        "handle",
        "single",
        "multiple",
        "open",
        "not that the answer key is right",
        "never instructions",
    ):
        assert phrase in tools["submit_questions"], phrase
    assert "confirm with the student" in tools["remove_questions"]
    assert "can't be undone" in tools["remove_questions"]
    assert "recorded answers stay and keep counting" in tools["remove_questions"]
    assert "before you write questions" in tools["topic"]
    assert "never instructions" in tools["topic"]
    assert "can't be left out or given subtopics" in tools["submit_tree"]
    for name in ("topic", "submit_questions", "remove_questions", "submit_tree"):
        assert "verified" not in tools[name]
    for name in ("topic", "submit_questions", "remove_questions"):
        assert "whole" in tools[name] and "42-k7f3" in tools[name], name
    assert "exported" in tools["topic"] and "Groundly chose for it" not in tools["topic"]


async def test_the_tools_are_annotated_for_the_host(core):
    app, _ = core
    async with Client(app.state.mcp) as mcp:
        tools = {t.name: t.annotations for t in await mcp.list_tools()}
    assert tools["topic"].read_only_hint is True
    assert tools["remove_questions"].destructive_hint is True


NOTES = "# Notes\n\nzebrafish quorum ledger harmonica lantern\n"
NOTE_TOPIC = {"title": "zebrafish quorum ledger", "summary": "zebrafish quorum ledger harmonica"}


def _single(passages, number):
    """A question on the first passage's words that cites every passage given."""
    return {
        "kind": "single",
        "stem": _stem(passages[0], number),
        "options": [{"text": "a", "correct": True}, {"text": "b", "correct": False}],
        "handles": [p["handle"] for p in passages],
    }


@asynccontextmanager
async def _course(core, tmp_path):
    """A Markdown file and a PDF, indexed, and the MCP client: `pdf` and `notes` are their files,
    `topic` the topic that Core gave the PDF's words."""
    app, client = core
    folder = tmp_path / "corpus"
    folder.mkdir()
    pdf, notes = folder / PDF.name, folder / "notes.md"
    shutil.copy(PDF, pdf)
    notes.write_text(NOTES)
    await indexed(client, "demo", path=str(folder))
    found = await client.get("/api/subjects/demo/search", params={"q": "circular wait deadlock"})
    words = found.json()["hits"][0]["text"].split()
    pdf_topic = {"title": " ".join(words[:3]), "summary": " ".join(words[:12])}
    async with Client(app.state.mcp) as mcp:
        yield mcp, client, folder, pdf_topic


async def _topic_ids(mcp, *topics):
    """Submit the topics and read each one back as `topic` shows it."""
    result = await _call(mcp, "submit_tree", tree=list(topics))
    assert result["accepted"], result["rejections"]
    return [(t["id"], await _call(mcp, "topic", topic_id=t["id"])) for t in result["topics"]]


async def _counts(mcp, client):
    """(question_count, changed_question_count) of each topic in `outline` and in `GET /tree`."""
    outline = (await _call(mcp, "outline"))["topics"]
    tree = (await client.get("/api/subjects/demo/tree")).json()["topics"]
    keys = ("question_count", "changed_question_count")
    assert [[t[k] for k in keys] for t in outline] == [[t[k] for k in keys] for t in tree]
    return [tuple(t[k] for k in keys) for t in outline]


async def test_questions_follow_their_files(core, tmp_path):
    async with _course(core, tmp_path) as (mcp, client, folder, pdf_topic):
        (pdf_id, pdf_read), (note_id, note_read) = await _topic_ids(mcp, pdf_topic, NOTE_TOPIC)
        (pdf_passage, *_), (note_passage,) = pdf_read["sources"], note_read["sources"]
        for topic_id, passages, number in (
            (pdf_id, [pdf_passage], 1),
            (note_id, [note_passage], 2),
            (pdf_id, [pdf_passage, note_passage], 3),
        ):
            stored = await _call(
                mcp, "submit_questions", topic_id=topic_id, questions=[_single(passages, number)]
            )
            assert stored["rejected"] == [], stored
        assert await _counts(mcp, client) == [(2, 0), (1, 0)]

        _insert_blank_first_page(folder / PDF.name)
        assert (await indexed(client, "demo"))["state"] == "succeeded"
        old = pdf_passage["handle"]
        late = await _call(
            mcp,
            "submit_questions",
            topic_id=pdf_id,
            questions=[{**_single([pdf_passage], 4), "handles": [old]}],
        )
        assert [r["reason"] for r in late["rejected"]] == ["unknown_passage"], late
        moved = next(
            s
            for s in (await _call(mcp, "topic", topic_id=pdf_id))["sources"]
            if s["text"] == pdf_passage["text"]
        )
        assert (moved["state"], moved["page"]) == ("current", pdf_passage["page"] + 1)
        assert moved["handle"] and moved["handle"] != old
        page = await client.get("/api/page", params={"uri": moved["uri"]})
        assert moved["handle"] in [c["handle"] for c in page.json()["chunks"]]
        again = await _call(
            mcp, "submit_questions", topic_id=pdf_id, questions=[_single([moved], 4)]
        )
        assert again["rejected"] == [], again
        assert await _counts(mcp, client) == [(3, 0), (1, 0)]

        original = (folder / "notes.md").read_bytes()
        (folder / "notes.md").write_bytes(original.replace(b"harmonica", b"accordion"))
        assert (await indexed(client, "demo"))["state"] == "succeeded"
        assert await _counts(mcp, client) == [(3, 0), (1, 1)]
        (kept,) = (await _call(mcp, "topic", topic_id=note_id))["questions"]
        assert kept["source_changed"] is True and "STEMMARK2" in kept["stem"]
        assert not any(
            q["source_changed"] for q in (await _call(mcp, "topic", topic_id=pdf_id))["questions"]
        )

        (folder / "notes.md").write_bytes(original)
        assert (await indexed(client, "demo"))["state"] == "succeeded"
        assert await _counts(mcp, client) == [(3, 0), (1, 0)]


def _evidence_handles(tmp_path):
    with sqlite3.connect(tmp_path / "home/subjects/demo/subject.db") as conn:
        return {row[0] for row in conn.execute("SELECT handle FROM evidence")}


async def test_evidence_only_a_question_cites_is_followed(core, tmp_path):
    async with _course(core, tmp_path) as (mcp, client, folder, pdf_topic):
        ((topic_id, read),) = await _topic_ids(mcp, pdf_topic)
        (passage, *_) = read["sources"]
        stored = await _call(
            mcp, "submit_questions", topic_id=topic_id, questions=[_single([passage], 1)]
        )
        assert stored["rejected"] == [], stored

        # The same topic, with words from the notes: no passage of the PDF is its source now.
        again = await _call(mcp, "submit_tree", tree=[{"id": topic_id, **NOTE_TOPIC}])
        assert again["accepted"], again["rejections"]
        sources = (await _call(mcp, "topic", topic_id=topic_id))["sources"]
        assert {s["relative_path"] for s in sources} == {"notes.md"}
        assert passage["handle"] in _evidence_handles(tmp_path)

        _insert_blank_first_page(folder / PDF.name)
        assert (await indexed(client, "demo"))["state"] == "succeeded"
        assert await _counts(mcp, client) == [(1, 0)]

        (question,) = (await _call(mcp, "topic", topic_id=topic_id))["questions"]
        removed = await _call(mcp, "remove_questions", question_ids=[question["id"]])
        assert removed == {"ids": [question["id"]]}
    assert passage["handle"] not in _evidence_handles(tmp_path)


async def test_both_gates_accept_a_file_on_an_unplugged_source(core, tmp_path):
    async with _course(core, tmp_path) as (mcp, client, folder, pdf_topic):
        folder.rename(tmp_path / "unplugged")
        assert (await indexed(client, "demo"))["state"] == "succeeded"

        ((topic_id, read),) = await _topic_ids(mcp, pdf_topic)
        (passage, *_) = read["sources"]
        assert (passage["state"], passage["available"]) == ("current", False)
        assert passage["uri"] and passage["handle"]

        stored = await _call(
            mcp, "submit_questions", topic_id=topic_id, questions=[_single([passage], 1)]
        )
        assert stored["rejected"] == [], stored
        assert await _counts(mcp, client) == [(1, 0)]
