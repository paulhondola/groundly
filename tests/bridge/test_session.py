import asyncio
import dataclasses
import inspect
import json
import signal
import sqlite3
import sys

import httpx
import pytest
from groundly_bridge import options, session
from groundly_bridge.profiles import claude_profile
from groundly_bridge.session import AgentTransport
from groundly_bridge.signin import SIGNED_OUT
from groundly_contracts.skills import skill_text
from groundly_telemetry import setup_tracing, shutdown_tracing

from tests.bridge.harness import FAKE_AGENT, SEARCH, TOKEN, Fake, bridge, end, of


async def test_a_run_calls_an_allowed_tool_through_the_socket_with_the_token(tmp_path):
    dump = (
        "import json,os,sys\n"
        "json.dump(dict(os.environ), open(sys.argv[2], 'w'))\n"
        "os.execv(sys.executable, [sys.executable, sys.argv[1]])\n"
    )
    argv = (sys.executable, "-c", dump, str(FAKE_AGENT), str(tmp_path / "env.json"))
    fake = Fake(tmp_path, argv=argv, steps=[SEARCH])
    async with bridge(fake) as b:
        events = await b.run()
        assert await b.sandboxes() == []
    assert end(events).outcome == "completed"
    assert end(events).summary == "Stored 2 questions."
    assert end(events).cause is None
    assert [e.seq for e in events] == list(range(1, len(events) + 1))
    assert [(e.type, e.tool, e.state) for e in events[:-1]] == [
        ("started", None, None),
        ("tool", "search", "started"),
        ("tool", "search", "finished"),
    ]
    assert b.core.calls == ["search"]
    assert set(b.core.headers) == {f"Bearer {TOKEN}"}
    assert TOKEN not in (tmp_path / "env.json").read_text() + fake.seen_file.read_text()
    assert fake.seen()["permissions"] == ["selected"]


async def test_the_skill_is_the_system_prompt_and_the_folder_is_the_cwd(tmp_path):
    fake = Fake(tmp_path, steps=[])
    async with bridge(fake) as b:
        await b.run()
    seen = fake.seen()
    assert seen["system_prompt"] == skill_text("groundly-questions")
    assert seen["mcp_servers"] == ["groundly"]
    assert seen["prompts"] == ["do it"]
    assert "/groundly-run-" in seen["cwd"]


async def test_the_session_options_reach_the_agent(tmp_path):
    """Claude's adapter reads `_meta.claudeCode` and silently ignores options anywhere else."""
    fake = Fake(tmp_path, steps=[])
    options = claude_profile().session_meta
    fake.profile = dataclasses.replace(fake.profile, session_meta=options)
    async with bridge(fake) as b:
        await b.run()
    assert fake.seen()["meta"].get("claudeCode") == options["claudeCode"]


async def test_the_launch_names_the_profiles_hosts_and_links(tmp_path):
    fake = Fake(tmp_path, steps=[])
    found = fake.profile.resolve("")
    opened = str(tmp_path / "opened")
    named = dataclasses.replace(
        found, hosts=("api.example.com",), read=(*found.read, opened), links={"a": opened}
    )
    fake.profile = dataclasses.replace(fake.profile, resolve=lambda path: named)
    async with bridge(fake) as b:
        await b.run()
    assert [launch.hosts for launch in b.launched] == [["api.example.com"]]
    assert [launch.links for launch in b.launched] == [{"a": str(tmp_path / "opened")}]


async def test_another_protocol_version_fails_with_the_cause(tmp_path):
    async with bridge(Fake(tmp_path, protocol_version=1)) as b:
        events = await b.run()
    assert [e.type for e in events] == ["ended"]
    assert end(events).outcome == "failed"
    assert end(events).cause == "the agent speaks ACP v1 — update claude-agent-acp"


async def test_no_prompt_is_sent_when_the_mode_does_not_take(tmp_path):
    fake = Fake(tmp_path, mode_takes=False, steps=[SEARCH])
    async with bridge(fake) as b:
        events = await b.run()
    assert end(events).outcome == "failed"
    assert end(events).cause == "the agent did not accept the permission mode"
    assert of(events, "started") == []
    assert fake.seen()["prompts"] == []
    assert b.core.calls == []


