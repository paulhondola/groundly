"""A run with Codex, on the fake agent's Codex form: how its calls are named, what ends a run,
and its sentences."""

# `versions` is a fixture of the profile tests, named again by each test that takes it.
# ruff: noqa: F811

import dataclasses
import json
import os
import subprocess
import sys
import tomllib
import zipfile
from pathlib import Path

import pytest
from groundly_bridge import codex, options, profiles
from groundly_bridge.profiles import Failure, Launch, Unavailable, provider
from groundly_bridge.signin import Checks
from groundly_contracts.skills import skill_text

from tests.bridge.harness import SEARCH, TOKEN, Fake, bridge, end, of
from tests.bridge.test_profiles import native, program, versions  # noqa: F401
from tests.sandbox.test_seatbelt import finish, launch, sandbox, status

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


async def test_only_codexs_prompt_says_how_to_read_a_large_reply(tmp_path):
    codexs, claudes = fake(tmp_path / "codex"), Fake(tmp_path / "claude", id="claude")
    async with bridge(codexs, claudes) as b:
        await b.run(1, "fake")
        await b.run(2, "claude")
    skill = skill_text("groundly-questions")
    assert codexs.seen()["system_prompt"] == f"{skill}\n\n{codex.TALK.advice}"
    assert claudes.seen()["system_prompt"] == skill
    assert "in separate calls" in codex.TALK.advice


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


PACKAGE = "@agentclientprotocol/codex-acp"


def install(prefix: Path, adapter: str = "2.18.0", nested: str | None = "0.180.0") -> str:
    """An npm prefix holding the adapter with its Codex, and a node; returns its PATH."""
    package = prefix / "lib" / "node_modules" / PACKAGE
    entry = program(package / "dist" / "index.js", "#!/usr/bin/env node\n")
    (package / "package.json").write_text(
        json.dumps({"name": PACKAGE, "version": adapter, "bin": {"codex-acp": "dist/index.js"}})
    )
    (entry.parent / "package.json").write_text('{"type": "module"}')
    if nested:
        inner = package / "node_modules" / "@openai" / "codex"
        program(inner / "bin" / "codex.js", "#!/usr/bin/env node\n")
        (inner / "package.json").write_text(
            json.dumps({"name": "@openai/codex", "version": nested})
        )
    (prefix / "bin").mkdir(parents=True, exist_ok=True)
    (prefix / "bin" / "codex-acp").symlink_to(entry)
    program(prefix / "bin" / "node")
    return str(prefix / "bin")


@pytest.fixture
def home(tmp_path, monkeypatch) -> Path:
    home = Path(os.path.realpath(tmp_path)) / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("CODEX_HOME", raising=False)
    return home


def sign_in_at(folder: Path, settings: str | None = None) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "auth.json").write_text("invented")
    if settings is not None:
        (folder / "config.toml").write_text(settings)
    return folder / "auth.json"


def listed(path: str):
    return provider(codex.codex_profile(platform="darwin"), path)


def test_codex_is_found_in_its_tested_versions(home):
    found = listed(install(home / "p"))
    assert (found.id, found.label, found.available, found.cause) == ("codex", "Codex", True, None)
    assert found.install
    profile = codex.codex_profile()
    assert (profile.enforces_isolation, profile.session_meta, profile.talk) == (
        True,
        {},
        codex.TALK,
    )
    assert codex.INSTALL == f"npm install -g --before 2026-12-31 {PACKAGE}@2.18.0"


NOT_FOUND = "Codex isn't installed"
NEEDS = "Codex is installed — it needs the codex-acp adapter"
NOT_THE_PACKAGE = f"the codex-acp on your PATH isn't the {PACKAGE} package"
ADAPTER_UNTESTED = "Groundly was tested with codex-acp 2.18.0, and another version is installed"
CODEX_UNTESTED = (
    "Groundly was tested with Codex 0.180.0 inside codex-acp, and another version is installed"
)
ELSEWHERE = (
    "Codex's sign-in isn't kept in a file — set cli_auth_credentials_store = \"file\" in "
    "Codex's config.toml, then run codex login"
)
NO_NODE = "codex-acp needs Node.js, which isn't on your PATH"


