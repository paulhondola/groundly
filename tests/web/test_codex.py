"""Codex discovery, the app-server JSON-RPC client and page runs, against a scripted fake."""

import json
import os
import subprocess
import time

import pytest

from groundly.core.paths import groundly_home
from groundly.web import codex_app, codex_run, run_providers, runs, shell_path
from groundly.web.codex_app import AppServer, AppServerError
from groundly.web.codex_run import thread_params
from groundly.web.schemas import RunSelection
from tests.web.conftest import gone, wait_until_ended

HIDDEN = {
    "id": "old",
    "displayName": "Old",
    "hidden": True,
    "isDefault": False,
    "supportedReasoningEfforts": [],
}


def _spawn(path):
    return subprocess.Popen(
        [path, *codex_app.APP_SERVER_ARGS],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )


def _reap(proc):
    proc.kill()
    with proc:  # closes its pipes and waits
        pass


def test_codex_is_offered_with_its_catalog(fake_codex, fake_claude):
    fake_codex.models([HIDDEN, fake_codex._config["models"][0]])
    providers, reason = run_providers.discover_providers()
    assert reason is None
    assert [p.id for p in providers] == ["claude", "codex"]
    codex = providers[1]
    assert [(m.id, m.efforts) for m in codex.models] == [("gpt-6.2-sol", ["low", "high"])]
    assert codex.default_model == "gpt-6.2-sol"


@pytest.fixture
def codex_only(monkeypatch):
    monkeypatch.setattr(run_providers, "AGENTS", run_providers.AGENTS[1:])


def test_codex_older_than_the_minimum_is_not_offered(fake_codex, codex_only):
    fake_codex.version("codex-cli 0.171.9")
    assert run_providers.discover_providers() == ([], "incompatible_host")


def test_codex_alone_makes_runs_available(fake_codex, codex_only):
    providers, reason = run_providers.discover_providers()
    assert ([p.id for p in providers], reason) == (["codex"], None)


def test_codex_catalog_failure_makes_codex_unavailable(fake_codex, codex_only):
    fake_codex._set(model_list_error=True)
    assert run_providers.discover_providers() == ([], "incompatible_host")
    with pytest.raises(run_providers.RunError) as e:
        run_providers.resolve_provider(RunSelection(provider="codex"))
    assert (e.value.reason, e.value.detail) == (
        "incompatible_host",
        "Codex did not list its models: catalog broke",
    )


def test_a_failed_catalog_is_retried_by_the_next_discovery(fake_codex, codex_only):
    fake_codex._set(model_list_error=True)
    assert run_providers.discover_providers() == ([], "incompatible_host")
    fake_codex._set(model_list_error=False)
    providers, reason = run_providers.discover_providers()
    assert ([p.id for p in providers], reason) == (["codex"], None)
    assert providers[0].default_model == "gpt-6.2-sol"


def _no_claude(monkeypatch):
    absent = run_providers.Agent("claude", "Claude Code", "claude-not-installed", lambda *a: None)
    monkeypatch.setattr(run_providers, "AGENTS", (absent, run_providers.AGENTS[1]))


def test_a_codex_too_old_is_named_over_an_absent_claude(fake_codex, monkeypatch):
    _no_claude(monkeypatch)
    fake_codex.version("codex-cli 0.171.9")
    assert run_providers.discover_providers() == ([], "incompatible_host")


def test_a_codex_that_fails_its_version_probe_is_named_codex(tmp_path, monkeypatch):
    bin_dir = tmp_path / "brokenbin"
    bin_dir.mkdir()
    (bin_dir / "codex").write_text("#!/bin/sh\nexit 1\n")
    (bin_dir / "codex").chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    with pytest.raises(run_providers.RunError) as e:
        run_providers.resolve_provider(RunSelection(provider="codex"))
    assert (e.value.reason, e.value.detail) == (
        "incompatible_host",
        "this Codex executable does not support isolated page runs",
    )


def test_incompatible_agent_does_not_retry_the_login_shell(fake_codex, codex_only, monkeypatch):
    fake_codex.version("codex-cli 0.1.0")
    reads = []
    monkeypatch.setattr(shell_path, "login_shell_path", lambda timeout=3.0: reads.append(1) or "")
    run_providers.discover_providers()
    assert len(reads) == 1  # the first read only; a retry would make it 2