async def test_a_call_keeps_its_name_when_later_updates_leave_it_out(tmp_path):
    """The fake agent names a call once, as Claude's adapter does."""
    async with bridge(Fake(tmp_path, steps=[SEARCH, SEARCH])) as b:
        events = await b.run()
    assert end(events).outcome == "completed"
    assert [e.state for e in of(events, "tool")] == ["started", "finished"] * 2
    assert {e.tool for e in of(events, "tool")} == {"search"}


async def violated_at_once(tmp_path, step: dict) -> None:
    fake = Fake(tmp_path, steps=[step, SEARCH])
    async with bridge(fake) as b:
        events = await b.run()
        assert await b.sandboxes() == []
    (violation,) = of(events, "violation")
    assert (end(events).outcome, violation.code) == ("violated", "foreign_tool")
    assert of(events, "tool") == []
    assert b.core.calls == []
    assert not fake.results_file.exists()


async def test_a_permission_request_for_a_call_with_no_name_is_foreign(tmp_path):
    await violated_at_once(tmp_path, {"permission": None})


async def test_a_foreign_permission_request_ends_the_run_at_once(tmp_path):
    await violated_at_once(tmp_path, {"permission": "Bash"})


# v1: tests/web/test_driver_runner.py
#     ::test_runner_aborts_immediately_on_audit_violation_and_separates_isolation
async def test_a_foreign_tool_call_ends_the_run_at_once(tmp_path):
    await violated_at_once(tmp_path, {"tool_update": "Bash"})


async def test_a_tool_the_run_was_not_given_is_foreign(tmp_path):
    async with bridge(Fake(tmp_path, steps=[SEARCH])) as b:
        events = await b.run(tools=["submit_tree"])
    assert end(events).outcome == "violated"
    assert b.core.calls == []


UNNAMED = {"tool_update": None, "id": "u"}


def one_violation(events) -> str:
    (violation,) = of(events, "violation")
    assert violation.code == "foreign_tool"
    return end(events).outcome


async def test_a_call_never_named_is_foreign_when_the_turn_ends(tmp_path):
    steps = [UNNAMED, UNNAMED | {"status": "completed"}]
    async with bridge(Fake(tmp_path, steps=steps)) as b:
        events = await b.run()
    assert one_violation(events) == "violated"
    assert of(events, "tool") == []


async def test_a_name_may_arrive_any_time_during_the_turn(tmp_path):
    late = {"tool_update": "mcp__groundly__search", "id": "u", "status": "completed"}
    async with bridge(Fake(tmp_path, steps=[UNNAMED, SEARCH, late])) as b:
        events = await b.run()
    assert end(events).outcome == "completed"
    assert of(events, "violation") == []


async def test_a_stopped_turn_with_an_unnamed_call_stays_stopped_and_is_violated(tmp_path):
    async with bridge(Fake(tmp_path, steps=[UNNAMED, SEARCH, {"sleep": 30}]), stop_grace=20) as b:
        assert (await b.start()).status_code == 202
        await b.until(lambda e: e.state == "finished")
        assert (await b.client.post("/runs/1/stop")).status_code == 204
        events = await b.ended()
    assert one_violation(events) == "stopped"


async def test_a_permission_request_for_a_reported_unnamed_call_is_one_violation(tmp_path):
    steps = [UNNAMED, {"permission": None, "id": "u"}, SEARCH]
    async with bridge(Fake(tmp_path, steps=steps)) as b:
        events = await b.run()
    assert one_violation(events) == "violated"
    assert b.core.calls == []


CANARY = "SECRETToolName"


@pytest.mark.parametrize(
    "step, said",
    [
        ({"tool_update": "Bash"}, "update, tool Bash"),
        ({"permission": "ToolSearch"}, "permission, tool ToolSearch"),
        ({"tool_update": CANARY}, "update, tool other"),
        ({"permission": CANARY}, "permission, tool other"),
        ({"permission": None}, "permission, tool other"),
        (UNNAMED, "unnamed at idle, tool other"),
    ],
)
async def test_a_violation_logs_its_path_and_only_a_known_tools_name(tmp_path, caplog, step, said):
    """A tool's name is the agent's writing: a log takes it only if Claude Code has that tool."""
    db = tmp_path / "traces.db"
    setup_tracing("groundly-bridge", db)
    try:
        async with bridge(Fake(tmp_path, steps=[step])) as b:
            events = await b.run()
    finally:
        shutdown_tracing()
    logged = [r.getMessage() for r in caplog.records if r.name == "groundly_bridge.session"]
    assert logged == [f"run 1 violated: {said}"]
    with sqlite3.connect(db) as conn:
        spans = conn.execute("select name, attributes from spans").fetchall()
    assert CANARY not in caplog.text + repr(spans) + repr(events)


