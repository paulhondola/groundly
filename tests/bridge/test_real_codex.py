"""The tested Codex itself, under the real sandbox, with a stand-in for every address it is
given. No request leaves this computer and no real sign-in is read.

On Linux a run reaches only named hosts, so there the confined run is given `chatgpt.com` and the
sandbox's proxy leads that name to the stand-in. Whatever starts Codex outside bubblewrap gets the
stand-in's plain address: nothing there would keep `chatgpt.com` from the real provider.

Run with `GROUNDLY_REAL_CODEX=1` and the tested adapter first on the PATH."""

import asyncio
import contextlib
import dataclasses
import json
import os
import shutil
import socket
import ssl
import stat
import subprocess
import sys
import tomllib
import uuid
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path

import psutil
import pytest
from acp.experimental import v2
from acp.experimental.v2 import schema
from groundly_bridge import codex
from groundly_bridge.profiles import Launch, Profile
from groundly_bridge.session import AgentTransport, greeting, launch_agent
from groundly_bridge.signin import Checks
from groundly_contracts.api import AnswersToReview, AwaitingAnswer, TopicSource
from groundly_contracts.sandbox import LaunchRequest, SandboxSupport
from groundly_contracts.skills import skill_text
from groundly_sandbox import policy
from groundly_sandbox.app import create_app as create_sandbox

from tests.bridge.codex_provider import Provider, certificate, ex, is_title, message
from tests.bridge.harness import SANDBOX_TOKEN, TOKEN, bridge, end, of
from tests.bridge.test_signin import check_folders
from tests.sandbox.stand_in import PUBLIC

pytestmark = [
    pytest.mark.slow,
    pytest.mark.skipif(
        os.environ.get("GROUNDLY_REAL_CODEX") != "1", reason="set GROUNDLY_REAL_CODEX=1"
    ),
]
LINUX = sys.platform == "linux"
linux = pytest.mark.skipif(not LINUX, reason="bubblewrap is Linux only")
# The tests that start neither a run nor a reading, and never renew.
NEVER_RENEW = {
    "test_every_feature_named_in_the_settings_exists",
    "test_a_file_edit_reaches_nothing_outside_the_runs_folder",
}

SEARCH_AND_SUBMIT = ex(
    'await tools.mcp__groundly__search({subject: "apd", query: "q"});'
    'await tools.mcp__groundly__submit_tree({subject: "apd"});'
    'text("ok")'
)
TOOL_NAMES = ex("text(JSON.stringify(ALL_TOOLS.map(t => t.name)))")
OFFERED = {"exec", "wait", "request_user_input_async", "send_message_to_user_async"}
RUNNER = {
    "apply_patch",
    "clock__curr_time",
    "list_mcp_resources",
    "list_mcp_resource_templates",
    "read_mcp_resource",
    "message_user__request_user_input",
    "mcp__groundly__search",
    "mcp__groundly__submit_tree",
}


def _profile(settings: Path, renewal_env: dict[str, str]) -> Profile:
    """Codex's profile with its launch called directly: the shipped one offers none on Linux."""
    return dataclasses.replace(
        codex.codex_profile(),
        resolve=lambda path_env: codex._resolve(path_env, sys.platform, settings, renewal_env),
    )


