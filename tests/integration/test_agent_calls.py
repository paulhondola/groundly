# ruff: noqa: F401, F811
"""Each `tools/call` leaves one span: the tool, the agent's own name, the course and counts, and
nothing else of what was asked or answered.

Calls go out as plain JSON-RPC: a FastMCP client runs in Core's process here and would write
spans of its own, with the caller's words in them."""

import asyncio
import json
import sqlite3
from contextlib import closing

import httpx
import pytest
from groundly_contracts.ids import CourseId
from groundly_rag.app import create_app as create_rag
from groundly_rag.embedder import HashEmbedder
from groundly_rag.reranker import OverlapReranker
from groundly_telemetry import flush_tracing, setup_tracing, shutdown_tracing

from tests.conftest import indexed, until_jobs_traced
from tests.ids import number
from tests.integration.test_run_scope import ALL_TOOLS, _index, _issue, _serving, _topic, served
from tests.worker import FixedWorker

MODERN, LEGACY = "2026-07-28", "2025-11-25"
ACCEPT = "application/json, text/event-stream"


def _reply(response: httpx.Response) -> dict:
    body = response.text
    if response.headers.get("content-type", "").startswith("text/event-stream"):
        body = [line[5:] for line in body.splitlines() if line.startswith("data:")][-1]
    return json.loads(body)


async def call(
    client, tool, arguments, *, agent: str | None = "claude-code", headers=None, timeout=60
) -> dict:
    """One tools/call on the 2026-07-28 protocol, which has no session."""
    prefix = "io.modelcontextprotocol/"
    meta = {f"{prefix}protocolVersion": MODERN, f"{prefix}clientCapabilities": {}}
    if agent is not None:
        meta[f"{prefix}clientInfo"] = {"name": agent, "version": "1"}
    return _reply(
        await client.post(
            "/mcp",
            headers={
                "accept": ACCEPT,
                "mcp-protocol-version": MODERN,
                "mcp-method": "tools/call",
                "mcp-name": tool,
                **(headers or {}),
            },
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": tool, "arguments": arguments, "_meta": meta},
            },
            timeout=timeout,
        )
    )


async def legacy_call(client, tool, arguments, *, agent: str) -> dict:
    """One tools/call in a 2025-11-25 session, after its handshake."""

    async def post(headers, **message):
        sent = {"jsonrpc": "2.0", **message}
        return await client.post("/mcp", headers=headers, json=sent, timeout=60)

    headers = {"accept": ACCEPT}
    hello = {
        "protocolVersion": LEGACY,
        "capabilities": {},
        "clientInfo": {"name": agent, "version": "1"},
    }
    started = await post(headers, id=1, method="initialize", params=hello)
    headers |= {
        "mcp-session-id": started.headers["mcp-session-id"],
        "mcp-protocol-version": LEGACY,
    }
    await post(headers, method="notifications/initialized")
    params = {"name": tool, "arguments": arguments}
    return _reply(await post(headers, id=2, method="tools/call", params=params))


def _failed(reply: dict) -> bool:
    return "error" in reply or bool(reply["result"].get("isError"))


async def _ok(client, tool, arguments, **kwargs) -> dict:
    reply = await call(client, tool, arguments, **kwargs)
    assert not _failed(reply), reply
    return reply["result"]["structuredContent"]


@pytest.fixture
def traces(tmp_path):
    db = tmp_path / "traces.db"
    setup_tracing("groundly-server", db)
    yield db
    shutdown_tracing()


def _rows(db) -> list[sqlite3.Row]:
    if not db.exists():
        return []
    with closing(sqlite3.connect(db)) as conn:
        conn.row_factory = sqlite3.Row
        return conn.execute("select * from spans order by start_ns").fetchall()


def _tool_spans(db) -> list[tuple[sqlite3.Row, dict]]:
    return [(r, json.loads(r["attributes"])) for r in _rows(db) if r["name"].startswith("tool ")]


