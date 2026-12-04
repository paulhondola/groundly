"""The Codex run protocol: launch options, the approval gate and event translation (no process)."""

import os
import sys
from pathlib import Path

import pytest

from groundly.web import runs
from groundly.web.codex_run import (
    PAGE_SERVER,
    CodexTurn,
    RunFault,
    check_applied,
    configured_servers,
    page_server,
    thread_params,
    turn_params,
)
from groundly.web.schemas import RunSelection

WRITE_BARE = sorted(t.removeprefix("mcp__groundly__") for t in runs.WRITE_TOOLS)
MAP_BARE = sorted(t.removeprefix("mcp__groundly__") for t in runs.MAP_TOOLS)
NULL = RunSelection(provider="codex")


def _only_env(monkeypatch, **values):
    """The process environment holds no HF_* or GROUNDLY_* variable but `values`."""
    for name in list(os.environ):
        if name.startswith(("HF_", "GROUNDLY_")):
            monkeypatch.delenv(name)
    for name, value in values.items():
        monkeypatch.setenv(name, value)


def test_thread_params_disable_every_configured_server_and_add_groundly_page(tmp_path, monkeypatch):
    _only_env(monkeypatch, GROUNDLY_HOME=str(tmp_path / "home"))
    params = thread_params("write", NULL, None, None, ["codegraph", "groundly"], tmp_path)
    assert params["config"]["mcp_servers"] == {
        "codegraph": {"enabled": False},
        "groundly": {"enabled": False},
        "groundly_page": {
            "command": sys.executable,
            "args": ["-P", "-m", "groundly", "mcp"],
            "env": {"GROUNDLY_HOME": str((tmp_path / "home").resolve())},
            "enabled_tools": WRITE_BARE,
        },
    }
    assert params["ephemeral"] is True
    assert params["sandbox"] == "read-only"
    assert params["approvalPolicy"] == "untrusted"
    # Groundly answers every approval, never Codex's own reviewer; no student notify program runs.
    assert params["approvalsReviewer"] == "user"
    assert params["config"]["notify"] == []
    assert params["cwd"] == str(tmp_path)
    assert params["config"]["web_search"] == "disabled"
    assert params["developerInstructions"] == Path(runs._skill_path("write")).read_text()
    assert "groundly-questions" in runs._skill_path("write")
    assert "model" not in params


def test_page_server_under_start_is_http_with_the_page_run_header():
    assert page_server("write", "http://127.0.0.1:8765/mcp", None) == {
        "url": "http://127.0.0.1:8765/mcp",
        "http_headers": {"X-Groundly-Page-Run": "1"},
        "enabled_tools": WRITE_BARE,
    }


def test_map_page_server_is_the_subject_scoped_stdio(tmp_path, monkeypatch):
    # Codex filters a stdio server's environment: the page's home, model cache and Groundly
    # settings are passed explicitly, and nothing else is.
    _only_env(
        monkeypatch,
        GROUNDLY_HOME=str(tmp_path),
        GROUNDLY_X="1",
        HF_HOME="/hf",
        HF_HUB_OFFLINE="1",
        OTHER_SECRET="s",
    )
    server = page_server("map", "http://127.0.0.1:8765/mcp", "apd")
    assert server["env"] == {
        "GROUNDLY_HOME": str(tmp_path.resolve()),
        "GROUNDLY_X": "1",
        "HF_HOME": "/hf",
        "HF_HUB_OFFLINE": "1",
    }
    assert server["command"] == sys.executable
    assert server["args"][-2:] == ["--page-map-subject", "apd"]
    assert server["enabled_tools"] == MAP_BARE
    assert "url" not in server


def test_a_student_server_named_groundly_page_refuses_the_run():
    with pytest.raises(RunFault) as err:
        configured_servers({"config": {"mcp_servers": {"groundly_page": {}, "x": {}}}})
    assert err.value.reason == "isolation_failed"
    assert "groundly_page" in err.value.detail


def test_config_without_mcp_servers_disables_nothing(tmp_path):
    assert configured_servers({"config": {}}) == []
    assert configured_servers({"config": {"mcp_servers": None}}) == []
    params = thread_params("grade", NULL, None, None, [], tmp_path)
    assert list(params["config"]["mcp_servers"]) == [PAGE_SERVER]


