"""The bridge as Core drives it: a real Sandbox app that starts commands unconfined, the fake
agent, the real relay and a stand-in Core that records what each request carried."""

import asyncio
import dataclasses
import json
import sqlite3
import sys
from collections.abc import Callable
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import uvicorn
from fastmcp import FastMCP
from groundly_bridge import codex
from groundly_bridge.app import create_app
from groundly_bridge.profiles import CLAUDE_TALK, Launch, Profile, Talk
from groundly_bridge.signin import Checks
from groundly_contracts.acp import (
    Address,
    BridgeEvent,
    BridgeEvents,
    BridgeRunRequest,
    OptionsRequest,
)
from groundly_contracts.sandbox import LaunchRequest, SandboxSupport
from groundly_sandbox.app import create_app as create_sandbox

FAKE_AGENT = Path(__file__).parents[1] / "fake_agent.py"
SEARCH = {"call": "search", "arguments": {"subject": "apd", "query": "q"}}
TOKEN = "run-token-SECRET"
UPDATE = "npm install -g fake-adapter"
SANDBOX_TOKEN = "sandbox-token-SECRET"
ADAPTER_UNTESTED = "Groundly was tested with codex-acp 2.18.0, and another version is installed"
CODEX_UNTESTED = (
    "Groundly was tested with Codex 0.180.0 inside codex-acp, and another version is installed"
)


def failed_turn(code: int, data: object = None) -> dict:
    """A step in which the agent's turn ends in an error of this code and data."""
    error = {"code": code, "message": "SECRET-AGENT-TEXT", "data": data}
    update = {
        "sessionUpdate": "state_update",
        "state": "idle",
        "stopReason": "error",
        "error": error,
    }
    params = {"sessionId": "fake-session", "update": update}
    return {"print": json.dumps({"jsonrpc": "2.0", "method": "session/update", "params": params})}


class Core:
    def __init__(self) -> None:
        self.url = ""
        self.headers: list[str] = []
        self.calls: list[str] = []


@asynccontextmanager
async def core(more: Callable[[FastMCP], object] | None = None):
    """`more` registers tools that only one test needs."""
    found = Core()
    mcp = FastMCP("core")
    if more:
        more(mcp)

    @mcp.tool(annotations={"readOnlyHint": True})
    async def search(subject: str, query: str) -> list[dict]:
        found.calls.append("search")
        return [{"subject": subject, "text": query}]

    @mcp.tool
    async def submit_tree(subject: str) -> dict:
        found.calls.append("submit_tree")
        return {}

    app = mcp.http_app(path="/mcp")

    async def recording(scope, receive, send):
        if scope["type"] == "http":
            found.headers.append(dict(scope["headers"]).get(b"authorization", b"").decode())
        await app(scope, receive, send)

    server = uvicorn.Server(uvicorn.Config(recording, port=0, log_level="warning"))
    task = asyncio.create_task(server.serve())
    while not server.started:
        assert not task.done(), "the server did not start"
        await asyncio.sleep(0.01)
    port = server.servers[0].sockets[0].getsockname()[1]
    found.url = f"http://127.0.0.1:{port}/mcp"
    try:
        yield found
    finally:
        server.should_exit = True
        server.force_exit = True
        await task


class Fake:
    """A profile that runs the fake agent with `script`, and the files the agent leaves."""

    def __init__(
        self,
        folder: Path,
        id: str = "fake",
        argv: tuple[str, ...] | None = None,
        enforces: bool = True,
        talk: Talk = CLAUDE_TALK,
        **script,
    ) -> None:
        if talk is codex.TALK:
            script = {"form": "codex", **script}
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "script.json").write_text(
            json.dumps({"protocol_version": 2, "summary": "Stored 2 questions.", **script})
        )
        self.seen_file = folder / "seen.json"
        self.results_file = folder / "results.jsonl"
        launch = Launch(
            argv or (sys.executable, str(FAKE_AGENT)),
            {
                "FAKE_AGENT_SCRIPT": str(folder / "script.json"),
                "FAKE_AGENT_RESULTS": str(self.results_file),
                "FAKE_AGENT_SEEN": str(self.seen_file),
            },
            (),
            (),
        )
        self.profile = Profile(
            id, "Fake", enforces, {}, lambda path: launch, talk, update_command=UPDATE
        )

    def seen(self) -> dict:
        return json.loads(self.seen_file.read_text())


def launching(found: Fake, **change) -> Fake:
    """The same agent, with these fields of its launch replaced."""
    launch = dataclasses.replace(found.profile.resolve(""), **change)
    found.profile = dataclasses.replace(found.profile, resolve=lambda path: launch)
    return found


class Passes(Checks):
    """A check that lets every sign-in through."""

    async def check(self, sign_in, *, reading: bool = False) -> None:
        pass


class Recorded:
    """The record a stand-in program appends to, one JSON object a line."""

    record: Path

    def entries(self, at: str = "start") -> list[dict]:
        if not self.record.exists():
            return []
        lines = self.record.read_text().splitlines()
        return [e for line in lines if (e := json.loads(line))["at"] == at]

    async def until(self, at: str = "start", count: int = 1) -> list[dict]:
        async with asyncio.timeout(15):
            while len(found := self.entries(at)) < count:
                await asyncio.sleep(0.02)
        return found