async def _under_their_request(db) -> None:
    """Every tool span hangs in the `POST /mcp` span that brought the call. In a session that
    request ends after its reply has arrived, so this waits for it, with tracing still on."""
    async with asyncio.timeout(30):
        while True:
            await asyncio.to_thread(flush_tracing)
            requests = {
                (r["trace_id"], r["span_id"]) for r in _rows(db) if r["name"] == "POST /mcp"
            }
            tools = _tool_spans(db)
            if tools and all((r["trace_id"], r["parent_id"]) in requests for r, _ in tools):
                return
            await asyncio.sleep(0.05)


def test_the_counts_cover_the_pinned_tools():
    from groundly_server.hosts.mcp_calls import COUNTS

    assert set(COUNTS) == ALL_TOOLS


def _past(topic_id: str) -> str:
    """An ID of the same course that names no topic."""
    given = CourseId.parse(topic_id)
    return str(CourseId(given.number + 100, given.tag))


def _open_question(passage) -> dict:
    return {
        "kind": "open",
        "stem": " ".join(passage["text"].split()[:12]),
        "reference_answer": "an answer",
        "handles": [passage["handle"]],
    }


async def _answer_written(client, subject, topic_id, question_id, text, token) -> None:
    """Take a test on the page with one written answer, which then awaits review."""
    base = f"/api/subjects/{subject}"
    drawn = (await client.get(f"{base}/test", params={"topic": number(topic_id)})).json()
    made = await client.post(
        f"{base}/attempts",
        json={
            "token": token,
            "bank": drawn["bank"],
            "topic_id": number(topic_id),
            "answers": [{"question_id": number(question_id), "text": text}],
        },
        headers={"Origin": str(client.base_url).rstrip("/")},
    )
    assert made.status_code == 200, made.text


async def test_each_tool_leaves_one_span_with_its_counts(served, traces, tmp_path):
    _app, client = served
    await _index(client, tmp_path)
    topic = await _topic(client)
    expected = []

    async def ran(tool, arguments, *, subject="demo", count=None, rejected=None):
        result = await _ok(client, tool, arguments)
        expected.append((f"tool {tool}", subject, count, rejected))
        return result

    await ran("list_subjects", {}, subject=None)
    await ran("outline", {"subject": "demo"})
    found = await _ok(client, "search", {"subject": "demo", "query": "circular wait deadlock"})
    assert found["hits"]
    expected.append(("tool search", "demo", len(found["hits"]), None))
    await ran("get_page", {"uri": found["hits"][0]["uri"]})

    absent = {"title": "Volcanoes", "summary": "magma eruption"}
    refused = await ran(
        "submit_tree", {"subject": "demo", "tree": [topic, absent]}, count=0, rejected=1
    )
    assert not refused["accepted"]
    words = found["hits"][0]["text"].split()
    child = {"title": " ".join(words[3:6]), "summary": " ".join(words[3:11])}
    tree = [{**topic, "subtopics": [child]}]
    stored = await ran("submit_tree", {"subject": "demo", "tree": tree}, count=2, rejected=0)
    topic_id = stored["topics"][0]["subtopics"][0]["id"]

    read = await ran("topic", {"subject": "demo", "topic_id": topic_id})
    good = _open_question(read["sources"][0])
    bad = {**good, "handles": ["0" * 16]}
    added = await ran(
        "submit_questions",
        {"subject": "demo", "topic_id": topic_id, "questions": [good, bad]},
        count=1,
        rejected=1,
    )
    whole = await ran(
        "submit_questions",
        {"subject": "demo", "topic_id": _past(topic_id), "questions": [good]},
        count=0,
        rejected=1,
    )
    assert [r["index"] for r in whole["rejected"]] == [None]
    question_id = added["accepted"][0]["id"]
    await ran("progress", {"subject": "demo"})

    await _answer_written(client, "demo", topic_id, question_id, "my written answer", "tab-1")
    waiting = await ran("answers_to_review", {"subject": "demo"}, count=1)
    review = {
        "answer_id": waiting["answers"][0]["answer_id"],
        "correct": True,
        "comment": "right",
    }
    await ran("review_answers", {"subject": "demo", "reviews": [review]}, count=1)
    await ran("remove_questions", {"subject": "demo", "question_ids": [question_id]}, count=1)
    await _under_their_request(traces)
    shutdown_tracing()

    spans = _tool_spans(traces)
    assert [
        (
            row["name"],
            attributes.get("groundly.subject"),
            attributes.get("groundly.count"),
            attributes.get("groundly.rejected"),
        )
        for row, attributes in spans
    ] == expected
    assert {name.removeprefix("tool ") for name, *_ in expected} == ALL_TOOLS
    for row, attributes in spans:
        assert (row["kind"], row["status"]) == ("INTERNAL", "UNSET"), row["name"]
        assert attributes["groundly.client"] == "claude-code"
        assert "groundly.outcome" not in attributes and "groundly.kind" not in attributes


