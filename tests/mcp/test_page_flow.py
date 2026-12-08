"""Tests for flow-scoped stdio MCP server, subject locks, outcome side-channel, and CLI flags."""

import json
import os
import subprocess
import sys

import pytest
from fastmcp import Client, FastMCP
from fastmcp.exceptions import ToolError
from typer.testing import CliRunner

from groundly.cli import app
from groundly.mcp.page_flow import FLOW_TOOLS, create_page_flow_server
from tests.conftest import seed_course


@pytest.fixture
def seeded_two_subjects(monkeypatch, tmp_path):
    monkeypatch.setenv("GROUNDLY_HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir()
    seed_course("os", filename="slides.pdf")
    seed_course("net", filename="slides.pdf")
    return ("os", "net")


def test_flow_tool_surfaces_match_spec():
    assert FLOW_TOOLS == {
        "map": ("outline", "get_page", "search", "submit_tree"),
        "write": ("list_subjects", "progress", "topic", "search", "get_page", "submit_questions"),
        "grade": ("review_answers", "get_page"),
    }


async def test_write_flow_locks_subjects_and_filters_list_subjects(seeded_two_subjects, tmp_path):
    outcome = tmp_path / "outcomes.jsonl"
    srv = create_page_flow_server("write", "os", outcome_file=outcome)
    async with Client(srv) as client:
        tools = {t.name for t in await client.list_tools()}
        assert tools == set(FLOW_TOOLS["write"])
        listed = await client.call_tool("list_subjects", {})
        assert [row["subject"] for row in listed.data] == ["os"]
        with pytest.raises(ToolError, match="selected subject"):
            await client.call_tool("progress", {"subject": "net"})
        with pytest.raises(ToolError, match="selected subject"):
            await client.call_tool("get_page", {"uri": "groundly://net/slides.pdf#page=1"})
    rows = [json.loads(line) for line in outcome.read_text().splitlines()]
    assert rows[0]["tool"] == "list_subjects" and rows[0]["is_error"] is False
    assert (os.stat(outcome).st_mode & 0o777) == 0o600


async def test_write_flow_locks_remaining_tools_and_logs_tool_errors(seeded_two_subjects, tmp_path):
    outcome = tmp_path / "outcomes.jsonl"
    srv = create_page_flow_server("write", "os", outcome_file=outcome)
    async with Client(srv) as client:
        with pytest.raises(ToolError, match="selected subject"):
            await client.call_tool("topic", {"subject": "net", "topic_id": 1})
        with pytest.raises(ToolError, match="selected subject"):
            await client.call_tool("search", {"subject": "net", "query": "deadlock"})
        with pytest.raises(ToolError, match="selected subject"):
            await client.call_tool(
                "submit_questions", {"subject": "net", "topic_id": 1, "questions": []}
            )
        with pytest.raises(ToolError, match="not in os's map"):
            await client.call_tool("topic", {"subject": "os", "topic_id": 999})
        ok = await client.call_tool("progress", {"subject": "os"})
        assert ok.data == []

    rows = [json.loads(line) for line in outcome.read_text().splitlines()]
    assert len({row["execution_id"] for row in rows}) == len(rows)
    assert all(isinstance(row["execution_id"], str) and row["execution_id"] for row in rows)
    assert rows[-2]["tool"] == "topic"
    assert rows[-2]["is_error"] is True
    assert "999" in rows[-2]["result"]
    assert {k: v for k, v in rows[-1].items() if k != "execution_id"} == {
        "tool": "progress",
        "is_error": False,
        "result": None,
    }


async def test_page_flow_logs_validation_errors_and_strips_read_payloads(
    seeded_two_subjects, tmp_path
):
    from groundly.agents import quiz
    from groundly.core.paths import subject_dir
    from groundly.core.progress import ProgressStore
    from groundly.core.store import QuestionWrite, SubjectStore, TopicWrite

    store = SubjectStore(subject_dir("os") / "store.db")
    progress_store = ProgressStore(subject_dir("os") / "progress.db")
    chunk_id = store.material_chunks("slides.pdf")[0]["chunk_id"]
    store.replace_tree([TopicWrite(None, "Locks", "Locking", [chunk_id])])
    topic_id = store.tree()[0]["id"]
    (qid,) = store.add_questions(
        topic_id,
        [
            QuestionWrite(
                "open", "Explain mutexes.", None, "Secret reference answer.", [], [chunk_id]
            )
        ],
    )
    quiz.submit_attempt(
        store,
        progress_store,
        "tok-12345678",
        None,
        [{"question_id": qid, "text": "Student secret answer."}],
    )

    outcome_write = tmp_path / "write-outcomes.jsonl"
    write_srv = create_page_flow_server("write", "os", outcome_file=outcome_write)
    async with Client(write_srv) as client:
        with pytest.raises(ToolError, match="int_parsing"):
            await client.call_tool("topic", {"subject": "os", "topic_id": "not-an-int"})
        await client.call_tool("get_page", {"uri": "groundly://os/slides.pdf#page=1"})

    write_rows = [json.loads(line) for line in outcome_write.read_text().splitlines()]
    assert len({row["execution_id"] for row in write_rows}) == len(write_rows)
    assert all(isinstance(row["execution_id"], str) and row["execution_id"] for row in write_rows)
    assert write_rows[0]["tool"] == "topic" and write_rows[0]["is_error"] is True
    assert "int_parsing" in write_rows[0]["result"]
    assert {k: v for k, v in write_rows[1].items() if k != "execution_id"} == {
        "tool": "get_page",
        "is_error": False,
        "result": None,
    }

    outcome_grade = tmp_path / "grade-outcomes.jsonl"
    grade_srv = create_page_flow_server("grade", "os", outcome_file=outcome_grade)
    async with Client(grade_srv) as client:
        pending = await client.call_tool("review_answers", {"subject": "os"})
        answer_id = pending.data["awaiting"][0]["answer_id"]
        await client.call_tool(
            "review_answers",
            {
                "subject": "os",
                "reviews": [{"answer_id": answer_id, "correct": True, "comment": "Good."}],
            },
        )

    grade_text = outcome_grade.read_text()
    assert "Student secret answer." not in grade_text
    assert "Secret reference answer." not in grade_text
    grade_rows = [json.loads(line) for line in grade_text.splitlines()]
    assert len({row["execution_id"] for row in grade_rows}) == len(grade_rows)
    assert all(isinstance(row["execution_id"], str) and row["execution_id"] for row in grade_rows)
    assert [{k: v for k, v in row.items() if k != "execution_id"} for row in grade_rows] == [
        {"tool": "review_answers", "is_error": False, "result": None},
        {"tool": "review_answers", "is_error": False, "result": {"recorded": [answer_id]}},
    ]


async def test_map_flow_injects_if_unmapped_and_grade_locks_subject(seeded_two_subjects):
    map_srv = create_page_flow_server("map", "os")
    grade_srv = create_page_flow_server("grade", "os")
    async with Client(map_srv) as mc, Client(grade_srv) as gc:
        assert {t.name for t in await gc.list_tools()} == {"review_answers", "get_page"}
        with pytest.raises(ToolError, match="selected subject"):
            await gc.call_tool("review_answers", {"subject": "net"})
        with pytest.raises(ToolError, match="selected subject"):
            await gc.call_tool("get_page", {"uri": "groundly://net/slides.pdf#page=1"})
        res = await mc.call_tool("submit_tree", {"subject": "os", "tree": []})
        assert res.data is not None  # if_unmapped=True forwarded to submit_tree


async def test_map_flow_forces_if_unmapped_over_caller_false(seeded_two_subjects):
    from groundly.core.paths import subject_dir
    from groundly.core.store import SubjectStore, TopicWrite

    store = SubjectStore(subject_dir("os") / "store.db")
    store.replace_tree([TopicWrite(None, "Existing", "Already mapped", ())])

    map_srv = create_page_flow_server("map", "os")
    async with Client(map_srv) as mc:
        with pytest.raises(ToolError, match="selected subject"):
            await mc.call_tool("outline", {"subject": "net"})
        with pytest.raises(ToolError, match="unavailable"):
            await mc.call_tool("list_subjects", {})
        res = await mc.call_tool("submit_tree", {"subject": "os", "tree": [], "if_unmapped": False})
    assert res.data["accepted"] is False
    assert res.data["rejections"][0]["reason"] == "map_already_exists"


def test_cli_mcp_validates_page_flow_flags(monkeypatch, tmp_path):
    runner = CliRunner()
    bad = runner.invoke(app, ["mcp", "--http", "--page-flow", "write", "--page-subject", "os"])
    assert bad.exit_code == 1 and "stdio" in bad.stderr
    missing_subj = runner.invoke(app, ["mcp", "--page-flow", "write"])
    assert missing_subj.exit_code == 1
    missing_flow = runner.invoke(app, ["mcp", "--page-subject", "os"])
    assert missing_flow.exit_code == 1
    orphan_outcome = runner.invoke(app, ["mcp", "--page-outcome-file", str(tmp_path / "out.jsonl")])
    assert orphan_outcome.exit_code == 1
    bad_flow = runner.invoke(app, ["mcp", "--page-flow", "bogus", "--page-subject", "os"])
    assert bad_flow.exit_code == 1
    mixed = runner.invoke(
        app,
        ["mcp", "--page-map-subject", "os", "--page-flow", "write", "--page-subject", "os"],
    )
    assert mixed.exit_code == 1


def test_cli_mcp_runs_page_flow_and_map_alias(monkeypatch, tmp_path):
    from groundly.mcp.activity import ActivityMiddleware
    from groundly.mcp.forward import ForwardMiddleware
    from groundly.mcp.page_flow import PageFlowMiddleware

    runner = CliRunner()
    monkeypatch.setattr("atexit.register", lambda *a, **kw: None)

    seen: list[FastMCP] = []
    monkeypatch.setattr(FastMCP, "run", lambda self, **kw: seen.append(self))

    outcome = tmp_path / "outcomes.jsonl"
    res = runner.invoke(
        app,
        [
            "mcp",
            "--page-flow",
            "write",
            "--page-subject",
            "os",
            "--page-outcome-file",
            str(outcome),
        ],
    )
    assert res.exit_code == 0, res.stderr
    alias = runner.invoke(app, ["mcp", "--page-map-subject", "os"])
    assert alias.exit_code == 0, alias.stderr

    assert len(seen) == 2
    write_srv, map_srv = seen
    write_flow_mw = next(m for m in write_srv.middleware if isinstance(m, PageFlowMiddleware))
    assert (write_flow_mw.flow, write_flow_mw.subject, write_flow_mw.outcome_file) == (
        "write",
        "os",
        outcome,
    )
    assert any(isinstance(m, ActivityMiddleware) and m.page_run for m in write_srv.middleware)
    assert any(isinstance(m, ForwardMiddleware) and m.page_run for m in write_srv.middleware)

    map_flow_mw = next(m for m in map_srv.middleware if isinstance(m, PageFlowMiddleware))
    assert (map_flow_mw.flow, map_flow_mw.subject, map_flow_mw.outcome_file) == (
        "map",
        "os",
        None,
    )


def test_importing_page_flow_pulls_in_no_heavy_ml_deps():
    probe = (
        "import sys, groundly.mcp.page_flow;"
        "print(','.join(m for m in ('sentence_transformers', 'torch', 'FlagEmbedding', 'pandas')"
        " if m in sys.modules))"
    )
    result = subprocess.run(
        [sys.executable, "-c", probe], capture_output=True, text=True, check=True
    )
    assert result.stdout.strip() == "", f"heavy deps imported: {result.stdout.strip()}"


async def test_map_write_and_grade_enforce_exact_tool_sets_and_unique_execution_ids(
    seeded_two_subjects, tmp_path
):
    from groundly.mcp import server as mcp_server

    all_public_tools = {
        "list_subjects",
        "outline",
        "topic",
        "progress",
        "search",
        "get_page",
        "submit_tree",
        "submit_questions",
        "remove_questions",
        "review_answers",
        "title",
    }
    assert set(FLOW_TOOLS) == {"map", "write", "grade"}
    sample_args = {
        "list_subjects": {},
        "outline": {"subject": "os"},
        "topic": {"subject": "os", "topic_id": 1},
        "progress": {"subject": "os"},
        "search": {"subject": "os", "query": "locks"},
        "get_page": {"uri": "groundly://os/slides.pdf#page=1"},
        "submit_tree": {"subject": "os", "tree": []},
        "submit_questions": {"subject": "os", "topic_id": 1, "questions": []},
        "remove_questions": {"subject": "os", "question_ids": [1]},
        "review_answers": {"subject": "os"},
        "title": {"subject": "os", "title": "Tampered"},
    }
    assert set(sample_args) == all_public_tools

    for flow, allowed in FLOW_TOOLS.items():
        outcome = tmp_path / f"{flow}-tools.jsonl"
        srv = create_page_flow_server(flow, "os", outcome_file=outcome)
        async with Client(srv) as client:
            listed = {t.name for t in await client.list_tools()}
            assert listed == set(allowed)
            for forbidden in sorted(all_public_tools - set(allowed)):
                with pytest.raises(ToolError, match="unavailable"):
                    await client.call_tool(forbidden, sample_args[forbidden])
        rows = [json.loads(line) for line in outcome.read_text(encoding="utf-8").splitlines()]
        assert len(rows) == len(all_public_tools - set(allowed))
        assert all(row["is_error"] is True for row in rows)
        exec_ids = [row["execution_id"] for row in rows]
        assert all(isinstance(eid, str) and eid for eid in exec_ids)
        assert len(set(exec_ids)) == len(exec_ids)
    assert mcp_server.list_subjects()  # smoke-check subjects intact


async def test_cross_subject_reads_and_writes_blocked_across_all_flows(
    seeded_two_subjects, tmp_path
):
    from groundly.agents import quiz
    from groundly.core.paths import subject_dir
    from groundly.core.progress import ProgressStore
    from groundly.core.store import QuestionWrite, SubjectStore, TopicWrite

    net_store = SubjectStore(subject_dir("net") / "store.db")
    net_progress = ProgressStore(subject_dir("net") / "progress.db")
    net_chunk = net_store.material_chunks("slides.pdf")[0]["chunk_id"]
    net_store.replace_tree([TopicWrite(None, "Net", "Networking", [net_chunk])])
    net_tid = net_store.tree()[0]["id"]
    (net_qid,) = net_store.add_questions(
        net_tid,
        [QuestionWrite("open", "Explain TCP.", None, "Ref.", [], [net_chunk])],
    )
    quiz.submit_attempt(
        net_store,
        net_progress,
        "tok-net-1",
        None,
        [{"question_id": net_qid, "text": "Student net answer."}],
    )

    map_outcome = tmp_path / "map-cross.jsonl"
    map_srv = create_page_flow_server("map", "os", outcome_file=map_outcome)
    async with Client(map_srv) as mc:
        for tool, args in (
            ("outline", {"subject": "net"}),
            ("search", {"subject": "net", "query": "tcp"}),
            ("get_page", {"uri": "groundly://net/slides.pdf#page=1"}),
            ("submit_tree", {"subject": "net", "tree": [{"title": "Hijack", "summary": "x"}]}),
        ):
            with pytest.raises(ToolError, match="selected subject"):
                await mc.call_tool(tool, args)
    assert [t["title"] for t in net_store.tree()] == ["Net"]

    write_outcome = tmp_path / "write-cross.jsonl"
    write_srv = create_page_flow_server("write", "os", outcome_file=write_outcome)
    async with Client(write_srv) as wc:
        listed = await wc.call_tool("list_subjects", {})
        assert [row["subject"] for row in listed.data] == ["os"]
        for tool, args in (
            ("progress", {"subject": "net"}),
            ("topic", {"subject": "net", "topic_id": net_tid}),
            ("search", {"subject": "net", "query": "tcp"}),
            ("get_page", {"uri": "groundly://net/slides.pdf#page=1"}),
            (
                "submit_questions",
                {
                    "subject": "net",
                    "topic_id": net_tid,
                    "questions": [
                        {
                            "kind": "open",
                            "stem": "Hijacked?",
                            "reference_answer": "No.",
                            "chunk_ids": [net_chunk],
                        }
                    ],
                },
            ),
        ):
            with pytest.raises(ToolError, match="selected subject"):
                await wc.call_tool(tool, args)
    assert len(net_store.questions()) == 1

    grade_outcome = tmp_path / "grade-cross.jsonl"
    grade_srv = create_page_flow_server("grade", "os", outcome_file=grade_outcome)
    async with Client(grade_srv) as gc:
        pending_net = quiz.pending_reviews(net_store, net_progress)["awaiting"][0]["answer_id"]
        for tool, args in (
            ("review_answers", {"subject": "net"}),
            (
                "review_answers",
                {
                    "subject": "net",
                    "reviews": [{"answer_id": pending_net, "correct": True, "comment": "Hijack"}],
                },
            ),
            ("get_page", {"uri": "groundly://net/slides.pdf#page=1"}),
        ):
            with pytest.raises(ToolError, match="selected subject"):
                await gc.call_tool(tool, args)
    assert quiz.pending_reviews(net_store, net_progress)["awaiting"][0]["answer_id"] == pending_net

    for outcome in (map_outcome, write_outcome, grade_outcome):
        rows = [json.loads(line) for line in outcome.read_text(encoding="utf-8").splitlines()]
        eids = [row["execution_id"] for row in rows]
        assert len(set(eids)) == len(eids) and all(eids)


async def test_map_first_map_conflict_records_execution_id_and_preserves_existing_tree(
    seeded_two_subjects, tmp_path
):
    from groundly.core.paths import subject_dir
    from groundly.core.store import SubjectStore, TopicWrite

    store = SubjectStore(subject_dir("os") / "store.db")
    store.replace_tree([TopicWrite(None, "Original", "Kept tree", ())])

    outcome = tmp_path / "map-conflict.jsonl"
    srv = create_page_flow_server("map", "os", outcome_file=outcome)
    async with Client(srv) as client:
        res = await client.call_tool(
            "submit_tree",
            {
                "subject": "os",
                "tree": [{"title": "Overwrite", "summary": "Nope"}],
                "if_unmapped": False,
            },
        )
    assert res.data["accepted"] is False
    assert res.data["rejections"][0]["reason"] == "map_already_exists"
    assert [t["title"] for t in store.tree()] == ["Original"]
    rows = [json.loads(line) for line in outcome.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 1
    assert isinstance(rows[0]["execution_id"], str) and rows[0]["execution_id"]
    assert rows[0]["tool"] == "submit_tree" and rows[0]["is_error"] is False
    assert rows[0]["result"]["rejections"][0]["reason"] == "map_already_exists"