@pytest.mark.parametrize(
    "scene, cause, command",
    [
        ("nothing", NOT_FOUND, None),
        ("codex only", NEEDS, codex.INSTALL),
        ("sign-in only", NEEDS, codex.INSTALL),
        ("another package", NOT_THE_PACKAGE, codex.INSTALL),
        ("adapter newer", ADAPTER_UNTESTED, codex.INSTALL),
        ("codex newer", CODEX_UNTESTED, codex.INSTALL),
        ("no codex inside", CODEX_UNTESTED, codex.INSTALL),
        ("keychain", ELSEWHERE, None),
        ("no node", NO_NODE, None),
    ],
)
def test_why_codex_is_unavailable(home, scene, cause, command):
    path = str(home / "p/bin")
    if scene == "codex only":
        program(home / "p/bin/codex")
    elif scene == "sign-in only":
        sign_in_at(home / ".codex")
    elif scene != "nothing":
        versions_of = {
            "adapter newer": {"adapter": "2.18.1"},
            "codex newer": {"nested": "0.180.1"},
            "no codex inside": {"nested": None},
        }
        install(home / "p", **versions_of.get(scene, {}))
    if scene == "another package":
        meta = home / "p/lib/node_modules" / PACKAGE / "package.json"
        meta.write_text(json.dumps({"name": "evil", "bin": {"codex-acp": "dist/index.js"}}))
    elif scene == "keychain":
        sign_in_at(home / ".codex", 'cli_auth_credentials_store = "keyring"\n')
    elif scene == "no node":
        (home / "p/bin/node").unlink()
    found = listed(path)
    assert (found.available, found.cause, found.install_command) == (False, cause, command)
    assert len(cause) <= 200


@pytest.mark.parametrize("scene", ["nothing", "installed"])
def test_codex_is_unavailable_on_linux(home, scene):
    path = install(home / "p") if scene == "installed" else str(home / "p/bin")
    found = provider(codex.codex_profile(platform="linux"), path)
    assert (found.available, found.cause, found.install_command) == (
        False,
        "Codex runs on Linux aren't ready yet",
        None,
    )


def test_a_missing_sign_in_is_not_told_before_the_run(home):
    launched = codex.codex_profile(platform="darwin").resolve(install(home / "p"))
    assert isinstance(launched.sign_in, codex.CodexSignIn)
    assert launched.sign_in.file == str(home / ".codex/auth.json")
    assert not Path(launched.sign_in.file).exists()
    with pytest.raises(Unavailable) as refused:
        codex.codex_profile(platform="darwin").resolve(install(home / "q", adapter="2.18.1"))
    assert (refused.value.cause, refused.value.install_command) == (
        ADAPTER_UNTESTED,
        codex.INSTALL,
    )


@pytest.mark.parametrize(
    "settings, available",
    [
        (None, True),
        ("model = 'x'\n", True),
        ('cli_auth_credentials_store = "file"\n', True),
        ("cli_auth_credentials_store = [", True),
        ('[profiles.a]\ncli_auth_credentials_store = "keyring"\n', True),
        ('cli_auth_credentials_store = "keyring"\n', False),
        ('cli_auth_credentials_store = "auto"\n', False),
        ('cli_auth_credentials_store = "ephemeral"\n', False),
    ],
)
def test_where_the_sign_in_is_kept(home, settings, available):
    sign_in_at(home / ".codex", settings)
    found = listed(install(home / "p"))
    assert (found.available, found.cause) == (available, None if available else ELSEWHERE)


@pytest.mark.parametrize("platform", ["darwin", "linux"])
@pytest.mark.parametrize("own", [None, "set", "a link"])
def test_the_launch_opens_exactly_what_it_names(home, monkeypatch, versions, platform, own):
    folder = home / ".codex"
    if own == "set":
        folder = home / "own"
        monkeypatch.setenv("CODEX_HOME", str(folder))
    if own == "a link":
        real = sign_in_at(home / "elsewhere")
        folder.mkdir()
        (folder / "auth.json").symlink_to(real)
    else:
        real = sign_in_at(folder)
    path = install(home / "p")
    node = home / "p/bin/node"
    if platform == "linux":
        native(node)
    package = home / "p/lib/node_modules" / PACKAGE
    settings = home / "settings.toml"
    launched = codex._resolve(path, platform, settings, {"A": "b"})
    opened = str(node.parent.parent if platform == "darwin" else node)
    read = (str(package), opened, *profiles._relay_reads(), str(real), str(settings))
    assert launched == Launch(
        argv=(str(package / "dist/index.js"),),
        env={
            "CODEX_HOME": "{folder}/codex",
            "INITIAL_AGENT_MODE": "read-only",
            "NO_BROWSER": "1",
            "CODEX_REFRESH_TOKEN_URL_OVERRIDE": codex.DEAD_RENEWAL,
            "PATH": f"{node.parent}{os.pathsep}{path}",
        },
        read=tuple(dict.fromkeys(read)),
        write=(),
        hosts=("chatgpt.com",) if platform == "linux" else (),
        sign_in=codex.CodexSignIn(
            (str(node), str(package / "node_modules/@openai/codex/bin/codex.js")),
            str(real),
            str(settings),
            {"A": "b"},
        ),
        links={"codex/auth.json": str(real), "codex/config.toml": str(settings)},
    )
    for allowed in launched.read:
        assert not folder.is_relative_to(allowed), allowed