async def test_an_agent_without_a_name_has_none(served, traces):
    _app, client = served
    assert not _failed(await call(client, "list_subjects", {}, agent=None))
    assert not _failed(await legacy_call(client, "list_subjects", {}, agent=""))
    assert not _failed(await legacy_call(client, "list_subjects", {}, agent="codex"))
    await _under_their_request(traces)
    shutdown_tracing()
    spans = _tool_spans(traces)
    assert [row["name"] for row, _ in spans] == ["tool list_subjects"] * 3
    assert [a.get("groundly.client") for _, a in spans] == [None, None, "codex"]


async def test_a_name_is_cleaned_and_cut(served, traces):
    _app, client = served
    for agent in ("cla\u0000ude\n\u202e-code", "a" * 1000, "\n\t"):
        assert not _failed(await call(client, "list_subjects", {}, agent=agent))
    shutdown_tracing()
    names = [a.get("groundly.client") for _, a in _tool_spans(traces)]
    assert names == ["claude-code", "a" * 64, None]


@pytest.fixture
async def gated(tmp_path, cached_models):
    """Core whose RAG holds `/search` while the gate is closed."""
    gate = asyncio.Event()
    gate.set()

    class Held(httpx.ASGITransport):
        async def handle_async_request(self, request):
            if request.url.path == "/search":
                await gate.wait()
            return await super().handle_async_request(request)

    rag_app = create_rag(
        models=cached_models,
        token="t",
        home=tmp_path / "home",
        embedder=HashEmbedder(),
        reranker=OverlapReranker(),
    )
    rag_client = httpx.AsyncClient(
        transport=Held(rag_app), base_url="http://rag", headers={"Authorization": "Bearer t"}
    )
    async with _serving(tmp_path / "home", FixedWorker(rag_client)) as (app, client):
        try:
            yield app, client, gate
        finally:
            gate.set()


@pytest.mark.parametrize(
    ("tool", "arguments", "name", "kind"),
    [
        ("search", {"subject": "nosuch", "query": "locks"}, "tool search", "SubjectNotFound"),
        ("search", {"subject": "demo", "query": ["locks"]}, "tool search", "ValidationError"),
        ("SECRET_tool", {"subject": "demo"}, "tool unknown", "NotFoundError"),
        ("search", {"subject": "demo", "query": "locks"}, "tool search", "CancelledError"),
    ],
)
async def test_a_failed_call_names_its_kind(gated, traces, tmp_path, tool, arguments, name, kind):
    _app, client, gate = gated
    await _index(client, tmp_path)
    await _topic(client)  # a search on the page's route, so the dropped one below only waits
    if kind == "CancelledError":
        gate.clear()
        with pytest.raises(httpx.ReadTimeout):
            await call(client, tool, arguments, timeout=0.5)
        async with asyncio.timeout(60):  # Core ends the span once it sees the caller gone
            while not _tool_spans(traces):
                await asyncio.to_thread(flush_tracing)
                await asyncio.sleep(0.05)
    else:
        assert _failed(await call(client, tool, arguments))
    shutdown_tracing()

    ((row, attributes),) = _tool_spans(traces)
    assert row["name"] == name
    assert row["status"].startswith("ERROR")
    assert attributes == {"groundly.client": "claude-code", "groundly.outcome": kind}


