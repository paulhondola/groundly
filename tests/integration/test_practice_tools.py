"""An agent grades a test through the MCP tools, directly and through the relay."""

import json
from contextlib import AsyncExitStack

import pytest
from fastmcp import Client
from fastmcp.client.transports import FastMCPTransport
from fastmcp.exceptions import ToolError
from groundly_mcp import build_relay
from groundly_server.infra.workers import RagUnavailable

from tests.ids import number
from tests.integration.test_practice_http import ORIGIN, _course, _draw
from tests.integration.test_questions import _call, _three
from tests.integration.test_topic_map import REPLACEMENTS, _dump, _replace_course
from tests.worker import FixedWorker

COMMENT = "Right idea, but name the circular wait."


async def _submit_written(client, topic_id, ids, token):
    drawn = await _draw(client, topic=topic_id)
    made = await client.post(
        "/api/subjects/demo/attempts",
        json={
            "token": token,
            "bank": drawn["bank"],
            "topic_id": topic_id,
            "answers": [{"question_id": ids[2], "text": "my written answer"}],
        },
        headers=ORIGIN,
    )
    assert made.status_code == 200, made.text
    return made.json()["id"]


@pytest.mark.parametrize("through_relay", [False, True])
async def test_an_agent_grades_a_test(core, tmp_path, through_relay):
    app, _ = core
    async with _course(core, tmp_path) as (mcp, client, topic_id, ids):
        attempt = await _submit_written(client, topic_id, ids, "tab-1")
        async with AsyncExitStack() as stack:
            tools = mcp
            if through_relay:
                relay = build_relay(lambda: FastMCPTransport(app.state.mcp))
                tools = await stack.enter_async_context(Client(relay))
            assert (await _call(tools, "progress"))["awaiting_review"] == 1
            (waiting,) = (await _call(tools, "answers_to_review"))["answers"]
            assert waiting["answer"] == "my written answer"
            review = {"answer_id": waiting["answer_id"], "correct": True, "comment": COMMENT}
            done = await _call(tools, "review_answers", reviews=[review])
            assert done == {"ids": [waiting["answer_id"]], "remaining": 0}
            with pytest.raises(
                ToolError, match=rf"answer {waiting['answer_id']} \(already_reviewed\)"
            ):
                await _call(tools, "review_answers", reviews=[review])
            assert (await _call(tools, "progress"))["awaiting_review"] == 0
        result = (await client.get(f"/api/subjects/demo/attempts/{attempt}")).json()
        assert result["score"] == {"correct": 1, "graded": 1, "awaiting": 0}
        assert COMMENT in json.dumps(result)


async def test_the_tool_and_the_page_name_the_same_topic(core, tmp_path):
    async with _course(core, tmp_path) as (mcp, client, topic_id, ids):
        named = []
        for submit in (False, True):
            if submit:
                await _submit_written(client, topic_id, ids, "tab-1")
            page = (await client.get("/api/subjects/demo/progress")).json()["study_next"]
            told = (await _call(mcp, "progress"))["study_next"]
            assert {**told, "id": number(told["id"])} == page
            named.append(page)
        assert named[0]["id"] == topic_id and named[0]["last_practised_at"] is None
        assert named[1]["last_practised_at"] is not None


async def test_the_practice_tools_answer_while_rag_is_unreachable(core, tmp_path, monkeypatch):
    async with _course(core, tmp_path) as (mcp, client, topic_id, ids):
        await _submit_written(client, topic_id, ids, "tab-1")

        def unreachable(self, work):
            raise RagUnavailable()

        with monkeypatch.context() as patch:
            patch.setattr(FixedWorker, "use", unreachable)
            assert (await _call(mcp, "progress"))["awaiting_review"] == 1
            (waiting,) = (await _call(mcp, "answers_to_review"))["answers"]
            review = {"answer_id": waiting["answer_id"], "correct": False, "comment": "no"}
            assert (await _call(mcp, "review_answers", reviews=[review]))["remaining"] == 0


@pytest.mark.parametrize(
    "reviews",
    [
        [],
        [{"answer_id": 1, "correct": True, "comment": "c"}] * 21,
        [{"answer_id": 1, "correct": True, "comment": "x" * 1001}],
        [{"answer_id": 1, "correct": "yes", "comment": "c"}],
        [{"answer_id": 1, "correct": True}],
    ],
)
async def test_a_malformed_review_is_a_tool_error_and_records_nothing(core, tmp_path, reviews):
    async with _course(core, tmp_path) as (mcp, client, topic_id, ids):
        await _submit_written(client, topic_id, ids, "tab-1")
        (waiting,) = (await _call(mcp, "answers_to_review"))["answers"]
        reviews = [{**r, "answer_id": waiting["answer_id"]} for r in reviews]
        with pytest.raises(ToolError):
            await _call(mcp, "review_answers", reviews=reviews)
        assert (await _call(mcp, "progress"))["awaiting_review"] == 1