async def test_leaving_the_permission_mode_fails_the_run(tmp_path):
    async with bridge(Fake(tmp_path, steps=[{"set_mode": "auto"}, SEARCH])) as b:
        events = await b.run()
        assert await b.sandboxes() == []
    assert end(events).outcome == "failed"
    assert end(events).cause == "the agent left the permission mode"
    assert of(events, "violation") == []


@pytest.mark.parametrize(
    "script",
    [
        {"announce_mode": True, "steps": [SEARCH]},
        {"steps": [{"set_mode": "default"}, SEARCH]},
        {"steps": [{"set_mode": None}, SEARCH]},
    ],
    ids=["the starting mode, before the prompt", "still default", "no mode option"],
)
async def test_other_config_updates_leave_the_run_alone(tmp_path, script):
    async with bridge(Fake(tmp_path, **script)) as b:
        events = await b.run()
    assert end(events).outcome == "completed"


# v1 tests/web/test_runs.py::test_stop_race_after_result_emits_single_done_and_sentinel
async def test_a_stop_after_the_result_ends_the_run_once(tmp_path):
    async with bridge(Fake(tmp_path, steps=[SEARCH])) as b:
        assert (await b.start()).status_code == 202
        await b.until(lambda e: e.state == "finished")
        assert (await b.client.post("/runs/1/stop")).status_code == 204
        events = await b.ended()
        assert (await b.client.post("/runs/1/stop")).status_code == 204
        assert await b.events(after=len(events)) == []
    assert end(events).outcome in ("completed", "stopped")


async def stopped_run(tmp_path, ignore_cancel: bool, grace: float) -> None:
    fake = Fake(tmp_path, ignore_cancel=ignore_cancel, steps=[{"sleep": 30}])
    async with bridge(fake, stop_grace=grace) as b:
        assert (await b.start()).status_code == 202
        await b.until(lambda e: e.type == "started")
        assert (await b.client.post("/runs/1/stop")).status_code == 204
        async with asyncio.timeout(10):
            events = await b.ended()
        assert await b.sandboxes() == []
    assert (end(events).outcome, end(events).cause) == ("stopped", None)


async def test_a_stop_cancels_the_agents_turn(tmp_path):
    """Well inside the grace, which only an agent that ignores the cancel uses up."""
    await stopped_run(tmp_path, ignore_cancel=False, grace=20)


async def test_a_stop_kills_an_agent_that_ignores_cancel(tmp_path):
    await stopped_run(tmp_path, ignore_cancel=True, grace=0.2)


@pytest.mark.parametrize(
    "reason, cause",
    [
        ("refusal", "the agent refused the task"),
        ("max_tokens", "the agent ran out of tokens"),
        ("max_turn_requests", "the agent ran out of turns"),
        ("cancelled", "the agent cancelled its turn"),
    ],
)
async def test_a_refusal_or_token_limit_is_a_failure_with_its_cause(tmp_path, reason, cause):
    async with bridge(Fake(tmp_path, stop_reason=reason)) as b:
        events = await b.run()
    assert (end(events).outcome, end(events).cause) == ("failed", cause)


async def test_a_long_summary_is_cut_and_an_unknown_stop_reason_is_not_repeated(tmp_path):
    """The reason is free text, and a cause is stored."""
    async with bridge(Fake(tmp_path, stop_reason="SECRET", summary="s" * 5000)) as b:
        events = await b.run()
    assert end(events).summary == "s" * 2000
    assert end(events).cause == "the agent ended its turn without a known reason"


LONG = json.dumps({"jsonrpc": "2.0", "method": "_note", "params": {"a": "x" * (2 << 20)}})
STOPPED = "the agent stopped unexpectedly"
NOT_ACP = "the agent sent something that is not ACP"