async def test_no_private_text_reaches_the_file(served, traces, tmp_path):
    _app, client = served
    folder = tmp_path / "SECRET_folder"
    (folder / "SECRET_dir").mkdir(parents=True)
    words = "zebrafish quorum ledger SECRET_body harmonica lantern"
    (folder / "SECRET_dir" / "SECRET_notes.md").write_text(f"# SECRET_heading\n\n{words}\n")
    job = await indexed(client, "course", path=str(folder))
    await until_jobs_traced(traces, job["id"])
    course = {"subject": "course"}

    async def good(tool, **arguments):
        return await _ok(client, tool, arguments)

    async def bad(tool, **arguments):
        reply = await call(client, tool, arguments)
        assert _failed(reply), (tool, reply)

    await good("list_subjects")
    await bad("list_subjects", SECRET_argument="SECRET_value")
    await good("outline", **course)
    assert (await good("outline", path="SECRET_folder/SECRET_dir", **course))["headings"]
    await bad("outline", path="SECRET_nowhere", **course)
    assert (await good("search", query="zebrafish SECRET_query", **course))["hits"]
    await bad("search", query=["SECRET_list"], **course)
    await bad("search", query="locks", k="SECRET_k", **course)
    assert await good("get_page", uri="groundly://course/SECRET_folder/SECRET_dir/SECRET_notes.md")
    await bad("get_page", uri="groundly://course/SECRET_folder/SECRET_gone.md#page=1")
    await bad("get_page", uri="SECRET_uri")

    tree = [{"title": words, "summary": words}]
    stored = await good("submit_tree", tree=tree, **course)
    assert stored["accepted"], stored
    absent = [{"title": "SECRET_absent", "summary": "SECRET_summary"}]
    assert not (await good("submit_tree", tree=absent, **course))["accepted"]
    await bad("submit_tree", tree="SECRET_tree", **course)
    topic_id = stored["topics"][0]["id"]
    read = await good("topic", topic_id=topic_id, **course)
    handle = read["sources"][0]["handle"]
    await bad("topic", topic_id="SECRET_topic", **course)
    await bad("submit_questions", topic_id="SECRET_id", questions=[], **course)
    await bad("submit_tree", tree=[{**absent[0], "id": "SECRET_id"}], **course)

    single = {
        "kind": "single",
        "stem": f"SECRET_stem {words}",
        "code": "SECRET_code = 1",
        "options": [
            {"text": "SECRET_right", "correct": True},
            {"text": "SECRET_wrong", "correct": False},
        ],
        "handles": [handle],
    }
    written = {
        "kind": "open",
        "stem": f"SECRET_open {words}",
        "reference_answer": "SECRET_reference",
        "handles": [handle],
    }
    unfounded = {**single, "stem": "SECRET_other", "handles": ["SECRET_handle"]}
    added = await good(
        "submit_questions", topic_id=topic_id, questions=[single, written, unfounded], **course
    )
    assert len(added["accepted"]) == 2 and len(added["rejected"]) == 1, added
    single_id, written_id = (a["id"] for a in added["accepted"])
    await bad("submit_questions", topic_id=topic_id, questions="SECRET_questions", **course)

    await good("progress", **course)
    await bad("progress", SECRET_extra="SECRET_value", **course)
    await _answer_written(client, "course", topic_id, written_id, "SECRET_written", "SECRET_token")
    (waiting,) = (await good("answers_to_review", **course))["answers"]
    await bad("answers_to_review", SECRET_extra="SECRET_value", **course)
    review = {"answer_id": waiting["answer_id"], "correct": True, "comment": "SECRET_comment"}
    await good("review_answers", reviews=[review], **course)
    await bad("review_answers", reviews=[review], **course)  # reviewed once, and no more
    await bad("review_answers", reviews="SECRET_reviews", **course)
    await bad("remove_questions", question_ids="SECRET_ids", **course)
    await good("remove_questions", question_ids=[single_id], **course)
    await bad("SECRET_tool", SECRET_argument="SECRET_value", **course)

    elsewhere = {
        "outline": {},
        "search": {"query": "SECRET_query"},
        "submit_tree": {"tree": tree},
        "topic": {"topic_id": "1-abcd"},
        "submit_questions": {"topic_id": "1-abcd", "questions": [single]},
        "remove_questions": {"question_ids": ["1-abcd"]},
        "progress": {},
        "answers_to_review": {},
        "review_answers": {"reviews": [review]},
    }
    for tool, arguments in elsewhere.items():
        await bad(tool, subject="SECRET_nosuch", **arguments)
    await bad("get_page", uri="groundly://SECRET_nosuch/SECRET_source/SECRET_file.md#page=1")
    shutdown_tracing()

    assert {row["name"] for row, _ in _tool_spans(traces)} == {
        f"tool {name}" for name in (*ALL_TOOLS, "unknown")
    }
    rows = _rows(traces)
    dump = repr([tuple(row) for row in rows])
    assert "SECRET" not in dump and "zebrafish" not in dump
    assert str(tmp_path) not in dump
    subjects = {json.loads(row["attributes"]).get("groundly.subject") for row in rows}
    assert subjects == {None, "course"}


