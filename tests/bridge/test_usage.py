"""The limit: what the bridge reads of an agent's quota, what it passes on and when it stops a
run before its prompt."""

import asyncio
import dataclasses
import json
import logging
import os
import sqlite3
import sys
from datetime import UTC, datetime, timedelta

import pytest
from acp.experimental.v2 import schema
from groundly_bridge import codex, usage
from groundly_bridge.profiles import CLAUDE_TALK, claude_profile
from groundly_bridge.usage import pools_of
from groundly_contracts.acp import Option
from groundly_telemetry import setup_tracing, shutdown_tracing

from tests.bridge.harness import (
    SANDBOX_TOKEN,
    TOKEN,
    UPDATE,
    Fake,
    bridge,
    end,
    of,
)
from tests.bridge.test_options import arrived, gone, model
from tests.bridge.test_profiles import install

NOW = datetime(2027, 1, 1, 12, 0, 30, tzinfo=UTC)
FULL = {"pools": []}


def meter(percent=None, window=None, resets_at=None, **more) -> dict:
    sent = {"meterId": "m", "usedPercent": percent, "window": window, "resetsAt": resets_at}
    return {k: v for k, v in (sent | more).items() if v is not None}


def pool(pool_id, meters=(), label=None, state="available", **more) -> dict:
    sent = {"poolId": pool_id, "label": label, "state": state, "meters": list(meters)}
    return {k: v for k, v in (sent | more).items() if v is not None}


def offered(*pairs) -> list[Option]:
    return [Option(id=i, label=label) for i, label in pairs]


def pools(sent: list[dict], talk=CLAUDE_TALK, models: list[Option] | None = None, now=NOW):
    answer = schema.QuotaStatusResponse.model_validate({"pools": sent})
    return pools_of(answer, talk, models or [], now)


def later(**more) -> str:
    return (datetime.now(UTC) + timedelta(**more)).isoformat()


def exhausted(label="Opus weekly", pool_id="seven_day_opus") -> dict:
    return pool(pool_id, [meter(100, "P7D")], label, "exhausted")


AT_LIMIT = {"pools": [pool("plan", [meter(100, "PT5H")], "Plan usage", "exhausted")]}
PAID = pool("extra_usage", [meter(1)], "Extra usage")
MODELS = [model("opus", name="Opus 5"), model("sonnet", name="Sonnet")]


async def test_claudes_answer_becomes_pools(tmp_path):
    reset = datetime.now(UTC).replace(second=0, microsecond=0) + timedelta(hours=2)
    sent = [
        pool(
            "plan",
            [meter(42.5, "PT5H", reset.isoformat()), meter(10, "P7D")],
            "Plan usage",
        ),
        pool("seven_day_opus", [meter(100, "P7D")], "Opus weekly", "exhausted"),
        pool(
            "extra_usage",
            [meter(5, used=1.25, limit=25.0, remaining=23.75, unit="USD")],
            "Extra usage",
        ),
    ]
    async with bridge(Fake(tmp_path, models=MODELS, quota={"pools": sent})) as b:
        r = await b.usage()
    assert r.status_code == 200, r.text
    resets = reset.strftime("%Y-%m-%dT%H:%M:%SZ")

    def shown(label, used, window, resets_at=None):
        return {"label": label, "used": used, "window": window, "resets_at": resets_at}

    assert r.json() == {
        "update_command": None,
        "pools": [
            {
                "label": "Plan",
                "paid": False,
                "models": None,
                "own_allowance": False,
                "state": "available",
                "meters": [
                    shown("5-hour limit", 42.5, "PT5H", resets),
                    shown("Weekly limit", 10, "P7D"),
                ],
            },
            {
                "label": "Opus 5",
                "paid": False,
                "models": ["opus"],
                "own_allowance": False,
                "state": "exhausted",
                "meters": [shown("Weekly limit", 100, "P7D")],
            },
            {
                "label": "Paid usage",
                "paid": True,
                "models": None,
                "own_allowance": False,
                "state": "available",
                "meters": [shown("Limit", 5, None)],
            },
        ],
    }