def span_rows(db: Path) -> list[str]:
    """Every row of every table, as text."""
    with sqlite3.connect(db) as conn:
        return [
            str(row)
            for (table,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
            for row in conn.execute(f'SELECT * FROM "{table}"')
        ]


class Gate:
    """In front of the sandbox service: what was asked about a sandbox, and launches that wait
    until `open` is set."""

    def __init__(self) -> None:
        self.open = asyncio.Event()
        self.open.set()
        self.asked: list[str] = []  # "POST" and "DELETE", in the order they arrived

    def before(self, app):
        async def gated(scope, receive, send):
            method, path = scope.get("method"), scope.get("path", "")
            launch = method == "POST" and path == "/sandboxes"
            if launch or (method == "DELETE" and path.startswith("/sandboxes/")):
                self.asked.append(method)
            if launch:
                await self.open.wait()
            await app(scope, receive, send)

        return gated


class Bridge:
    def __init__(
        self, client: httpx.AsyncClient, sandbox: httpx.AsyncClient, core: Core, app
    ) -> None:
        self.client, self.sandbox, self.core, self.app = client, sandbox, core, app
        self.launched: list[LaunchRequest] = []  # as the sandbox service received them
        self.gate = Gate()
        self.patience = 30.0  # how long `until` waits

    def request(self, run_id: int = 1, agent: str = "fake", **change) -> BridgeRunRequest:
        fields = {
            "run_id": run_id,
            "agent": agent,
            "skill": "groundly-questions",
            "prompt": "do it",
            "tools": ["search", "submit_tree"],
            "core": Address(url=self.core.url, token=TOKEN),
            "sandbox": Address(url="http://sandbox", token=SANDBOX_TOKEN),
            "deny": [],
        }
        return BridgeRunRequest(**(fields | change))

    async def start(self, run_id: int = 1, agent: str = "fake", **change) -> httpx.Response:
        request = self.request(run_id, agent, **change)
        return await self.client.post("/runs", json=request.model_dump())

    async def options(self, agent: str = "fake", deny: list[str] | None = None) -> httpx.Response:
        sandbox = Address(url="http://sandbox", token=SANDBOX_TOKEN)
        request = OptionsRequest(sandbox=sandbox, deny=deny or [])
        return await self.client.post(f"/providers/{agent}/options", json=request.model_dump())

    async def usage(self, agent: str = "fake", deny: list[str] | None = None) -> httpx.Response:
        sandbox = Address(url="http://sandbox", token=SANDBOX_TOKEN)
        request = OptionsRequest(sandbox=sandbox, deny=deny or [])
        return await self.client.post(f"/providers/{agent}/usage", json=request.model_dump())

    async def events(self, run_id: int = 1, after: int = 0) -> list[BridgeEvent]:
        r = await self.client.get(f"/runs/{run_id}/events", params={"after": after})
        assert r.status_code == 200, r.text
        return BridgeEvents.model_validate_json(r.content).events

    async def until(self, ready, run_id: int = 1) -> list[BridgeEvent]:
        events: list[BridgeEvent] = []
        async with asyncio.timeout(self.patience):
            while not any(ready(e) for e in events):
                events += await self.events(run_id, len(events))
        return events

    async def ended(self, run_id: int = 1) -> list[BridgeEvent]:
        return await self.until(lambda e: e.type == "ended", run_id)

    async def run(self, run_id: int = 1, agent: str = "fake", **change) -> list[BridgeEvent]:
        r = await self.start(run_id, agent, **change)
        assert r.status_code == 202, r.text
        return await self.ended(run_id)

    async def sandboxes(self) -> list[str]:
        return (await self.sandbox.get("/health")).json()["working"]


@asynccontextmanager
async def bridge(*fakes: Fake, box=None, more_tools=None, **kwargs):
    """`box` is a sandbox app to use in place of the unconfined one, which records nothing in
    `launched`."""
    launched: list[LaunchRequest] = []

    def confine(request: LaunchRequest, folder: Path) -> list[str]:
        launched.append(request)
        return request.argv

    box = box or create_sandbox(
        token=SANDBOX_TOKEN,
        confine=confine,
        supported=SandboxSupport(supported=True, cause=None),
    )

    def client(app, url: str, token: str) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            transport=httpx.ASGITransport(app),
            base_url=url,
            headers={"Authorization": f"Bearer {token}"},
        )

    gate = Gate()
    app = create_app(
        token="b",
        profiles=[fake.profile for fake in fakes],
        sandbox=lambda address: client(gate.before(box), address.url, address.token),
        **kwargs,
    )
    async with (
        core(more_tools) as stand_in,
        box.router.lifespan_context(box),
        app.router.lifespan_context(app),
        client(app, "http://bridge", "b") as http,
        client(box, "http://sandbox", SANDBOX_TOKEN) as sandbox_http,
    ):
        found = Bridge(http, sandbox_http, stand_in, app)
        found.launched, found.gate = launched, gate
        yield found


def of(events: list[BridgeEvent], type: str) -> list[BridgeEvent]:
    return [e for e in events if e.type == type]


def end(events: list[BridgeEvent]) -> BridgeEvent:
    (ended,) = of(events, "ended")
    assert events[-1] is ended
    return ended