@pytest.mark.parametrize(
    "bad, cause",
    [
        ({"steps": [{"print": "not json SECRET"}, {"sleep": 30}]}, NOT_ACP),
        ({"steps": [{"print": LONG}, {"sleep": 30}]}, NOT_ACP),
        ({"steps": [{"exit": 3}]}, STOPPED),
        ({"argv": (sys.executable, "-c", "raise SystemExit(3)")}, STOPPED),
    ],
    ids=["rubbish", "two-megabytes", "exit-in-the-turn", "exit-in-the-handshake"],
)
async def test_an_agent_that_prints_rubbish_or_dies_fails_only_its_run(tmp_path, bad, cause):
    good = Fake(tmp_path / "good", id="good", steps=[{"sleep": 1}, SEARCH])
    async with bridge(Fake(tmp_path / "bad", id="bad", **bad), good) as b:
        assert (await b.start(2, "good")).status_code == 202
        events = await b.run(1, "bad")
        assert (end(events).outcome, end(events).cause) == ("failed", cause)
        assert end(await b.ended(2)).outcome == "completed"


async def test_a_malformed_update_reaches_no_log(tmp_path, caplog):
    line = {"jsonrpc": "2.0", "method": "session/update", "params": {"update": "SECRET-TEXT"}}
    async with bridge(Fake(tmp_path, steps=[{"print": json.dumps(line)}])) as b:
        events = await b.run()
    assert end(events).outcome == "completed"
    assert "SECRET-TEXT" not in caplog.text


async def test_the_socket_reaches_only_mcp(tmp_path):
    update = {"tool_update": "mcp__groundly__search"}  # sent once the agent is in its turn
    fake = Fake(tmp_path, steps=[update, {"sleep": 30}])
    async with bridge(fake) as b:
        await b.start()
        await b.until(lambda e: e.type == "tool")
        transport = httpx.AsyncHTTPTransport(uds=fake.seen()["cwd"] + "/mcp.sock")
        async with httpx.AsyncClient(transport=transport, base_url="http://run") as socket:
            before = len(b.core.headers)
            for path in ("/", "/api/status", "/mcp/x", "/health"):
                assert (await socket.get(path)).status_code == 404
            assert len(b.core.headers) == before
            r = await socket.post("/mcp", json={}, headers={"Authorization": "Bearer forged"})
        assert r.status_code != 404
        assert set(b.core.headers) == {f"Bearer {TOKEN}"}
        await b.client.post("/runs/1/stop")
        await b.ended()


async def test_runs_that_overlap_leave_the_signal_handler_alone(tmp_path):
    """The socket's server must not take the process's signals: the bridge ends on them."""
    first = Fake(tmp_path / "a", id="a", steps=[{"sleep": 0.5}])
    second = Fake(tmp_path / "b", id="b", steps=[{"sleep": 1.5}])
    async with bridge(first, second) as b:
        before = signal.getsignal(signal.SIGTERM)  # the stand-in Core's by now
        await b.start(1, "a")
        await b.start(2, "b")
        await b.ended(1)
        await b.ended(2)
        assert signal.getsignal(signal.SIGTERM) is before


@pytest.mark.parametrize("call", ["read", "write"])
async def test_a_sandbox_that_does_not_answer_is_named_as_the_cause(call):
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(refuse), base_url="http://sandbox"
    ) as client:
        transport = AgentTransport(client, "s")
        if call == "read":
            assert await transport.receive() is None
        else:
            with pytest.raises(ConnectionError):
                await transport.send({})
    assert transport.fault == "the sandbox did not answer"


_SIGNED_OUT = (
    "Claude isn't signed in — run `claude` in a terminal, sign in with /login, then try again"
)
_LIMIT = "Claude's rate or usage limit is reached — try again later"
_BILLING = "Claude's account has a billing problem — check your plan"
_DOWN = "Claude's service is unavailable — try again in a few minutes"
_OTHER = "the agent's request to its provider failed"


def _failed_turn(code: int, data: object) -> dict:
    error = {"code": code, "message": "SECRET-AGENT-TEXT", "data": data}
    update = {
        "sessionUpdate": "state_update",
        "state": "idle",
        "stopReason": "error",
        "error": error,
    }
    params = {"sessionId": "fake-session", "update": update}
    return {"print": json.dumps({"jsonrpc": "2.0", "method": "session/update", "params": params})}