def test_codexs_answer_becomes_pools():
    sent = [
        pool("codex", [meter(7, "P30D", label="30d limit")]),
        pool("credits", [meter()]),
        pool("limit:gpt-x", [meter(1, "PT5H")]),
    ]
    general, paid, one = pools(sent, codex.TALK, offered(("gpt-x", "GPT X")))
    assert (general.label, general.models, general.paid) == ("Plan", None, False)
    assert [m.label for m in general.meters] == ["30-day limit"]
    assert (paid.label, paid.paid, paid.models) == ("Paid usage", True, None)
    assert (one.label, one.paid, one.models) == ("GPT X", False, ["gpt-x"])


@pytest.mark.parametrize(
    ("talk", "one_id", "own"),
    [(codex.TALK, "limit:gpt-x", True), (CLAUDE_TALK, "seven_day_gpt-x", False)],
    ids=["codex", "claude"],
)
def test_only_codexs_pool_for_a_model_is_an_allowance_of_its_own(talk, one_id, own):
    sent = [pool(talk.general_pool), pool(talk.paid_pool), pool(one_id)]
    found = pools(sent, talk, offered(("gpt-x", "GPT X")))
    assert [p.own_allowance for p in found] == [False, False, own]


@pytest.mark.parametrize(
    ("name", "models", "covered", "label"),
    [
        ("Opus weekly", [("a", "Opus 5"), ("b", "Opus 4.6"), ("s", "Sonnet")], ["a", "b"], None),
        (
            "GPT-5.3-Codex-Spark",
            [("gpt-5.3-codex-spark", "Spark"), ("gpt-5.3-codex", "GPT-5.3-Codex")],
            ["gpt-5.3-codex-spark"],
            "Spark",
        ),
        ("Haiku", [("a", "Opus 5")], [], "Another model"),
        ("Opus weekly", [], [], "Another model"),
        ("!!!", [("a", "???")], [], "Another model"),
    ],
    ids=["family", "whole-name", "no-match", "no-models", "no-words"],
)
def test_a_pool_covers_the_offered_models_it_names(name, models, covered, label):
    (found,) = pools([pool("seven_day_x", [meter(3)], name)], models=offered(*models))
    assert found.models == covered
    assert found.label == (label or ", ".join(text for _, text in models[:2]))
    assert [m.used for m in found.meters] == [3]


def test_a_pool_without_a_label_is_named_by_its_id():
    models = offered(("a", "Opus 5"))
    (found,) = pools([pool("seven_day_opus", [meter(3)])], models=models)
    assert found.models == ["a"]


def test_odd_values_are_cut():
    def only(**more):
        (found,) = pools([pool("plan", [meter(**more)])])
        return found.meters[0]

    assert [only(percent=u).used for u in (-1, 250, 99.9)] == [0, 100, 99.9]
    assert [only(percent=u).used for u in (float("nan"), float("inf"))] == [None, None]
    assert only(percent=3, status="exceeded").used == 100
    assert only(status="exceeded").used == 100
    for window in ("P1Y", "P1DT1H", "PT10000H", "PT5S", "P7D\n", "x" * 100):
        assert (only(window=window).window, only(window=window).label) == (None, "Limit")
    assert only(window="PT30M").label == "30-minute limit"
    assert only(resets_at="2027-01-01T13:00:01+00:00").resets_at == datetime(
        2027, 1, 1, 13, 1, tzinfo=UTC
    )
    assert only(resets_at="2027-01-01T15:00:00+02:00").resets_at == datetime(
        2027, 1, 1, 13, 0, tzinfo=UTC
    )
    for reset in (NOW.isoformat(), "2026-12-31T00:00:00Z", "2028-02-06T00:00:00Z"):
        assert only(resets_at=reset).resets_at is None
    assert only(resets_at="9999-12-31T23:59:59Z").resets_at is None

    weekly = [meter(1, "P7D"), meter(2, "P1W"), meter(3, "P7D"), meter(4), meter(5)]
    (found,) = pools([pool("plan", weekly, state="unavailable")])
    assert [m.label for m in found.meters] == [
        "Weekly limit",
        "Other weekly limit",
        "Other weekly limit 2",
        "Limit",
        "Other limit",
    ]
    assert found.state == "unknown"
    assert pools([pool("plan", state=None)])[0].state == "unknown"

    assert pools([pool("tangerine", [meter(1)], "Org")]) == []
    assert pools([pool("seven_day_x", label="y" * 10_000)])[0].label == "Another model"
    many = offered(*((f"o{n}", f"Opus {n} " + "z" * 80) for n in range(50)))
    (found,) = pools([pool("seven_day_opus", label="Opus")], models=many)
    assert (len(found.label), len(found.models)) == (100, 50)

    assert len(pools([pool("plan", [meter(1)] * 30)])[0].meters) == 10
    unknown = [pool(f"u{n}") for n in range(30)]
    assert [p.label for p in pools([*unknown, pool("plan")])] == ["Plan"]
    assert len(pools([pool("plan")] * 30)) == 20