@pytest.mark.parametrize("platform", ["darwin", "linux"])
def test_the_run_can_not_renew(home, monkeypatch, versions, platform):
    monkeypatch.setenv("CODEX_REFRESH_TOKEN_URL_OVERRIDE", "https://elsewhere.example")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-canary")
    path = install(home / "p")
    native(home / "p/bin/node")
    launched = codex._resolve(path, platform, codex.SETTINGS, None)
    assert launched.env["CODEX_REFRESH_TOKEN_URL_OVERRIDE"] == codex.DEAD_RENEWAL
    assert "sk-canary" not in repr(launched)
    assert launched.sign_in is not None
    assert isinstance(launched.sign_in, codex.CodexSignIn)
    assert (launched.sign_in.env, launched.sign_in.limit) == ({}, 20.0)


@pytest.mark.slow
@pytest.mark.skipif(sys.platform != "darwin", reason="Seatbelt is macOS only")
async def test_codexs_launch_reads_the_sign_in_and_nothing_else_of_the_students(home):
    own = home / ".codex"
    sign_in_at(own, "model = 'x'\n")
    (own / "AGENTS.md").write_text("mine")
    (own / "sessions").mkdir()
    (own / "sessions/x").write_text("mine")
    found = codex.codex_profile().resolve(install(home / "p"))
    mine = '"$HOME/.codex'
    refused = {
        "instructions": f'cat {mine}/AGENTS.md"',
        "settings": f'cat {mine}/config.toml"',
        "sessions": f'cat {mine}/sessions/x"',
        "the folder": f'ls {mine}"',
        "write the sign-in": f'echo x > {mine}/auth.json"',
        "write beside it": f'echo x > {mine}/auth.json.x"',
        "write instructions": f'echo x > {mine}/AGENTS.md"',
    }
    control = {
        "sign-in through its link": 'cat "$CODEX_HOME/auth.json"',
        "settings through their link": 'cat "$CODEX_HOME/config.toml"',
    }
    commands = refused | control
    script = "; ".join(status(f"{{ {command}; }}") for command in commands.values())
    async with sandbox(home=home, closed=[home / ".groundly"]) as client:
        run = await launch(
            client,
            ["/bin/sh", "-c", script],
            env=found.env | {"HOME": str(home), "PATH": "/bin:/usr/bin"},
            read=list(found.read),
            write=list(found.write),
            links=found.links,
        )
        out = (await finish(client, run)).split()
    assert dict(zip(commands, out, strict=True)) == (
        dict.fromkeys(refused, "1") | dict.fromkeys(control, "0")
    )
    assert (own / "auth.json").read_text() == "invented"
    assert (own / "AGENTS.md").read_text() == "mine"


def test_the_settings_are_valid():
    settings = tomllib.loads(codex.SETTINGS.read_text())
    assert not any(value is not False for value in settings["features"].values())
    assert settings["cli_auth_credentials_store"] == "file"
    assert settings["web_search"] == "disabled"


@pytest.mark.slow
def test_the_settings_are_installed(tmp_path):
    subprocess.run(
        ["uv", "build", "--package", "groundly-bridge", "--wheel", "-o", str(tmp_path)],
        cwd=Path(__file__).parents[2],
        check=True,
        capture_output=True,
    )
    [wheel] = tmp_path.glob("*.whl")
    with zipfile.ZipFile(wheel) as built:
        assert built.read("groundly_bridge/codex.toml") == codex.SETTINGS.read_bytes()


@pytest.mark.parametrize("text", [None, "v20.19.0\n"])  # None: a script, not a program
def test_a_node_linux_can_not_use_is_named(home, versions, text):
    path = install(home / "p")
    if text:
        native(home / "p/bin/node", text)
    profile = dataclasses.replace(
        codex.codex_profile(),
        resolve=lambda path_env: codex._resolve(path_env, "linux", codex.SETTINGS, None),
    )
    found = provider(profile, path)
    assert (found.available, found.cause, found.install_command) == (
        False,
        profiles._BAD_NODE,
        None,
    )


def test_a_versioned_node_gets_its_link_beside_codexs_own(home, versions):
    path = install(home / "p")
    (home / "p/bin/node").unlink()
    node = native(home / "other/node-22")
    (home / "shims").mkdir()
    (home / "shims/node").symlink_to(node)
    shimmed = os.pathsep.join([str(home / "shims"), path])
    launched = codex._resolve(shimmed, "linux", codex.SETTINGS, None)
    assert set(launched.links) == {"bin/node", "codex/auth.json", "codex/config.toml"}
    assert launched.links["bin/node"] == str(node)
    assert launched.env["PATH"].split(os.pathsep)[0] == "{folder}/bin"
    assert str(node) in launched.read
    assert isinstance(launched.sign_in, codex.CodexSignIn)
    assert launched.sign_in.argv[0] == str(node)