@pytest.mark.parametrize(
    "models",
    [
        [{"id": "m", "displayName": "M", "supportedReasoningEfforts": []}],  # no "hidden"
        [{"id": 7, "displayName": "M", "hidden": False, "supportedReasoningEfforts": []}],
        [{"id": "m", "displayName": "M", "hidden": False, "supportedReasoningEfforts": ["low"]}],
        ["not a dict"],
    ],
)
def test_malformed_catalog_leaves_claude_offered(fake_codex, fake_claude, models):
    fake_codex.models(models)
    providers, reason = run_providers.discover_providers()
    assert reason is None
    assert [p.id for p in providers] == ["claude"]


def test_app_server_answers_server_requests_and_skips_junk(fake_codex):
    fake_codex._set(
        preamble=[
            "not json",
            "x" * 1_100_000,
            json.dumps({"id": 99, "method": "ask", "params": {}}),
        ]
    )
    asked = []
    proc = _spawn(str(fake_codex.config_file.parent / "codexbin" / "codex"))
    AppServer(proc, lambda msg: asked.append(msg) or {"ok": True}, lambda msg: None)
    try:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and not any(
            c.get("id") == 99 for c in fake_codex.calls()
        ):
            time.sleep(0.02)
    finally:
        _reap(proc)
    assert [m["method"] for m in asked] == ["ask"]
    assert {"id": 99, "result": {"ok": True}} in fake_codex.calls()


def test_app_server_request_times_out(fake_codex):
    fake_codex._set(silent=True)
    proc = _spawn(str(fake_codex.config_file.parent / "codexbin" / "codex"))
    server = AppServer(proc, lambda msg: {}, lambda msg: None)
    try:
        start = time.monotonic()
        with pytest.raises(AppServerError):
            server.request("model/list", {}, timeout=0.3)
        assert time.monotonic() - start < 3
    finally:
        _reap(proc)


def test_a_raising_notification_handler_leaves_the_reader_running(fake_codex):
    note = json.dumps({"method": "note", "params": {}})
    fake_codex._set(preamble=[note, note])
    seen = []

    def handler(msg):
        seen.append(msg)
        raise RuntimeError("handler broke")

    proc = _spawn(str(fake_codex.config_file.parent / "codexbin" / "codex"))
    server = AppServer(proc, lambda msg: {}, handler)
    try:
        assert server.request("initialize", {}, timeout=5) == {"userAgent": "fake"}
        assert len(seen) == 2
    finally:
        _reap(proc)


def test_an_error_that_is_not_an_object_is_an_app_server_error(fake_codex):
    fake_codex._set(model_list_error="catalog broke")
    proc = _spawn(str(fake_codex.config_file.parent / "codexbin" / "codex"))
    server = AppServer(proc, lambda msg: {}, lambda msg: None)
    try:
        with pytest.raises(AppServerError, match="catalog broke"):
            server.request("model/list", {}, timeout=5)
    finally:
        _reap(proc)


def test_model_catalog_launches_with_the_disabled_features(fake_codex):
    codex_app.model_catalog(
        str(fake_codex.config_file.parent / "codexbin" / "codex"), dict(os.environ)
    )
    (launch,) = fake_codex.launches()
    assert launch["launch"][1:] == list(codex_app.APP_SERVER_ARGS)
    assert codex_app.APP_SERVER_ARGS[:3] == ("app-server", "--disable", "apps")
    # Codex's own approval reviewer is off: Groundly answers every approval.
    disabled = codex_app.APP_SERVER_ARGS[2::2]
    assert len(disabled) == 18 and "guardian_approval" in disabled


# --- the Runner drives a Codex run ------------------------------------------------------------


CODEX = RunSelection(provider="codex")


def _start_codex(runner, kind="write"):
    return runner.start(kind, "PDSS", 7, "the prompt", selection=CODEX)


def _item(method, item):
    return {"method": method, "params": {"item": item}}


def _turn_completed(status="completed", error=None):
    turn = {"id": "U1", "status": status, "error": error}
    return {"method": "turn/completed", "params": {"turn": turn}}


def _run_pid(runner) -> int:
    """The run's own app-server (the fake also logs discovery's short-lived catalog launch)."""
    assert runner._proc is not None
    return runner._proc.pid