def test_a_long_answer_is_read_only_as_far_as_the_pools_kept(monkeypatch):
    matched = []

    def covered(pool, offered, prefix):
        matched.append(pool.pool_id)
        return []

    monkeypatch.setattr(usage, "_covered", covered)
    sent = [pool(f"u{n}") for n in range(30)] + [pool(f"seven_day_{n}") for n in range(1000)]
    assert len(pools(sent)) == len(matched) == 20


async def test_the_agent_cannot_leave_the_mode_while_its_limit_is_read(tmp_path):
    fake = Fake(tmp_path, quota={"pools": [], "leaves_mode": True})
    async with bridge(fake) as b:
        ended = end(await b.run())
    assert ended.outcome == "completed", ended.cause
    # What the agent was in when the prompt reached it.
    assert fake.seen()["mode_at_prompt"] == CLAUDE_TALK.mode


async def test_a_usage_reading_gets_no_token_no_tool_and_no_prompt(tmp_path):
    fake = Fake(tmp_path, models=MODELS, quota=FULL)
    options = claude_profile().session_meta
    fake.profile = dataclasses.replace(fake.profile, session_meta=options)
    async with bridge(fake) as b:
        r = await b.usage()
        assert await b.sandboxes() == []
    assert (r.status_code, r.json()) == (200, {"pools": [], "update_command": None})
    seen = fake.seen()
    assert (seen["mcp_servers"], seen["prompts"], seen["system_prompt"]) == ([], [], None)
    assert (seen["meta"], seen["config"], seen["quota_asked"]) == (options, [], 1)
    (launch,) = b.launched
    sent = launch.model_dump_json()
    assert SANDBOX_TOKEN not in sent and TOKEN not in sent
    assert b.core.headers == []
    assert gone(seen["pid"])
    assert not os.path.exists(seen["cwd"])


async def test_an_older_adapter_names_its_update(tmp_path):
    fake = Fake(tmp_path, models=MODELS)
    async with bridge(fake) as b:
        r = await b.usage()
        assert await b.sandboxes() == []
    assert (r.status_code, r.json()) == (200, {"pools": [], "update_command": UPDATE})
    assert not fake.seen_file.exists()  # no session was opened


def test_only_claude_has_an_update_command():
    assert claude_profile().update_command == (
        "npm install -g @agentclientprotocol/claude-agent-acp"
    )
    assert codex.codex_profile().update_command is None


@pytest.mark.parametrize(
    "how",
    [{"error": {"code": -32603, "data": "SECRET-DATA"}}, {"silent": True}, None],
    ids=["error", "silent", "exits"],
)
async def test_an_unreadable_limit_is_an_error(tmp_path, caplog, how):
    argv = None if how else (sys.executable, "-c", "raise SystemExit(3)")
    fake = Fake(tmp_path, argv=argv, quota=how)
    # The limit covers the launch too, and the fake agent alone takes a second or more.
    async with bridge(fake, usage_limit=5) as b:
        r = await b.usage()
        assert await b.sandboxes() == []
    assert r.status_code == 502, r.text
    assert "SECRET" not in r.text + caplog.text
    if how:
        assert fake.seen()["quota_asked"] == 1


async def test_the_time_starts_with_the_turn(tmp_path):
    async with bridge(Fake(tmp_path, models=MODELS, quota=FULL), usage_limit=5) as b:
        b.gate.open.clear()
        models = asyncio.create_task(b.options())
        await arrived(b)
        usage = asyncio.create_task(b.usage())
        await asyncio.sleep(6)
        b.gate.open.set()
        assert (await models).status_code == 200
        r = await usage
    assert r.status_code == 200, r.text


async def test_a_launch_that_outlasts_both_limits_is_a_504(tmp_path):
    async with bridge(Fake(tmp_path, quota=FULL), options_limit=0.3, usage_limit=0.2) as b:
        b.gate.open.clear()
        r = await b.usage()
        b.gate.open.set()
    cause = "Fake did not give its limit in time"
    assert (r.status_code, r.json()) == (504, {"detail": cause})