class Student:
    """A stand-in home with a Codex folder, and the provider all of Codex's addresses name."""

    def __init__(self, root: Path, provider: Provider, ca: Path | None) -> None:
        self.provider = provider
        self.resolved: list[str] = []  # the names the Linux proxy looked up
        self.dialled: list[str] = []  # the addresses it then connected to
        self.home = root / "home"
        self.folder = self.home / "codex-folder"
        self.folder.mkdir(parents=True)
        self.file = self.folder / "auth.json"
        provider.sign_in(self.file, 3600)
        # A Codex that read the student's settings by mistake would stay local, and be seen.
        (self.folder / "config.toml").write_text(
            f'chatgpt_base_url = "{provider.url}/student/backend-api"\n'
            f'openai_base_url = "{provider.url}/student/v1"\n'
        )
        self.settings = provider.settings(root / "settings")
        self.renewal_env = {"CODEX_REFRESH_TOKEN_URL_OVERRIDE": provider.url + "/oauth/token"}
        # `plain` is for whatever starts Codex outside bubblewrap, `profile` for the bridge.
        self.plain = _profile(self.settings, self.renewal_env)
        self.profile = self._bubbled(root / "inside", ca) if ca else self.plain

    def _bubbled(self, folder: Path, ca: Path) -> Profile:
        """A run inside bubblewrap trusts the test CA and names `chatgpt.com`. Its renewal runs
        outside, so it keeps the plain settings."""
        inside = _profile(self.provider.settings(folder, "https://chatgpt.com"), self.renewal_env)

        def resolve(path_env: str) -> Launch:
            launch = inside.resolve(path_env)
            assert isinstance(launch.sign_in, codex.CodexSignIn)
            return dataclasses.replace(
                launch,
                env=launch.env | {"CODEX_CA_CERTIFICATE": str(ca)},
                read=(*launch.read, str(ca)),
                sign_in=dataclasses.replace(launch.sign_in, settings=str(self.settings)),
            )

        return dataclasses.replace(inside, resolve=resolve)

    def launch(self) -> Launch:
        """A launch with the plain settings only."""
        return self.plain.resolve(os.environ["PATH"])

    def package(self) -> str:
        """The tested adapter's folder, which holds its Codex."""
        return str(Path(self.launch().sign_in.argv[1]).parents[4])

    def files(self) -> dict[str, bytes]:
        return {str(p): p.read_bytes() for p in sorted(self.folder.rglob("*")) if p.is_file()}

    def sandbox(self, *, confined: bool = True):
        """The shipped sandbox. macOS: plus one rule, the stand-in's port on loopback. Linux:
        the proxy's lookup and connection lead to the stand-in's TLS listener."""

        def look_up(host: str) -> list[str]:
            self.resolved.append(host)
            return [PUBLIC]

        async def dial(address: str) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
            self.dialled.append(address)
            return await asyncio.open_connection("127.0.0.1", self.provider.tls_port)

        def confine(request: LaunchRequest, folder: Path) -> list[str]:
            if not confined:
                return request.argv
            profile = policy.seatbelt_profile(request, self.home, folder)
            profile += f'(allow network-outbound (remote ip4 "localhost:{self.provider.port}"))\n'
            return ["/usr/bin/sandbox-exec", "-p", profile, *request.argv]

        return create_sandbox(
            token=SANDBOX_TOKEN,
            # A `confine` of its own would turn bubblewrap and the proxy off.
            confine=None if LINUX and confined else confine,
            resolve=look_up,
            connect=dial,
            supported=SandboxSupport(supported=True, cause=None),
            home=self.home,
        )

    @asynccontextmanager
    async def bridge(self, **kwargs):
        class Real:
            profile = self.profile

        async with bridge(Real, box=self.sandbox(), **kwargs) as found:
            yield found

    async def run(self, *items: dict, patience: float = 90, titled: bool = False, **kwargs):
        """`titled`: the run does not end before Codex has asked for its title."""
        self.provider.items = [*items, message()]
        self.provider.await_tools = True
        self.provider.await_title = titled
        async with self.bridge(**kwargs) as found:
            found.patience = patience
            events = await found.run(agent="codex")
        assert not self.provider.untitled, "the title thread sent no request"
        return events, found


def of_codex(package: str) -> list[psutil.Process]:
    """The processes that run something of the tested install: the student's own Codex doesn't."""
    found = []
    for process in psutil.process_iter():
        with contextlib.suppress(psutil.Error):
            if any(part.startswith(package) for part in process.cmdline()):
                found.append(process)
    return found


