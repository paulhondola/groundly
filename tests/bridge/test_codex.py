"""A run with Codex, on the fake agent's Codex form: how its calls are named, what ends a run,
and its sentences."""

import dataclasses

import pytest
from groundly_bridge import codex, options
from groundly_bridge.profiles import Failure
from groundly_bridge.signin import Checks

from tests.bridge.harness import SEARCH, TOKEN, Fake, bridge, end, of

SECRET = "SECRET-AGENT-TEXT"
SUBMIT = {"call": "submit_tree", "arguments": {"subject": "apd"}}


def fake(folder, **script) -> Fake:
    return Fake(folder, talk=codex.TALK, **script)


def signed_in(found: Fake) -> Fake:
    """The same fake, launched after a sign-in check."""
    launch = dataclasses.replace(found.profile.resolve(""), sign_in=object())
    found.profile = dataclasses.replace(found.profile, resolve=lambda path: launch)
    return found


class Passes(Checks):
    async def check(self, sign_in) -> None:
        pass


async def test_a_run_with_codex_finishes(tmp_path):
    agent = fake(tmp_path, steps=[SEARCH, SUBMIT])
    async with bridge(agent) as b:
        events = await b.run()
    assert end(events).outcome == "completed"
    assert [(e.tool, e.state) for e in of(events, "tool")] == [
        ("search", "started"),
        ("search", "finished"),
        ("submit_tree", "started"),
        ("submit_tree", "finished"),
    ]
    assert b.core.calls == ["search", "submit_tree"]
    assert set(b.core.headers) == {f"Bearer {TOKEN}"}
    assert agent.seen()["config"] == [["mode", "read-only"]]
    assert agent.seen()["chosen"] == ["allow_once"]
    air = agent.seen()["capabilities"]["_meta"]["jetbrains"]["air"]
    assert air == {"version": 1, "capabilities": ["sessionFailure"]}


ENDS = {
    "edit": None,
    "shell": {"shell": "echo hi"},
    "shell-asks": {"shell_asks": "echo hi > x"},
    "other-server": {"foreign": ["other", "search"]},
    "not-on-the-list": {"foreign": ["groundly", "review_answers"]},
    "resources": {"foreign": ["codex", "list_mcp_resources"]},
    "unnamed": {"tool_update": None},
}


@pytest.mark.parametrize("name", ENDS)
async def test_what_ends_a_run_with_codex(tmp_path, name):
    target = tmp_path / "edited"
    agent = fake(tmp_path, steps=[ENDS[name] or {"edit": str(target)}])
    async with bridge(agent) as b:
        events = await b.run()
        assert await b.sandboxes() == []
    assert len(of(events, "violation")) == 1
    assert end(events).outcome == "violated"
    assert "allow_once" not in agent.seen().get("chosen", [])
    assert not target.exists()


async def test_arguments_that_look_like_a_groundly_call_are_not_one(tmp_path):
    """Without the adapter's mark, `rawInput` may be arguments the model wrote."""
    step = {"tool_update": None, "raw_input": {"server": "groundly", "tool": "search"}}
    async with bridge(fake(tmp_path, steps=[step])) as b:
        events = await b.run()
    assert end(events).outcome == "violated"
    assert of(events, "tool") == []


@pytest.mark.parametrize(
    "step,named",
    [({"edit": "/dev/null"}, "apply_patch"), ({"foreign": ["other", "SECRET"]}, "other")],
)
async def test_the_log_names_only_codexs_own_tools(tmp_path, caplog, step, named):
    async with bridge(fake(tmp_path, steps=[step])) as b:
        await b.run()
    (logged,) = [r.getMessage() for r in caplog.records if r.name == "groundly_bridge.session"]
    assert logged.endswith(f"tool {named}")
    assert "SECRET" not in caplog.text


async def test_leaving_read_only_fails_the_run(tmp_path):
    async with bridge(fake(tmp_path, steps=[{"set_mode": "agent"}, SEARCH])) as b:
        events = await b.run()
    assert end(events).outcome == "failed"
    assert end(events).cause == "the agent left the permission mode"