@pytest.mark.parametrize("talk", [CLAUDE_TALK, codex.TALK], ids=["claude", "codex"])
@pytest.mark.parametrize("paid", [False, True], ids=["alone", "beside-paid"])
async def test_a_run_at_the_limit_gets_no_prompt(tmp_path, talk, paid):
    general = talk.general_pool
    sent = [pool(general, [meter(100, "PT5H")], state="exhausted")]
    if paid:
        sent.append(pool(talk.paid_pool, [meter(1)]))
    fake = Fake(tmp_path, talk=talk, quota={"pools": sent})
    async with bridge(fake) as b:
        events = await b.run()
        assert await b.sandboxes() == []
    ended = end(events)
    assert (ended.outcome, ended.cause) == (
        "failed",
        "Fake's 5-hour limit is reached. Try again later.",
    )
    assert (of(events, "started"), fake.seen()["prompts"]) == ([], [])


@pytest.mark.parametrize("chosen", ["opus", "sonnet", None])
async def test_a_models_limit_stops_only_that_model(tmp_path, chosen):
    fake = Fake(tmp_path, models=MODELS, quota={"pools": [exhausted()]})
    picked = Option(id=chosen, label="Opus 5" if chosen == "opus" else "Sonnet") if chosen else None
    async with bridge(fake) as b:
        ended = end(await b.run(model=picked))
    if chosen == "opus":
        cause = "Fake's weekly limit for Opus 5 is reached. Try again later."
        assert (ended.outcome, ended.cause, fake.seen()["prompts"]) == ("failed", cause, [])
    else:
        assert (ended.outcome, fake.seen()["prompts"]) == ("completed", ["do it"])


@pytest.mark.parametrize("talk", [codex.TALK, CLAUDE_TALK], ids=["codex", "claude"])
async def test_a_used_up_general_pool_and_a_model_with_its_own(tmp_path, talk):
    one_id = "limit:gpt-x" if talk is codex.TALK else "seven_day_gpt-x"
    sent = [
        pool(talk.general_pool, [meter(100, "PT5H")], state="exhausted"),
        pool(one_id, [meter(1, "PT5H")]),
    ]
    fake = Fake(tmp_path, talk=talk, models=[model("gpt-x", name="GPT X")], quota={"pools": sent})
    async with bridge(fake) as b:
        ended = end(await b.run(model=Option(id="gpt-x", label="GPT X")))
    if talk is codex.TALK:
        assert (ended.outcome, fake.seen()["prompts"]) == ("completed", ["do it"]), ended.cause
    else:
        assert (ended.outcome, fake.seen()["prompts"]) == ("failed", [])


@pytest.mark.parametrize(
    "script",
    [
        {},
        {"quota": FULL},
        {"quota": {"error": {"code": -32603, "data": "SECRET-DATA"}}},
        {"quota": {"silent": True}},
        {"quota": {"raw": {"pools": "SECRET-POOLS"}}},
    ],
    ids=["no-capability", "no-pools", "error", "silent", "invalid"],
)
async def test_a_run_starts_when_its_limit_is_not_known(tmp_path, caplog, script):
    caplog.set_level(logging.DEBUG)
    fake = Fake(tmp_path, **script)
    # Here the limit covers the question alone.
    async with bridge(fake, usage_limit=0.5) as b:
        ended = end(await b.run())
    assert ended.outcome == "completed", ended.cause
    assert fake.seen()["prompts"] == ["do it"]
    assert "SECRET" not in caplog.text
    assert fake.seen().get("quota_asked", 0) == ("quota" in script)
    # The answer itself was invalid, not the request refused.
    assert ("limit not read: ValidationError" in caplog.text) == ("raw" in script.get("quota", {}))


async def test_a_stop_during_the_question_stops_the_run(tmp_path):
    fake = Fake(tmp_path, quota={"silent": True})
    async with bridge(fake, usage_limit=60, stop_grace=1) as b:
        assert (await b.start()).status_code == 202
        async with asyncio.timeout(20):
            while not (fake.seen_file.exists() and fake.seen().get("quota_asked")):
                await asyncio.sleep(0.02)
        async with asyncio.timeout(3):
            await b.client.post("/runs/1/stop")
            events = await b.ended()
        assert await b.sandboxes() == []
    assert end(events).outcome == "stopped"
    assert fake.seen()["prompts"] == []