def _methods(fake_codex) -> list:
    return [c.get("method") for c in fake_codex.calls()]


def test_a_codex_write_run_stores_steps_and_summary(fake_codex):
    elicitation = {
        "id": 50,
        "method": "mcpServer/elicitation/request",
        "params": {
            "serverName": "groundly_page",
            "_meta": {"codex_approval_kind": "mcp_tool_call", "tool_name": "submit_questions"},
        },
    }
    call = {
        "type": "mcpToolCall",
        "id": "c1",
        "server": "groundly_page",
        "tool": "submit_questions",
        "status": "inProgress",
        "arguments": {"questions": [{}, {}]},
    }
    text = json.dumps({"accepted": [1, 2], "rejected": []})
    done = {**call, "status": "completed", "result": {"content": [{"type": "text", "text": text}]}}
    fake_codex.script(
        [
            {"request": elicitation},
            _item("item/started", call),
            _item("item/completed", done),
            _item("item/completed", {"type": "agentMessage", "id": "m1", "text": "Stored 2."}),
            _turn_completed(),
        ]
    )
    runner = runs.Runner()
    _start_codex(runner)
    run = wait_until_ended(runner.view)
    assert (run["status"], run["summary"], run["error"]) == ("done", "Stored 2.", None)
    assert run["steps"][0].startswith("Submitting")
    assert "2 stored, 0 rejected" in run["steps"]
    (start,) = [c for c in fake_codex.calls() if c.get("method") == "thread/start"]
    run_dir = groundly_home() / ".host-run"
    assert start["params"] == thread_params("write", CODEX, None, None, [], run_dir)
    assert {"id": 50, "result": {"action": "accept", "content": None}} in fake_codex.calls()


def test_a_codex_map_run_without_submit_tree_ends_no_map_written(fake_codex):
    fake_codex.script([_turn_completed()])
    runner = runs.Runner()
    _start_codex(runner, "map")
    run = wait_until_ended(runner.view)
    assert (run["status"], run["error"]["reason"]) == ("failed", "no_map_written")


def test_a_refused_request_ends_the_run_isolation_failed(fake_codex, monkeypatch):
    approval = {"id": 51, "method": "item/commandExecution/requestApproval", "params": {}}
    fake_codex.script([{"request": approval}])
    # What Groundly sent, read on its side: the fake may be killed before it records the reply.
    sent, send = [], AppServer._send
    monkeypatch.setattr(AppServer, "_send", lambda self, msg: sent.append(msg) or send(self, msg))
    runner = runs.Runner()
    _start_codex(runner)
    pid = _run_pid(runner)
    run = wait_until_ended(runner.view)
    assert (run["status"], run["error"]["reason"]) == ("failed", "isolation_failed")
    # The refusal is handed to `_send` before the wake-up that ends the run.
    assert {"id": 51, "result": {"decision": "decline"}} in sent
    assert gone(pid)


def test_another_server_starting_ends_the_run(fake_codex):
    other = {
        "method": "mcpServer/startupStatus/updated",
        "params": {"name": "railway", "status": "starting"},
    }
    fake_codex.startup([other])
    runner = runs.Runner()
    _start_codex(runner)
    run = wait_until_ended(runner.view)
    assert (run["status"], run["error"]["reason"]) == ("failed", "isolation_failed")
    assert "railway" in run["error"]["detail"]
    assert "turn/start" not in _methods(fake_codex)


def test_settings_codex_did_not_apply_end_the_run_before_any_turn(fake_codex):
    fake_codex._set(thread_start={"approvalsReviewer": "auto_review"})
    runner = runs.Runner()
    _start_codex(runner)
    run = wait_until_ended(runner.view)
    assert run["error"] == {
        "reason": "isolation_failed",
        "detail": "Codex did not apply approvalsReviewer: auto_review",
    }
    assert "turn/start" not in _methods(fake_codex)


def test_unreadable_output_in_a_codex_run_names_codex(fake_codex, monkeypatch):
    def broken(event):
        raise KeyError("result")

    monkeypatch.setattr(runs, "summary_of", broken)
    fake_codex.script([_turn_completed()])
    runner = runs.Runner()
    _start_codex(runner)
    run = wait_until_ended(runner.view)
    assert run["error"]["detail"].startswith("unreadable output from codex")