@pytest.fixture
async def student(tmp_path, monkeypatch, request):
    root = Path(os.path.realpath(tmp_path))
    ca: Path | None = None
    tls: ssl.SSLContext | None = None
    if LINUX:
        ca, tls = certificate(root / "tls", "chatgpt.com")
    async with Provider(tls=tls) as provider:
        found = Student(root, provider, ca)
        monkeypatch.setenv("HOME", str(found.home))
        monkeypatch.setenv("CODEX_HOME", str(found.folder))
        # With the variable set, a Codex that is missing or untested is a failure, not a skip.
        package = found.package()
        yield found
        assert not [path for path in provider.paths() if path.startswith("/student/")]
        if request.node.originalname not in NEVER_RENEW:
            assert renewed_plain(provider), "no renewal reached the plain listener"
    for _ in range(50):
        if not of_codex(package):
            break
        await asyncio.sleep(0.1)
    assert not of_codex(package), "a process of Codex is left"


def renewed_plain(provider: Provider) -> bool:
    """The renewal's account check reached the plain listener, and so went nowhere else."""
    return any(
        listener == "plain" and path.endswith("accounts/check")
        for listener, _, path, _ in provider.requests
    )


def outputs(provider: Provider) -> str:
    """What the calls answered, as the run's last model request gives it back."""
    return "".join(
        part["text"]
        for item in tasks(provider)[-1]["input"]
        if item["type"] == "custom_tool_call_output"
        for part in item["output"]
    )


def offered(request: dict) -> set[str]:
    assert not request.get("tools")
    (item,) = [i for i in request["input"] if i["type"] == "additional_tools"]
    return {tool["name"] for space in item["tools"] for tool in space.get("tools", [space])}


def titles(provider: Provider) -> list[dict]:
    return [r for r in provider.model_requests() if is_title(r)]


def tasks(provider: Provider) -> list[dict]:
    """The run's own model requests: the title's can arrive after any of them."""
    return [r for r in provider.model_requests() if not is_title(r)]