def test_model_on_thread_effort_on_turn(tmp_path):
    chosen = RunSelection(provider="codex", model="gpt-x", effort="high")
    assert thread_params("write", chosen, None, None, [], tmp_path)["model"] == "gpt-x"
    turn = turn_params("t1", "the prompt", chosen)
    assert turn == {
        "threadId": "t1",
        "input": [{"type": "text", "text": "the prompt"}],
        "effort": "high",
    }
    assert "effort" not in turn_params("t1", "p", NULL)
    assert "model" not in thread_params("write", NULL, None, None, [], tmp_path)


def _elicit(server, tool, rid=1):
    return {
        "id": rid,
        "method": "mcpServer/elicitation/request",
        "params": {
            "serverName": server,
            "mode": "form",
            "_meta": {
                "codex_approval_kind": "mcp_tool_call",
                "tool_name": tool,
                "tool_params": {"subject": "apd"},
            },
            "message": "Allow the tool?",
        },
    }


def test_gate_accepts_only_allowlisted_groundly_page_tools():
    turn = CodexTurn("write")
    assert turn.answer(_elicit("groundly_page", "submit_questions")) == {
        "action": "accept",
        "content": None,
    }
    assert turn.fault is None

    for server, tool in (("groundly_page", "submit_tree"), ("codegraph", "codegraph_explore")):
        turn = CodexTurn("write")
        assert turn.answer(_elicit(server, tool)) == {"action": "decline", "content": None}
        assert turn.fault is not None and turn.fault.reason == "isolation_failed"

    turn = CodexTurn("write")
    command = {"id": 2, "method": "item/commandExecution/requestApproval", "params": {}}
    assert turn.answer(command) == {"decision": "decline"}
    assert turn.fault is not None and turn.fault.reason == "isolation_failed"
    with pytest.raises(RunFault):
        turn.feed({"method": "item/agentMessage/delta", "params": {"itemId": "m", "delta": "x"}})

    turn = CodexTurn("write")
    with pytest.raises(RunFault) as err:
        turn.answer({"id": 3, "method": "item/tool/requestUserInput", "params": {}})
    assert turn.fault is err.value and err.value.reason == "isolation_failed"


def test_after_a_fault_even_an_allowlisted_call_is_declined():
    turn = CodexTurn("write")
    turn.answer({"id": 1, "method": "item/fileChange/requestApproval", "params": {}})
    assert turn.fault is not None
    first = turn.fault
    assert turn.answer(_elicit("groundly_page", "submit_questions")) == {
        "action": "decline",
        "content": None,
    }
    command = {"id": 2, "method": "item/commandExecution/requestApproval", "params": {}}
    assert turn.answer(command) == {"decision": "decline"}
    assert turn.fault is first


def test_a_started_command_ends_the_run_before_it_finishes():
    started = {
        "method": "item/started",
        "params": {"item": {"type": "commandExecution", "id": "x", "status": "inProgress"}},
    }
    with pytest.raises(RunFault) as err:
        CodexTurn("write").feed(started)
    assert err.value.reason == "isolation_failed"
    declined = {
        "method": "item/started",
        "params": {"item": {"type": "webSearch", "id": "w", "status": "declined"}},
    }
    assert CodexTurn("write").feed(declined) == []


def _tool_item(event, server, tool, status, result=None, item_id="c1"):
    return {
        "method": event,
        "params": {
            "threadId": "t",
            "turnId": "u",
            "item": {
                "type": "mcpToolCall",
                "id": item_id,
                "server": server,
                "tool": tool,
                "arguments": {"subject": "apd"},
                "status": status,
                "result": result,
                "error": None,
            },
        },
    }


def test_unasked_allowlisted_read_only_call_is_a_step_not_a_fault():
    turn = CodexTurn("write")
    started = turn.feed(_tool_item("item/started", "groundly_page", "progress", "inProgress"))
    assert started[0] == {
        "type": "stream_event",
        "event": {
            "type": "content_block_start",
            "content_block": {"type": "tool_use", "id": "c1", "name": "mcp__groundly__progress"},
        },
    }
    assert started[1:] == [
        {
            "type": "assistant",
            "message": {
                "content": [
                    {
                        "type": "tool_use",
                        "id": "c1",
                        "name": "mcp__groundly__progress",
                        "input": {"subject": "apd"},
                    }
                ]
            },
        }
    ]
    content = [{"type": "text", "text": '{"topics": []}'}]
    done = turn.feed(
        _tool_item("item/completed", "groundly_page", "progress", "completed", {"content": content})
    )
    assert done == [
        {
            "type": "user",
            "message": {
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": "c1",
                        "content": content,
                        "is_error": False,
                    }
                ]
            },
        }
    ]
    assert turn.fault is None