@pytest.mark.parametrize(
    ("code", "data", "cause"),
    [
        (-32000, None, _SIGNED_OUT),
        (-32603, {"errorKind": "rate_limit"}, _LIMIT),
        (-32603, {"errorKind": "billing_error"}, _BILLING),
        (-32603, {"errorKind": "account_on_hold"}, _BILLING),
        (-32603, {"errorKind": "overloaded"}, _DOWN),
        (-32603, {"errorKind": "server_error"}, _DOWN),
        (-32603, {"errorKind": "SECRET-AGENT-TEXT"}, _OTHER),
        (-32603, {"errorKind": ["rate_limit"]}, _OTHER),
        (-32603, None, _OTHER),
    ],
)
async def test_a_failed_turn_is_named_from_its_code_and_kind(tmp_path, code, data, cause):
    fake = Fake(tmp_path, steps=[_failed_turn(code, data), {"sleep": 30}])
    async with bridge(fake) as b:
        ended = end(await b.run())
    assert (ended.outcome, ended.cause) == ("failed", cause)


@pytest.mark.parametrize(
    ("request_", "error", "cause"),
    [
        ("mode_error", {"code": -32000}, _SIGNED_OUT),
        ("mode_error", {"code": -32603}, "the agent did not accept the permission mode"),
        ("prompt_error", {"code": -32000}, _SIGNED_OUT),
        ("prompt_error", {"code": -32603, "data": {"errorKind": "rate_limit"}}, _LIMIT),
        ("prompt_error", {"code": -32603}, "the agent refused a request"),
    ],
)
async def test_a_refused_request_is_named_from_its_code_and_kind(tmp_path, request_, error, cause):
    async with bridge(Fake(tmp_path, **{request_: error})) as b:
        ended = end(await b.run())
    assert (ended.outcome, ended.cause) == ("failed", cause)


@pytest.mark.parametrize(
    ("chunks", "summary"),
    [
        (["a \ud83d"], "a \ufffd"),
        (["a \ud83d", "\ude00 b"], "a \U0001f600 b"),
        (["\ude00"], "\ufffd"),
    ],
    ids=["lone", "split", "lone-low"],
)
async def test_half_a_surrogate_pair_does_not_lose_the_end(tmp_path, caplog, chunks, summary):
    def chunk(text: str) -> dict:
        content = {"type": "text", "text": text}
        update = {"sessionUpdate": "agent_message_chunk", "messageId": "m", "content": content}
        params = {"sessionId": "fake-session", "update": update}
        # json.dumps escapes the half, so the line on the wire is plain ASCII.
        return {
            "print": json.dumps({"jsonrpc": "2.0", "method": "session/update", "params": params})
        }

    fake = Fake(tmp_path, steps=[chunk(text) for text in chunks], summary="")
    async with bridge(fake) as b:
        ended = end(await b.run())
    assert (ended.outcome, ended.summary) == ("completed", summary)
    assert not [r for r in caplog.records if r.levelname == "ERROR"]


MODELS = [
    {"id": "default", "name": "Default"},
    {"id": "opus", "name": "Opus", "efforts": [["low", "Low"], ["high", "High"]]},
    {"id": "haiku", "name": "Haiku"},
]
OPUS = {"id": "opus", "label": "Opus"}
NO_OPUS = "Fake no longer offers Opus — choose another"
NO_HIGH = "Fake no longer offers the effort high — choose another"


def models(**opus) -> list[dict]:
    """MODELS with Opus changed."""
    return [MODELS[0], MODELS[1] | opus, MODELS[2]]


@pytest.mark.parametrize("grouped", [False, True])
async def test_a_choice_is_set_before_the_prompt(tmp_path, grouped):
    fake = Fake(tmp_path, models=MODELS, grouped=grouped, steps=[])
    async with bridge(fake) as b:
        events = await b.run(model=OPUS, effort="high")
    assert end(events).outcome == "completed"
    assert fake.seen()["config"] == [["model", "opus"], ["effort", "high"], ["mode", "default"]]
    assert fake.seen()["prompts"] == ["do it"]


async def test_an_effort_alone_is_set_on_the_agents_model(tmp_path):
    default = MODELS[0] | {"efforts": [["low", "Low"], ["high", "High"]]}
    fake = Fake(tmp_path, models=[default, *MODELS[1:]], steps=[])
    async with bridge(fake) as b:
        events = await b.run(effort="high")
    assert end(events).outcome == "completed"
    assert fake.seen()["config"] == [["effort", "high"], ["mode", "default"]]


