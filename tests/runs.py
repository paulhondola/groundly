"""A Core that can run agents: served on a real loopback port, with RAG, the bridge and the
sandbox in its process and the fake agent as `claude`, and as `codex` when asked.

Unconfined unless asked: the sandbox then starts the agent as it is. The sandbox double and the
fake profile are handed over here; nothing else can select either.

The Linux sandbox gives a run no path to write, so there the agent leaves nothing behind and is
given its script alone; what it found is in the run's summary (the script's "report")."""

import asyncio
import json
import socket
import sys
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from pathlib import Path

import httpx
from fastapi import FastAPI
from groundly_bridge.app import create_app as create_bridge
from groundly_bridge.codex import TALK as CODEX_TALK
from groundly_bridge.profiles import Launch, Profile, Unavailable, _relay_reads
from groundly_contracts.sandbox import LaunchRequest, SandboxSupport
from groundly_rag.app import create_app as create_rag
from groundly_rag.embedder import HashEmbedder
from groundly_rag.models.store import ModelStore
from groundly_rag.reranker import OverlapReranker
from groundly_sandbox.app import create_app as create_sandbox
from groundly_server.app import build_app
from groundly_server.infra.workers import BridgeUnavailable, SandboxUnavailable
from groundly_server.settings import Settings
from uvicorn import Config, Server

from tests.conftest import indexed, wait_job
from tests.ids import number
from tests.worker import FixedService, FixedWorker

__all__ = ["RunCore", "run_core", "wait_job"]

TESTS = Path(__file__).parent
_SCRIPTS = {"claude": "script.json", "codex": "codex.json"}
NOTES = """# Deadlock

A circular wait is the last of the four conditions for deadlock: each process in the chain holds
a resource that the next process wants, so none of them can continue.
"""


@dataclass
class RunCore:
    app: FastAPI
    client: httpx.AsyncClient
    url: str
    home: Path
    courses: Path
    agent: Path  # the script, and what the agent leaves
    bridge: FixedService
    sandbox: FixedService
    launches: list[LaunchRequest]  # what the unconfined sandbox was asked to start

    def script(self, *steps: dict, agent: str = "claude", **change: object) -> None:
        """What the next agent of this name to start does."""
        script = {"protocol_version": 2, "summary": "Done.", "steps": list(steps), **change}
        if agent == "codex":
            script["form"] = "codex"
        (self.agent / _SCRIPTS[agent]).write_text(json.dumps(script))

    @property
    def results(self) -> list:
        """What each of the agent's tool calls returned."""
        found = self.agent / "results.jsonl"
        lines = found.read_text().splitlines() if found.exists() else []
        return [json.loads(line) for line in lines]

    @property
    def seen(self) -> dict:
        found = self.agent / "seen.json"
        return json.loads(found.read_text()) if found.exists() else {}

    async def course(self, subject: str = "demo") -> Path:
        folder = self.courses / subject
        folder.mkdir(parents=True)
        (folder / "deadlock.md").write_text(NOTES)
        await indexed(self.client, subject, path=str(folder))
        return folder

    async def request(
        self, flow: str = "map", subject: str = "demo", **body: object
    ) -> httpx.Response:
        """`topic_id` may be the text a tool gave: the page sends the number."""
        if isinstance(topic := body.get("topic_id"), str):
            body = body | {"topic_id": number(topic)}
        return await self.client.post(
            f"/api/subjects/{subject}/runs",
            json={"flow": flow, **body},
            headers={"Origin": self.url},
        )

    async def start(self, flow: str = "map", subject: str = "demo", **body: object) -> int:
        r = await self.request(flow, subject, **body)
        assert r.status_code == 202, r.text
        return r.json()["id"]

    async def finished(self, job_id: int) -> dict:
        return await wait_job(self.client, job_id, timeout=120)


def _client(app: FastAPI, url: str, token: str) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app),
        base_url=url,
        headers={"Authorization": f"Bearer {token}"},
        timeout=60,
    )


@asynccontextmanager
async def run_core(
    tmp_path: Path,
    cached_models: ModelStore,
    *,
    script: dict | None = None,
    confined: bool = False,
    read: Sequence[str] = (),
    no_sandbox: SandboxSupport | None = None,
    missing: Unavailable | None = None,
    codex: dict | None = None,
) -> AsyncIterator[RunCore]:
    home, courses, agent = tmp_path / "home", tmp_path / "courses", tmp_path / "agent"
    agent.mkdir(exist_ok=True)
    env = {"FAKE_AGENT_SCRIPT": str(agent / _SCRIPTS["claude"])}
    reads, writes = [*_relay_reads(), str(TESTS), *read], []
    if confined and sys.platform == "linux":
        reads.append(str(agent))
    else:
        env["FAKE_AGENT_RESULTS"] = str(agent / "results.jsonl")
        env["FAKE_AGENT_SEEN"] = str(agent / "seen.json")
        writes.append(str(agent))
    launch = Launch(
        (sys.executable, str(TESTS / "fake_agent.py")), env, tuple(reads), tuple(writes)
    )

    def resolve(_path: str) -> Launch:
        if missing is not None:
            raise missing
        return launch

    update = "npm install -g the-adapter"
    profiles = [Profile("claude", "Fake Claude", True, {}, resolve, update_command=update)]
    if codex is not None:
        script_file = str(agent / _SCRIPTS["codex"])
        second = replace(launch, env=env | {"FAKE_AGENT_SCRIPT": script_file})
        profiles.append(
            Profile("codex", "Fake Codex", True, {}, lambda _path: second, talk=CODEX_TALK)
        )
    launches: list[LaunchRequest] = []

    def confine(request: LaunchRequest, _folder: object) -> list[str]:
        launches.append(request)
        return request.argv

    if confined:
        box = create_sandbox(token="s", closed=[home])
    else:
        support = no_sandbox or SandboxSupport(supported=True, cause=None)
        box = create_sandbox(token="s", confine=confine, supported=support)
    bridge_app = create_bridge(
        token="b",
        profiles=profiles,
        sandbox=lambda address: _client(box, address.url, address.token),
    )
    rag_app = create_rag(
        models=cached_models,
        token="t",
        home=home,
        embedder=HashEmbedder(),
        reranker=OverlapReranker(),
    )
    rag = FixedWorker(_client(rag_app, "http://rag", "t"))
    bridge = FixedService(_client(bridge_app, "http://bridge", "b"), BridgeUnavailable)
    sandbox = FixedService(_client(box, "http://sandbox", "s"), SandboxUnavailable)

    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    app = build_app(Settings(home=home, port=port), rag, bridge, sandbox)
    url = f"http://127.0.0.1:{port}"
    # ASGITransport runs no lifespan. Core stops first, then the bridge, then the sandbox.
    async with box.router.lifespan_context(box), bridge_app.router.lifespan_context(bridge_app):
        # The client drops an idle connection after 5 s. A server that gives up at the same moment
        # can close it under a request.
        config = Config(
            app, log_level="warning", timeout_graceful_shutdown=1, timeout_keep_alive=60
        )
        server = Server(config)
        task = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            while not server.started:
                assert not task.done(), "Core did not start"
                await asyncio.sleep(0.01)
            async with httpx.AsyncClient(base_url=url, timeout=60) as client:
                found = RunCore(app, client, url, home, courses, agent, bridge, sandbox, launches)
                found.script(**(script or {}))
                if codex is not None:
                    found.script(agent="codex", **codex)
                yield found
        finally:
            server.should_exit = True
            await task
            sock.close()