def test_failed_allowlisted_call_is_an_error_result_not_a_fault():
    turn = CodexTurn("write")
    [event] = turn.feed(_tool_item("item/completed", "groundly_page", "search", "failed"))
    block = event["message"]["content"][0]
    assert block["is_error"] is True
    assert block["content"] == []
    assert turn.fault is None


def test_any_other_tool_that_ran_is_a_fault():
    turn = CodexTurn("write")
    with pytest.raises(RunFault) as err:
        turn.feed(_tool_item("item/completed", "groundly_page", "remove_questions", "completed"))
    assert err.value.reason == "isolation_failed"
    assert "groundly_page/remove_questions" in err.value.detail

    with pytest.raises(RunFault):
        CodexTurn("write").feed(_tool_item("item/started", "codegraph", "explore", "inProgress"))

    malformed = _tool_item("item/completed", "groundly_page", "progress", "completed")
    del malformed["params"]["item"]["tool"]
    with pytest.raises(RunFault):
        CodexTurn("write").feed(malformed)

    command = {
        "method": "item/completed",
        "params": {"item": {"type": "commandExecution", "id": "x", "status": "completed"}},
    }
    with pytest.raises(RunFault) as err:
        CodexTurn("write").feed(command)
    assert "commandExecution" in err.value.detail

    declined = {
        "method": "item/completed",
        "params": {"item": {"type": "fileChange", "id": "f", "status": "declined"}},
    }
    assert CodexTurn("write").feed(declined) == []

    with pytest.raises(RunFault):
        CodexTurn("write").feed({"method": "hook/started", "params": {"run": {}}})


def test_malformed_notifications_for_other_items_do_not_crash():
    turn = CodexTurn("write")
    for junk in (
        {"method": "item/completed"},
        {"method": "item/completed", "params": None},
        {"method": "item/completed", "params": {"item": "x"}},
        {"method": "item/started", "params": {"item": {"type": "reasoning"}}},
        {"method": "item/agentMessage/delta", "params": {"delta": 3}},
        {"method": "turn/started", "params": {}},
        {},
    ):
        turn.feed(junk)
    assert turn.fault is None


def test_passive_items_pass_and_other_items_that_ran_fault():
    for itype in ("plan", "contextCompaction", "enteredReviewMode", "exitedReviewMode"):
        item = {"method": "item/completed", "params": {"item": {"type": itype, "id": "p"}}}
        assert CodexTurn("write").feed(item) == []
    dynamic = {
        "method": "item/completed",
        "params": {"item": {"type": "dynamicToolCall", "id": "d", "status": "completed"}},
    }
    with pytest.raises(RunFault):
        CodexTurn("write").feed(dynamic)


def test_a_tool_call_after_a_message_delta_moves_the_phase_off_thinking():
    turn = CodexTurn("write")
    tracker = runs.StreamTracker()
    tracker.on_init()
    for event in turn.feed(_delta("Let me check.")) + turn.feed(
        _tool_item("item/started", "groundly_page", "progress", "inProgress")
    ):
        tracker.feed(event)
    assert tracker.phase == "reading"
    assert tracker.active_tool is not None


def _startup(name, status, reason=None):
    return {
        "method": "mcpServer/startupStatus/updated",
        "params": {
            "threadId": "t",
            "name": name,
            "status": status,
            "error": None,
            "failureReason": reason,
        },
    }


def test_startup_status():
    turn = CodexTurn("map")
    assert turn.startup(_startup("groundly_page", "starting")) is None
    assert turn.startup(_startup("groundly_page", "ready")) is True
    assert turn.startup({"method": "turn/started", "params": {}}) is None
    with pytest.raises(RunFault) as err:
        turn.startup(_startup("groundly_page", "failed", "spawn failed: no such file"))
    assert err.value.reason == "groundly_not_connected"
    assert "spawn failed: no such file" in err.value.detail
    with pytest.raises(RunFault) as err:
        turn.startup(_startup("railway", "starting"))
    assert err.value.reason == "isolation_failed"
    assert "railway" in err.value.detail