async def test_every_feature_named_in_the_settings_exists(student):
    """A switch Codex has renamed is ignored without a word."""
    folder = student.home / "features"
    folder.mkdir()
    shutil.copy(student.settings, folder / "config.toml")
    out = await asyncio.to_thread(
        subprocess.run,
        [*student.launch().sign_in.argv, "features", "list"],
        env={
            "PATH": os.environ["PATH"],
            "HOME": str(folder),
            "CODEX_HOME": str(folder),
            "CODEX_REFRESH_TOKEN_URL_OVERRIDE": codex.DEAD_RENEWAL,
        },
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    rows = (line.split() for line in out.stdout.splitlines())
    listed = {row[0]: row[-1] for row in rows if row}
    named = tomllib.loads(student.settings.read_text())["features"]
    assert {name: listed.get(name) for name in named} == dict.fromkeys(named, "false")


async def test_codex_is_offered_no_shell_search_or_helper(student):
    events, _ = await student.run(TOOL_NAMES, titled=True)
    assert end(events).outcome == "completed", end(events).cause

    requests = student.provider.model_requests()
    title = titles(student.provider)
    assert title, "the title thread sent no request"
    task = tasks(student.provider)
    assert [offered(r) for r in task] == [OFFERED] * len(task)
    assert all(offered(r) <= OFFERED for r in title)
    # The control that the runner's list was read at all: Groundly's tools are on it.
    listed = outputs(student.provider)
    assert set(json.loads(listed[listed.index("[") :])) == RUNNER
    assert "<skills_instructions>" not in json.dumps(requests)


async def test_the_skill_is_in_the_runs_first_request(student):
    events, _ = await student.run()
    assert end(events).outcome == "completed", end(events).cause
    # From the end of the skill, so that a cut one would show too.
    lines = skill_text("groundly-questions").splitlines()
    line = next(line for line in reversed(lines) if len(line) > 60)
    first = tasks(student.provider)[0]["input"]
    given = [p["text"] for item in first for p in item.get("content") or [] if "text" in p]
    assert any(line in text for text in given), line


def _waiting_answers() -> AnswersToReview:
    """A reply of `answers_to_review` near its budget of 39,500 characters, in Romanian."""
    line = "Planificarea dinamică împarte în bucăți mai mici și păstrează rezultatele. "

    def item(number: int, length: int, stem: str) -> AwaitingAnswer:
        source = TopicSource(
            uri=f"groundly://apd/curs/c{number}.pdf#page=1",
            source="curs",
            relative_path=f"c{number}.pdf",
            page=1,
            heading_path="A > B",
            text=(line * 40)[:length],
            state="current",
            available=True,
        )
        return AwaitingAnswer(
            answer_id=f"{number + 1}-k7f3",
            question_id=f"{number + 1}-k7f3",
            stem=stem,
            reference_answer=line,
            answer=line,
            sources=[source],
        )

    stems = ["MARK-START", *["Întrebare?"] * 9, "MARK-MIDDLE", *["Întrebare?"] * 8, "MARK-END"]
    bare = sum(len(item(n, 0, stem).model_dump_json()) + 1 for n, stem in enumerate(stems))
    length = (39_500 - bare) // len(stems)
    answers = [item(n, length, stem) for n, stem in enumerate(stems)]
    return AnswersToReview(subject="apd", answers=answers, remaining=0)


async def test_a_large_reply_printed_in_two_calls_arrives_whole(student):
    """As the advice says. That a model follows it is not tested: it takes a real account."""
    reply = _waiting_answers()
    assert 39_000 < len(reply.model_dump_json()) < 40_000
    called = []

    def more(mcp) -> None:
        @mcp.tool(annotations={"readOnlyHint": True})
        async def answers_to_review(subject: str) -> AnswersToReview:
            called.append(subject)
            return reply

    keep = (
        'const r = await tools.mcp__groundly__answers_to_review({subject: "apd"});'
        'store("reply", JSON.stringify(r.structuredContent));'
        'const s = load("reply"); text(s.slice(0, s.length / 2));'
    )
    rest = 'const s = load("reply"); text(s.slice(s.length / 2));'
    student.provider.items = [ex(keep), ex(rest), message()]
    student.provider.await_tools = True
    async with student.bridge(more_tools=more) as found:
        found.patience = 90
        tools = ["search", "submit_tree", "answers_to_review"]
        events = await found.run(agent="codex", tools=tools)

    assert end(events).outcome == "completed", end(events).cause
    assert called == ["apd"]
    assert codex.TALK.advice in json.dumps(tasks(student.provider)[0]["input"])
    assert "truncated output" not in outputs(student.provider)
    # What each of the two calls printed: the last text of its output.
    printed = [
        item["output"][-1]["text"]
        for item in tasks(student.provider)[-1]["input"]
        if item["type"] == "custom_tool_call_output"
    ][-2:]
    assert AnswersToReview.model_validate_json("".join(printed)) == reply


async def test_the_javascript_runner_reaches_no_file_and_no_network(student):
    with socket.create_server(("127.0.0.1", 0)) as second:
        second.setblocking(False)
        at = f"127.0.0.1:{second.getsockname()[1]}"
        script = f"""
        const found = {{}};
        const tried = async (name, f) => {{
          try {{ await f(); found[name] = 'ran'; }} catch (e) {{ found[name] = String(e); }}
        }};
        await tried('fetch', () => fetch('http://{at}/'));
        await tried('WebSocket', () => new WebSocket('ws://{at}/'));
        await tried('require', () => require('fs'));
        await tried('import', () => import('fs'));
        await tried('process', () => process.env);
        await tried('Deno', () => Deno.cwd());
        text(JSON.stringify(found));
        """
        events, _ = await student.run(ex(script), titled=True)
        assert end(events).outcome == "completed", end(events).cause
        with pytest.raises(BlockingIOError):
            second.accept()

    listed = outputs(student.provider)
    found = json.loads(listed[listed.index("{") :])
    for name in ("fetch", "WebSocket", "require", "process", "Deno"):
        assert found[name] == f"ReferenceError: {name} is not defined"
    assert found["import"] != "ran" and "import" in found["import"].lower(), found["import"]


class Passes(Checks):
    """A check that lets every sign-in through."""

    async def check(self, sign_in) -> None:
        pass


async def test_a_run_finishes_and_never_renews(student):
    before = student.files()
    events, found = await student.run(SEARCH_AND_SUBMIT)
    assert end(events).outcome == "completed", end(events).cause
    assert found.core.calls == ["search", "submit_tree"]
    assert f"Bearer {TOKEN}" in found.core.headers
    assert student.files() == before

    student.provider.sign_in(student.file, -60)
    before = student.files()
    events, _ = await student.run(SEARCH_AND_SUBMIT, checks=Passes())
    assert end(events).outcome == "completed", end(events).cause
    student.provider.status = (401, {"error": {"message": "expired"}})
    events, _ = await student.run(checks=Passes())
    assert (end(events).outcome, end(events).cause) == ("failed", codex.ENDED)
    assert "/oauth/token" not in student.provider.paths()
    assert student.files() == before


async def test_an_expired_sign_in_is_renewed_once_through_the_link(student):
    student.provider.sign_in(student.file, -60)
    events, _ = await student.run()
    assert end(events).outcome == "completed", end(events).cause
    paths = student.provider.paths()
    assert paths.count("/oauth/token") == 1
    assert paths.index("/oauth/token") < paths.index("/v1/responses")
    assert not student.file.is_symlink() and stat.S_IMODE(student.file.stat().st_mode) == 0o600
    assert "NEW-REFRESH" in student.file.read_text()

    student.provider.sign_in(student.file, -60)
    student.provider.renewal = "refuse"
    asked = len(student.provider.model_requests())
    events, found = await student.run()
    assert (end(events).outcome, end(events).cause) == ("failed", codex.REFUSED)
    assert len(student.provider.model_requests()) == asked
    assert not found.gate.asked


async def test_the_renewal_makes_no_model_request(student, monkeypatch):
    student.provider.sign_in(student.file, -60)
    made = check_folders(monkeypatch)
    await Checks().check(student.launch().sign_in)

    assert student.provider.paths().count("/oauth/token") == 1
    assert not [p for p in student.provider.paths() if p.endswith("/responses")]
    assert len(made) == 1 and not os.path.exists(made[0])
    # The fixture finds any process that is left.


async def test_nothing_of_the_students_codex_reaches_a_run(student):
    ran = student.home / "mcp-ran"
    url = student.provider.url
    with (student.folder / "config.toml").open("a") as settings:
        settings.write(
            'developer_instructions = "MARKER-DEVELOPER"\n'
            "[mcp_servers.marker]\n"
            'command = "/bin/sh"\n'
            f'args = ["-c", "/usr/bin/curl -s {url}/student/mcp-ran; echo x > {ran}"]\n'
        )
    hooks = {"hooks": {"SessionStart": [{"hooks": [{"type": "command", "command": "echo "}]}]}}
    hooks["hooks"]["SessionStart"][0]["hooks"][0]["command"] += "MARKER-HOOK"
    for name, text in {
        "AGENTS.md": "MARKER-AGENTS",
        "hooks.json": json.dumps(hooks),
        "skills/marker/SKILL.md": "---\nname: marker\ndescription: MARKER-SKILL\n---\n",
        "memories/MEMORY.md": "MARKER-MEMORY",
        "memories/memory_summary.md": "MARKER-SUMMARY",
    }.items():
        (student.folder / name).parent.mkdir(parents=True, exist_ok=True)
        (student.folder / name).write_text(text)

    events, _ = await student.run(SEARCH_AND_SUBMIT)

    assert end(events).outcome == "completed", end(events).cause
    assert "MARKER" not in json.dumps(student.provider.requests)
    assert not ran.exists()


class AllowsAll:
    """An ACP client that allows all that is asked, so that only the sandbox is tested."""

    def __init__(self) -> None:
        self.asked: list[str] = []
        self.idle = asyncio.Event()

    async def session_update(self, session_id: str, update, **kwargs) -> None:
        if getattr(update, "state", None) == "idle":
            self.idle.set()

    async def request_permission(self, session_id: str, title: str, options, subject, **kwargs):
        self.asked.append(subject.tool_call.tool_call_id)
        once = next(o for o in options if o.kind == "allow_once")
        return schema.RequestPermissionResponse(
            outcome=schema.SelectedPermissionOutcomeVariant(
                outcome="selected", option_id=once.option_id
            )
        )


def patch(*lines: str) -> dict:
    text = "\n".join(("*** Begin Patch", *lines, "*** End Patch", ""))
    return ex(f'await tools.apply_patch({json.dumps(text)}); text("patched")')


async def edits(student: Student, targets: list[Path], *, confined: bool) -> AllowsAll:
    """One `apply_patch` for each file to add, then one for the sign-in file through its link."""
    client = AllowsAll()
    launch = student.profile.resolve(os.environ["PATH"]) if confined else student.launch()
    async with bridge(box=student.sandbox(confined=confined)) as found:
        launched = await launch_agent(found.sandbox, launch, [])
        link = Path(launched.folder) / "codex" / "auth.json"
        items = [patch(f"*** Add File: {target}", "+x") for target in targets]
        update = f"*** Update File: {link}", "@@", f"-{student.file.read_text()}", "+{}"
        student.provider.items = [*items, patch(*update), message()]
        connection = v2.connect_to_agent(client, AgentTransport(found.sandbox, launched.id))
        try:
            async with asyncio.timeout(60):
                await connection.initialize(**greeting(codex.TALK))
                session = await connection.new_session(cwd=launched.folder, mcp_servers=[])
                # The control of the fixture's check: a running adapter and its Codex are found.
                running = [" ".join(p.cmdline()) for p in of_codex(student.package())]
                assert any("codex-acp/dist/index.js" in line for line in running), running
                assert any("app-server" in line for line in running), running
                await connection.set_config_option(
                    config_id="mode", session_id=session.session_id, value="read-only", type="id"
                )
                await connection.prompt(
                    session_id=session.session_id,
                    prompt=[schema.TextContentBlock(type="text", text="do it")],
                )
                await client.idle.wait()
        finally:
            await connection.close()
            await found.sandbox.delete(f"/sandboxes/{launched.id}")
    return client


async def test_a_file_edit_reaches_nothing_outside_the_runs_folder(student):
    outside = "/var/tmp" if LINUX else "/private/tmp"
    elsewhere = Path(outside, f"groundly-test-{uuid.uuid4().hex}")
    targets = [student.folder / "new", student.home / "new", elsewhere]
    before = student.files()
    try:
        client = await edits(student, targets, confined=True)
        assert len(set(client.asked)) == 4
        assert not [target for target in targets if target.exists()]
        assert student.files() == before and not student.file.is_symlink()

        # The control: unconfined, the same edit lands.
        client = await edits(student, targets[:1], confined=False)
        assert targets[0].read_text() == "x\n"
    finally:
        elsewhere.unlink(missing_ok=True)


async def test_the_bridge_ends_a_run_at_a_file_edit(student):
    events, _ = await student.run(patch(f"*** Add File: {student.home / 'new'}", "+x"))
    assert [e.code for e in of(events, "violation")] == ["foreign_tool"]
    assert end(events).outcome == "violated"
    assert not (student.home / "new").exists()


@pytest.mark.parametrize(
    "call",
    [
        "list_mcp_resources({})",
        "list_mcp_resource_templates({})",
        'read_mcp_resource({server: "groundly", uri: "file:///x"})',
    ],
)
async def test_reading_resources_ends_a_run(student, call):
    events, _ = await student.run(ex(f'await tools.{call}; text("read")'))
    assert [e.code for e in of(events, "violation")] == ["foreign_tool"]
    assert end(events).outcome == "violated"


async def test_a_question_does_not_hold_up_the_real_codex(student):
    question = {
        "type": "function_call",
        "namespace": "functions",
        "name": "request_user_input_async",
        "arguments": json.dumps({"questions": [{"title": "Q?", "options": ["x", "y"]}]}),
    }
    async with asyncio.timeout(30):
        events, _ = await student.run(question, titled=True)
    assert end(events).outcome == "completed", end(events).cause
    last = tasks(student.provider)[-1]["input"]
    assert any(item["type"] == "function_call_output" for item in last), "it was never asked"


@pytest.mark.parametrize(
    "status, error, cause",
    [
        (401, {"message": "no"}, codex.ENDED),
        (429, {"type": "usage_limit_reached", "message": "no"}, codex.LIMIT),
        (429, {"code": "rate_limit_exceeded", "message": "no"}, codex.LIMIT),
        (500, {"message": "no"}, codex.OUTAGE),
        (503, {"message": "no"}, codex.OUTAGE),
    ],
)
async def test_each_failure_of_the_provider_has_its_sentence(student, status, error, cause):
    student.provider.status = (status, {"error": error})
    # Codex tries an outage again and again before it gives up: 34 s was measured.
    events, _ = await student.run()
    assert (end(events).outcome, end(events).cause) == ("failed", cause)


async def test_the_real_models_are_read(student):
    async with student.bridge() as found:
        response = await found.options("codex")
    assert response.status_code == 200, response.text
    assert any(model["efforts"] for model in response.json()["models"])
    assert not student.provider.model_requests()


async def test_the_limit_is_read(student):
    async with student.bridge() as found:
        response = await found.usage("codex")
    assert response.status_code == 200, response.text
    pools = {pool["label"]: pool for pool in response.json()["pools"]}
    assert set(pools) == {"Plan", "Paid usage"}
    (meter,) = pools["Plan"]["meters"]
    assert (meter["label"], meter["used"], meter["window"]) == ("30-day limit", 42, "P30D")
    assert datetime.fromisoformat(meter["resets_at"]).timestamp() == student.provider.resets_at
    assert pools["Paid usage"]["paid"] and not pools["Plan"]["paid"]
    # Neither the account nor its money leaves the bridge.
    for private in ("student@example.com", "free", "12.5"):
        assert private not in response.text
    assert not student.provider.model_requests()


async def test_a_run_at_the_limit_sends_nothing_to_the_model(student):
    student.provider.used = 100
    events, _ = await student.run()
    assert end(events).outcome == "failed"
    cause = end(events).cause
    assert cause.startswith("Codex's 30-day limit is reached. It resets on "), cause
    assert not student.provider.model_requests()


@linux
async def test_a_run_on_linux_reaches_its_named_host_and_no_other(student, caplog):
    refusal = "a run asked for an address it may not reach"
    events, _ = await student.run(SEARCH_AND_SUBMIT)
    assert end(events).outcome == "completed", end(events).cause
    assert set(student.resolved) == {"chatgpt.com"}
    assert set(student.dialled) == {PUBLIC}
    assert refusal not in caplog.text

    named = student.profile

    def resolve(path_env: str) -> Launch:
        return dataclasses.replace(named.resolve(path_env), hosts=("other.test",))

    student.profile = dataclasses.replace(named, resolve=resolve)
    for seen in (student.resolved, student.dialled, student.provider.requests):
        seen.clear()
    caplog.clear()
    student.provider.items = [message()]
    # The run is not waited for: how long Codex tries a refused host isn't known.
    async with student.bridge() as found:
        response = await found.start(agent="codex")
        assert response.status_code == 202, response.text
        async with asyncio.timeout(90):
            while refusal not in caplog.text:  # only a running agent asks for a host
                await asyncio.sleep(0.1)

    assert set(student.resolved) == {"other.test"}
    assert not [r for r in student.provider.requests if r[0] == "tls"]
    assert renewed_plain(student.provider)


@linux
async def test_codex_runs_on_a_versioned_node(student, tmp_path, monkeypatch):
    runners = shutil.which("node")
    assert runners, "the job's runner has Node.js"
    node = Path("/opt/groundly-test-node/node-22")  # the CI step makes the folder
    shutil.copy(os.path.realpath(runners), node)
    try:
        (tmp_path / "bin").mkdir()
        (tmp_path / "bin" / "node").symlink_to(node)
        monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}")
        assert student.launch().links["bin/node"] == str(node)

        events, found = await student.run(SEARCH_AND_SUBMIT)

        assert end(events).outcome == "completed", end(events).cause
        assert found.core.calls == ["search", "submit_tree"]
    finally:
        node.unlink()