async def test_no_prompt_without_read_only(tmp_path):
    agent = fake(tmp_path, mode_takes=False, steps=[SEARCH])
    async with bridge(agent) as b:
        events = await b.run()
    assert end(events).cause == "the agent did not accept the permission mode"
    assert agent.seen()["prompts"] == []


DEAD = f"error sending request for url ({codex.DEAD_RENEWAL}/oauth/token) {SECRET}"
# (code, category, message), the sentence without a sign-in check and with one.
FAILURES = {
    "dead-renewal": ((-32603, "service", DEAD), codex.SIGNED_OUT, codex.ENDED),
    "auth-required": ((-32000, None, SECRET), codex.SIGNED_OUT, codex.ENDED),
    "usage-limit": ((-32003, "limit", SECRET), codex.LIMIT, codex.LIMIT),
    "rate-limit": ((-32603, "limit", SECRET), codex.LIMIT, codex.LIMIT),
    "service": ((-32603, "service", SECRET), codex.OUTAGE, codex.OUTAGE),
    "connection": ((-32603, "connection", SECRET), codex.OUTAGE, codex.OUTAGE),
}


@pytest.mark.parametrize("checked", [False, True])
@pytest.mark.parametrize("name", FAILURES)
async def test_each_failure_has_codexs_sentence(tmp_path, caplog, name, checked):
    (code, category, message), plain, after_a_check = FAILURES[name]
    failure = {"code": code, "category": category, "message": message}
    agent = fake(tmp_path, failure=failure)
    if checked:
        signed_in(agent)
    async with bridge(agent, checks=Passes()) as b:
        events = await b.run()
    assert end(events).outcome == "failed"
    assert end(events).cause == (after_a_check if checked else plain)
    assert SECRET not in caplog.text + repr(events)


@pytest.mark.parametrize("category", [None, 7, ["limit"]], ids=["no-meta", "number", "list"])
async def test_a_failure_without_a_category_keeps_the_neutral_sentence(tmp_path, category):
    failure = {"code": -32603, "category": category, "message": "x"}
    async with bridge(fake(tmp_path, failure=failure)) as b:
        events = await b.run()
    assert end(events).cause == "the agent's request to its provider failed"


@pytest.mark.parametrize(
    "meta",
    [None, [], {"jetbrains": []}, {"jetbrains": {"air": {"sessionFailure": "limit"}}}],
)
def test_a_meta_of_another_shape_is_no_known_failure(meta):
    assert codex.TALK.cause(Failure(-32603, meta=meta), False) is None


async def test_a_question_does_not_hold_up_a_run(tmp_path):
    agent = fake(tmp_path, steps=[{"ask_student": "Which chapter?"}, SEARCH])
    async with bridge(agent) as b:
        events = await b.run()
    assert end(events).outcome == "completed"
    assert agent.seen()["answers"] == ["cancel"]


async def test_a_readings_client_cancels_a_question():
    answer = await options._Client().create_elicitation(message="Which chapter?", mode="form")
    assert answer.action == "cancel"


async def test_groundlys_tools_that_do_not_start_are_named(tmp_path):
    async with bridge(fake(tmp_path, steps=[{"startup_failed": True}])) as b:
        events = await b.run()
    assert end(events).outcome == "failed"
    assert end(events).cause == "Groundly's tools did not start in the agent — try again"
    assert of(events, "violation") == []


async def test_a_reading_of_codex(tmp_path):
    model = {"id": "m1", "name": "Model", "efforts": [["low", "Low"]]}
    limited = {"id": "m2", "name": "Other", "error": {"code": -32003}}
    ok = fake(tmp_path / "ok", id="ok", models=[model])
    over = fake(tmp_path / "over", id="over", models=[model, limited])
    async with bridge(ok, over) as b:
        listed = await b.options("ok")
        refused = await b.options("over")
    assert [m["id"] for m in listed.json()["models"]] == ["m1"]
    assert refused.json()["detail"] == codex.LIMIT