def test_groundly_page_never_ready_ends_the_run(fake_codex, monkeypatch):
    monkeypatch.setattr(codex_run, "SERVER_READY_TIMEOUT_S", 0.3)
    fake_codex.startup([])
    runner = runs.Runner()
    _start_codex(runner)
    run = wait_until_ended(runner.view)
    assert run["error"] == {
        "reason": "groundly_not_connected",
        "detail": "Groundly's MCP server did not start within 0.3 s",
    }


def test_not_signed_in_is_the_error_shown(fake_codex):
    fake_codex.script([_turn_completed("failed", {"message": "Please sign in"})])
    runner = runs.Runner()
    _start_codex(runner)
    run = wait_until_ended(runner.view)
    assert run["error"] == {"reason": "host_error", "detail": "Please sign in"}


def test_config_read_error_ends_the_run_before_any_turn(fake_codex):
    fake_codex._set(config_read_error=True)
    runner = runs.Runner()
    _start_codex(runner)
    run = wait_until_ended(runner.view)
    assert (run["status"], run["error"]["reason"]) == ("failed", "isolation_failed")
    assert "turn/start" not in _methods(fake_codex)


def test_a_codex_app_server_that_exits_names_its_exit_code(fake_codex):
    fake_codex.script(["EXIT"])
    runner = runs.Runner()
    _start_codex(runner)
    run = wait_until_ended(runner.view)
    assert run["error"]["reason"] == "host_exit"
    assert run["error"]["detail"].startswith("codex exited with code 4")


def test_a_failed_turn_start_ends_the_app_server_so_the_next_run_starts(fake_codex):
    fake_codex._set(turn_start_error=True)  # the fake stays up after refusing the turn
    runner = runs.Runner()
    _start_codex(runner)
    pid = _run_pid(runner)
    run = wait_until_ended(runner.view)
    assert run["error"] == {"reason": "host_error", "detail": "turn refused"}
    assert gone(pid)
    fake_codex._set(turn_start_error=False)
    deadline = time.monotonic() + 5
    while True:  # the ended run releases the runner within moments, not at the run timeout
        try:
            assert _start_codex(runner)["status"] == "running"
            break
        except runs.RunError as e:
            assert e.reason == "run_in_progress" and time.monotonic() < deadline
            time.sleep(0.05)
    runner.shutdown()


def test_an_unexpected_error_in_the_codex_driver_fails_the_run_naming_it(fake_codex, monkeypatch):
    def broken(*args, **kwargs):
        raise OSError("skill file missing")

    monkeypatch.setattr(codex_run, "thread_params", broken)
    runner = runs.Runner()
    _start_codex(runner)
    pid = _run_pid(runner)
    run = wait_until_ended(runner.view)
    assert run["error"] == {
        "reason": "host_error",
        "detail": "the codex run broke (OSError: skill file missing)",
    }
    assert gone(pid)


def test_stop_ends_a_codex_run_as_stopped(fake_codex):
    runner = runs.Runner()
    _start_codex(runner)
    pid = _run_pid(runner)
    _wait_for(lambda: "turn/start" in _methods(fake_codex))
    assert runner.stop()["status"] == "stopped"
    assert gone(pid)
    assert wait_until_ended(runner.view)["status"] == "stopped"


def test_one_run_at_a_time_across_agents(fake_codex, fake_claude):
    runner = runs.Runner()
    _start_codex(runner)
    try:
        with pytest.raises(runs.RunError) as e:
            runner.start("grade", "PDSS", None, "the prompt")
        assert (e.value.reason, e.value.status) == ("run_in_progress", 409)
        assert fake_claude.calls() == []
    finally:
        runner.shutdown()


def test_a_codex_that_cannot_start_is_named(tmp_path, monkeypatch):
    missing = run_providers.ResolvedProvider("codex", str(tmp_path / "nope"), CODEX, "")
    monkeypatch.setattr(runs, "resolve_provider", lambda selection: missing)
    with pytest.raises(runs.RunError) as e:
        _start_codex(runs.Runner())
    assert (e.value.reason, e.value.detail) == (
        "host_start_failed",
        "Could not start Codex: No such file or directory",
    )


def _wait_for(check, timeout=10.0):
    deadline = time.monotonic() + timeout
    while not check():
        assert time.monotonic() < deadline, "condition never held"
        time.sleep(0.02)