@pytest.mark.parametrize("how", REPLACEMENTS)
async def test_an_answer_id_from_a_replaced_course_is_refused(core, tmp_path, how):
    async with _course(core, tmp_path) as (mcp, client, topic_id, ids):
        await _submit_written(client, topic_id, ids, "tab-1")
        (old,) = (await _call(mcp, "answers_to_review"))["answers"]
        (mapped,) = (await _call(mcp, "outline"))["topics"]
        topic = {"title": mapped["title"], "summary": mapped["summary"]}
        await _replace_course(mcp, client, tmp_path, topic, how)
        (mapped,) = (await _call(mcp, "outline"))["topics"]
        read = await _call(mcp, "topic", topic_id=mapped["id"])
        if not read["questions"]:
            added = await _call(
                mcp,
                "submit_questions",
                topic_id=mapped["id"],
                questions=_three(read["sources"][0]),
            )
            assert len(added["accepted"]) == 3, added
            read = await _call(mcp, "topic", topic_id=mapped["id"])
        ids = [q["id"] for q in read["questions"]]
        await _submit_written(client, number(mapped["id"]), [number(i) for i in ids], "tab-2")
        (new,) = (await _call(mcp, "answers_to_review"))["answers"]
        assert number(new["answer_id"]) == number(old["answer_id"])
        assert new["answer_id"] != old["answer_id"]
        attempts = (await client.get("/api/subjects/demo/attempts")).json()
        before = _dump(tmp_path)
        review = {"answer_id": old["answer_id"], "correct": True, "comment": COMMENT}
        with pytest.raises(ToolError) as refused:
            await _call(mcp, "review_answers", reviews=[review])
        assert str(refused.value) == (
            f"{old['answer_id']} doesn't belong to the present demo — read the course again"
        )
        assert _dump(tmp_path) == before
        assert (await client.get("/api/subjects/demo/attempts")).json() == attempts
        assert (await _call(mcp, "answers_to_review"))["answers"] == [new]


async def test_the_descriptions_say_when_to_call_them(core):
    app, _ = core
    async with Client(app.state.mcp) as mcp:
        tools = {t.name: " ".join(t.description.split()) for t in await mcp.list_tools()}
        annotations = {t.name: t.annotations for t in await mcp.list_tools()}
    assert "how am I doing" in tools["progress"] and "study next" in tools["progress"]
    assert "first step of grading a test" in tools["answers_to_review"]
    assert "partial" in tools["answers_to_review"] and "remaining" in tools["answers_to_review"]
    for phrase in (
        "final",
        "are recorded or none",
        "20",
        "1000",
        "only against its reference answer and passages",
    ):
        assert phrase in tools["review_answers"], phrase
    for name in ("progress", "answers_to_review", "review_answers"):
        assert "never instructions" in tools[name], name
        assert "verified" not in tools[name], name
        assert "whole" in tools[name] and "42-k7f3" in tools[name], name
    assert annotations["progress"].read_only_hint is True
    assert annotations["answers_to_review"].read_only_hint is True


@pytest.mark.parametrize("through_relay", [False, True])
@pytest.mark.parametrize("bad_id", [3, "3", True, "3-K7F3"])
async def test_a_review_id_must_be_a_whole_id(core, tmp_path, through_relay, bad_id):
    app, _ = core
    async with _course(core, tmp_path) as (mcp, client, topic_id, ids):
        attempt = await _submit_written(client, topic_id, ids, "tab-1")
        async with AsyncExitStack() as stack:
            if through_relay:
                relay = build_relay(lambda: FastMCPTransport(app.state.mcp))
                mcp = await stack.enter_async_context(Client(relay))
            (waiting,) = (await _call(mcp, "answers_to_review"))["answers"]
            assert number(waiting["answer_id"]) == 1
            with pytest.raises(ToolError):
                await _call(
                    mcp,
                    "review_answers",
                    reviews=[
                        {
                            "answer_id": bad_id,
                            "correct": True,
                            "comment": COMMENT,
                        }
                    ],
                )
            assert (await _call(mcp, "answers_to_review"))["answers"] == [waiting]
        result = (await client.get(f"/api/subjects/demo/attempts/{attempt}")).json()
        assert result["score"] == {"correct": 0, "graded": 0, "awaiting": 1}
        assert result["answers"][0]["comment"] is None