@pytest.mark.parametrize(
    ("talk", "data", "cause"),
    [
        (
            CLAUDE_TALK,
            {"errorKind": "rate_limit"},
            "Claude's rate or usage limit is reached — try again later",
        ),
        (codex.TALK, None, codex.LIMIT),
    ],
    ids=["claude", "codex"],
)
async def test_a_quota_error_keeps_todays_sentence(tmp_path, talk, data, cause):
    fake = Fake(tmp_path, talk=talk, prompt_error={"code": -32003, "data": data})
    async with bridge(fake) as b:
        assert end(await b.run()).cause == cause


@pytest.mark.skipif(sys.platform == "win32", reason="the stand-in is a script")
async def test_the_linux_switches_reach_the_agent(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    path = install(home / "p")
    node = home / "p/bin/node"
    node.write_bytes(b"\x7fELF")
    monkeypatch.setattr("groundly_bridge.profiles._run_node", lambda node, env: b"v22.0.0\n")
    launch = claude_profile(platform="linux").resolve(path)
    # All of it but the PATH and the folders, which the stand-in install cannot honour.
    taken = {k: v for k, v in launch.env.items() if k != "PATH" and not k.endswith("_DIR")}
    monkeypatch.setenv("CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC", "1")
    fake = Fake(tmp_path / "fake", models=MODELS, quota=FULL)
    own = fake.profile.resolve("")
    own = dataclasses.replace(own, env=own.env | taken)
    fake.profile = dataclasses.replace(fake.profile, resolve=lambda path: own)

    def reached_agent() -> None:
        found = fake.seen()["switches"]
        for name in ("DISABLE_TELEMETRY", "DISABLE_ERROR_REPORTING", "DISABLE_AUTOUPDATER"):
            assert found.get(name) == "1", name
        assert "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC" not in found
        fake.seen_file.unlink()

    async with bridge(fake) as b:
        assert end(await b.run()).outcome == "completed"
        reached_agent()
        assert (await b.options()).status_code == 200
        reached_agent()
        assert (await b.usage()).status_code == 200
        reached_agent()


CANARIES = ("NAME-CANARY", "canary@example.com", "PLAN-CANARY", "https://canary.example/x")


@pytest.mark.parametrize("talk", [CLAUDE_TALK, codex.TALK], ids=["claude", "codex"])
async def test_nothing_private_leaves_the_bridge(tmp_path, caplog, talk):
    name, email, plan, link = CANARIES
    private = {
        "description": f"{name} {email} {plan}",
        "url": link,
        "_meta": {"account": email, "plan": plan},
    }

    def secret(pool_id, label=plan, state="available", used=1) -> dict:
        one = meter(used, "P7D", label=name, meterId=email, _meta={"x": plan})
        return pool(pool_id, [one], label, state, **private)

    sent = [secret(talk.general_pool), secret(talk.paid_pool)]
    sent += [secret(f"seven_day_{name}", email, "exhausted", 100)]
    sent += [secret(f"{plan}-{name}", f"{name} {email}", "exhausted", 100)]
    error = {"code": -32603, "data": {"account": email, "plan": plan}}
    db = tmp_path / "traces.db"
    setup_tracing("groundly-bridge", db)
    try:
        said = ""
        for n, quota in enumerate(({"pools": sent}, {"error": error})):
            fake = Fake(tmp_path / str(n), talk=talk, models=MODELS, quota=quota)
            with caplog.at_level(logging.DEBUG, logger="groundly_bridge"):
                async with bridge(fake) as b:
                    r = await b.usage()
                    events = await b.run()
            said += r.text + json.dumps([e.model_dump() for e in events])
            if n == 0:
                found = r.json()["pools"]
                # Claude's unknown pool is left out; Codex's two are for a model it does not offer.
                labels = ["Plan", "Paid usage", "Another model"]
                labels += ["Another model"] if talk is codex.TALK else []
                assert [p["label"] for p in found] == labels
                assert all(p["meters"] for p in found)
    finally:
        shutdown_tracing()
    with sqlite3.connect(db) as conn:
        spans = conn.execute("select name, attributes from spans").fetchall()
    said += caplog.text + json.dumps(spans)
    for canary in (*CANARIES, "SECRET-AGENT-TEXT"):
        assert canary not in said, canary
