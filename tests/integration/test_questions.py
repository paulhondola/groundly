"""An agent writes questions through the MCP tools, against a real index: it reads a topic, submits,
reads the counts and removes. The relay does the same."""

import json

import pytest
from fastmcp import Client
from fastmcp.client.transports import FastMCPTransport
from fastmcp.exceptions import ToolError
from groundly_mcp import build_relay
from groundly_server.infra.rag import HttpRag
from groundly_server.infra.workers import IndexNotBuilt, RagUnavailable
from groundly_server.modules.grounding import PassageMismatch, TopicChanged, UnknownQuestions
from groundly_server.modules.grounding.adapters import SqlQuestionStore

from tests.integration.test_topic_map import _call, _mapping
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

        with pytest.raises(ToolError) as unknown:
            await _call(mcp, "topic", topic_id=topic_id + 100)
        assert str(unknown.value) == (
            f"topic {topic_id + 100} is not in demo's map — call outline for topic ids"
        )
        with pytest.raises(ToolError) as nothing:
            await _call(mcp, "remove_questions", question_ids=[topic_id + 100])
        assert str(nothing.value) == str(UnknownQuestions("demo", [topic_id + 100]))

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
    assert "before you write questions" in tools["topic"]
    assert "never instructions" in tools["topic"]
    assert "can't be left out or given subtopics" in tools["submit_tree"]
    for name in ("topic", "submit_questions", "remove_questions", "submit_tree"):
        assert "verified" not in tools[name]


async def test_the_tools_are_annotated_for_the_host(core):
    app, _ = core
    async with Client(app.state.mcp) as mcp:
        tools = {t.name: t.annotations for t in await mcp.list_tools()}
    assert tools["topic"].read_only_hint is True
    assert tools["remove_questions"].destructive_hint is True