async def test_the_defaults_set_nothing(tmp_path):
    fake = Fake(tmp_path, models=MODELS, steps=[])
    async with bridge(fake) as b:
        await b.run()
    assert fake.seen()["config"] == [["mode", "default"]]


@pytest.mark.parametrize(
    ("script", "model", "effort", "cause", "asked"),
    [
        ({"models": models(error={"code": -32602})}, OPUS, None, NO_OPUS, ["model"]),
        ({"models": models(error={"code": -32603})}, OPUS, None, NO_OPUS, ["model"]),
        ({"models": models(becomes="haiku")}, OPUS, None, NO_OPUS, ["model"]),
        ({"models": models(becomes="haiku")}, OPUS, "high", NO_OPUS, ["model"]),
        ({"models": [MODELS[0], MODELS[2]]}, OPUS, None, NO_OPUS, ["model"]),
        ({}, OPUS, None, NO_OPUS, []),
        ({"models": MODELS, "efforts_error": {"code": -32602}}, OPUS, "high", NO_HIGH, None),
        ({"models": models(efforts=[])}, OPUS, "high", NO_HIGH, ["model"]),
        (
            {"models": MODELS},
            OPUS,
            "max",
            "Fake no longer offers the effort max — choose another",
            ["model", "effort", "mode"],
        ),
    ],
    ids=[
        "refused",
        "refused with a general error",
        "becomes another",
        "becomes one without efforts",
        "not offered",
        "no models",
        "effort refused",
        "no efforts",
        "effort not confirmed",
    ],
)
async def test_a_choice_the_agent_does_not_take_sends_no_prompt(
    tmp_path, script, model, effort, cause, asked
):
    fake = Fake(tmp_path, steps=[SEARCH], **script)
    async with bridge(fake) as b:
        events = await b.run(model=model, effort=effort)
        assert await b.sandboxes() == []
    assert (end(events).outcome, end(events).cause) == ("failed", cause)
    assert of(events, "started") == []
    assert fake.seen()["prompts"] == []
    assert [c for c, _ in fake.seen().get("config", [])] == (
        ["model", "effort"] if asked is None else asked
    )


@pytest.mark.parametrize(
    ("error", "cause"),
    [
        ({"code": -32000}, SIGNED_OUT),
        (
            {"code": -32603, "data": {"errorKind": "rate_limit"}},
            "Claude's rate or usage limit is reached — try again later",
        ),
    ],
)
async def test_a_choice_refused_for_the_sign_in_says_so(tmp_path, error, cause):
    """A cause the bridge knows is kept, whatever its code."""
    fake = Fake(tmp_path, models=models(error=error), steps=[])
    async with bridge(fake) as b:
        events = await b.run(model=OPUS)
    assert end(events).cause == cause
    assert fake.seen()["prompts"] == []


async def test_a_mode_lost_to_the_model_sends_no_prompt(tmp_path):
    fake = Fake(tmp_path, models=MODELS, mode_takes=False, steps=[])
    async with bridge(fake) as b:
        events = await b.run(model=OPUS)
    assert end(events).cause == "the agent did not accept the permission mode"
    assert fake.seen()["prompts"] == []


def test_the_session_code_names_no_agent():
    sources = {m: inspect.getsource(m).lower() for m in (session, options)}
    for source in sources.values():
        for word in ("claude", "codex", "anthropic", "openai", "errorkind"):
            assert word not in source
    # No mode is named. A list of choices leaves out the protocol's own "default".
    listing = inspect.getsource(session._listed).lower()
    assert '"default"' not in sources[session].replace(listing, "")


async def test_a_profile_decides_how_its_agent_is_spoken_to(tmp_path):
    def spoken_to(fake: Fake) -> Fake:
        talk = dataclasses.replace(
            fake.profile.talk,
            mode="auto",
            call_name=lambda call: "mcp__groundly__search",
            cause=lambda failure, checked: "known" if failure.code == -5 else None,
        )
        fake.profile = dataclasses.replace(fake.profile, talk=talk)
        return fake

    fake = spoken_to(Fake(tmp_path / "steps", steps=[{"tool_update": "Bash"}]))
    async with bridge(fake) as b:
        events = await b.run()
    assert end(events).outcome == "completed"
    assert fake.seen()["config"] == [["mode", "auto"]]

    async with bridge(spoken_to(Fake(tmp_path / "refused", prompt_error={"code": -5}))) as b:
        events = await b.run()
    assert end(events).cause == "known"