async def test_a_call_that_asks_not_to_be_recorded_is(served, traces):
    _app, client = served
    trace_id = "a" * 32
    headers = {"traceparent": f"00-{trace_id}-{'b' * 16}-00"}
    assert not _failed(await call(client, "list_subjects", {}, headers=headers))
    shutdown_tracing()
    ((row, _),) = _tool_spans(traces)
    assert (row["name"], row["trace_id"]) == ("tool list_subjects", trace_id)


async def test_an_unwritable_traces_db_changes_no_answer(served, tmp_path):
    _app, client = served
    await _index(client, tmp_path)

    async def answers():
        return [
            await call(client, "search", {"subject": subject, "query": "circular wait"})
            for subject in ("demo", "nosuch")
        ]

    before = await answers()
    assert not _failed(before[0]) and _failed(before[1])
    (tmp_path / "traces.db").mkdir()
    setup_tracing("groundly-server", tmp_path / "traces.db")
    try:
        assert await answers() == before
    finally:
        shutdown_tracing()


async def test_a_fault_in_the_counts_costs_nothing(served, traces, tmp_path, monkeypatch):
    from groundly_server.hosts.mcp_calls import COUNTS

    _app, client = served
    await _index(client, tmp_path)
    arguments = {"subject": "demo", "query": "circular wait"}
    before = await call(client, "search", arguments)

    def broken(result):
        raise ValueError("a fault in the counts")

    monkeypatch.setitem(COUNTS, "search", broken)
    assert await call(client, "search", arguments) == before
    shutdown_tracing()

    (_, counted), (row, uncounted) = _tool_spans(traces)
    assert counted["groundly.count"] == len(before["result"]["structuredContent"]["hits"])
    assert uncounted == {"groundly.client": "claude-code", "groundly.subject": "demo"}
    assert row["status"] == "UNSET"


async def test_a_runs_calls_are_marked(served, traces, tmp_path):
    app, client = served
    await _index(client, tmp_path)
    tokens, token = await _issue(app, "map")
    outline = {"subject": "demo"}
    await _ok(client, "outline", outline, headers={"Authorization": f"Bearer {token}"})
    assert tokens.resolve(token).flow == "map" and not tokens.violated(token).is_set()
    refused = await call(client, "outline", outline, headers={"Authorization": "Bearer nobody"})
    assert _failed(refused), refused
    shutdown_tracing()

    (_, run), (_, stranger) = _tool_spans(traces)
    assert run == {
        "groundly.client": "claude-code",
        "groundly.kind": "run",
        "groundly.subject": "demo",
    }
    assert stranger == {
        "groundly.client": "claude-code",
        "groundly.kind": "run",
        "groundly.outcome": "RunTokenRefused",
    }