def test_another_server_starting_mid_turn_is_a_fault():
    turn = CodexTurn("write")
    assert turn.startup(_startup("groundly_page", "ready")) is True
    with pytest.raises(RunFault) as err:
        turn.feed(_startup("railway", "starting"))
    assert err.value.reason == "isolation_failed"
    assert err.value.detail == "the run started another MCP server: railway"


APPLIED = {
    "thread": {"id": "T1"},
    "approvalPolicy": "untrusted",
    "approvalsReviewer": "user",
    "sandbox": {"type": "readOnly", "networkAccess": False},
}


def test_applied_settings_that_match_pass():
    assert check_applied(APPLIED) is None


@pytest.mark.parametrize(
    ("field", "value", "detail"),
    [
        ("approvalPolicy", "never", "Codex did not apply approvalPolicy: never"),
        ("approvalPolicy", None, "Codex did not apply approvalPolicy: None"),
        ("approvalsReviewer", "auto_review", "Codex did not apply approvalsReviewer: auto_review"),
        (
            "sandbox",
            {"type": "workspaceWrite", "networkAccess": False},
            "Codex did not apply sandbox: {'type': 'workspaceWrite', 'networkAccess': False}",
        ),
        (
            "sandbox",
            {"type": "readOnly", "networkAccess": True},
            "Codex did not apply sandbox: {'type': 'readOnly', 'networkAccess': True}",
        ),
        ("sandbox", {"type": "readOnly"}, "Codex did not apply sandbox: {'type': 'readOnly'}"),
    ],
)
def test_settings_codex_did_not_apply_end_the_run(field, value, detail):
    with pytest.raises(RunFault) as err:
        check_applied({**APPLIED, field: value})
    assert (err.value.reason, err.value.detail) == ("isolation_failed", detail)


def _delta(text, item="m1", method="item/agentMessage/delta"):
    return {
        "method": method,
        "params": {"threadId": "t", "turnId": "u", "itemId": item, "delta": text},
    }


def _turn_done(status, error=None):
    return {
        "method": "turn/completed",
        "params": {"threadId": "t", "turn": {"id": "u", "status": status, "error": error}},
    }


def test_deltas_and_result_translate_to_stream_events():
    turn = CodexTurn("write")
    events = turn.feed(_delta("Hello ")) + turn.feed(_delta("there"))
    assert [e["event"]["type"] for e in events] == [
        "content_block_start",
        "content_block_delta",
        "content_block_delta",
    ]
    assert events[0]["event"]["content_block"] == {"type": "text"}
    assert events[1]["event"]["delta"] == {"type": "text_delta", "text": "Hello "}

    thinking = turn.feed(_delta("hmm", item="r1", method="item/reasoning/summaryTextDelta"))
    assert thinking[0]["event"]["content_block"] == {"type": "thinking"}
    assert thinking[1]["event"]["delta"] == {"type": "thinking_delta", "thinking": "hmm"}

    tracker = runs.StreamTracker()
    for event in events:
        tracker.feed(event)
    assert tracker.thought == "Hello there"

    message = {
        "method": "item/completed",
        "params": {"item": {"type": "agentMessage", "id": "m1", "text": "Stored 3 questions."}},
    }
    assert turn.feed(message) == []
    [result] = turn.feed(_turn_done("completed"))
    assert result == {
        "type": "result",
        "subtype": "success",
        "is_error": False,
        "result": "Stored 3 questions.",
    }
    assert runs.summary_of(result) == ("Stored 3 questions.", None)

    [failed] = CodexTurn("write").feed(_turn_done("failed", {"message": "not signed in"}))
    assert failed["is_error"] is True
    assert runs.summary_of(failed) == (None, ("host_error", "not signed in"))

    [bare] = CodexTurn("write").feed(_turn_done("interrupted"))
    assert runs.summary_of(bare) == (None, ("host_error", "Codex ended the turn: interrupted"))


@pytest.mark.parametrize(
    ("kind", "allowed"),
    [("write", None), ("grade", None), ("map", runs.MAP_TOOLS)],
)
def test_init_event_passes_check_init_for_every_flow(kind, allowed):
    assert runs.check_init(CodexTurn(kind).init_event(), allowed=allowed) is None
    assert runs.check_init(CodexTurn(kind).init_event(), allowed=runs._TOOLS[kind]) is None
