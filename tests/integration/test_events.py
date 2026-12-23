"""/api/events over real HTTP: what it says, who may read it, and what a client that leaves,
stalls or never reads does to everyone else."""

import asyncio
import json
import socket
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

import httpx
import pytest
from groundly_contracts.api import RunEvent
from groundly_server.hosts import api
from groundly_server.infra.events import EventHub
from groundly_server.modules.runs.application import RunTokens

from tests.runs import RunCore, run_core

FINISHED = ("succeeded", "failed", "interrupted", "cancelled")
SEARCH = {"call": "search", "arguments": {"subject": "demo", "query": "circular wait"}}


@pytest.fixture
async def served(tmp_path, cached_models):
    async with run_core(tmp_path, cached_models) as core:
        yield core


class Stream:
    """An open /api/events response: its events, then everything it was told so far."""

    def __init__(self, response: httpx.Response) -> None:
        self.response = response
        self.lines = response.aiter_lines()
        self.events: list[tuple[str, dict]] = []

    async def event(self) -> tuple[str, dict]:
        name = ""
        async with asyncio.timeout(60):
            async for line in self.lines:
                if line.startswith("event: "):
                    name = line.removeprefix("event: ")
                elif line.startswith("data: "):
                    self.events.append((name, json.loads(line.removeprefix("data: "))))
                    return self.events[-1]
        raise AssertionError(f"the stream ended after {self.events}")

    async def until(self, done) -> list[tuple[str, dict]]:
        while not done(*await self.event()):
            pass
        return self.events


@asynccontextmanager
async def follow(rc: RunCore) -> AsyncIterator[Stream]:
    async with (
        httpx.AsyncClient(base_url=rc.url, timeout=60) as client,
        client.stream("GET", "/api/events") as response,
    ):
        assert response.status_code == 200, await response.aread()
        yield Stream(response)


def _ends(job_id: int):
    return lambda name, data: name == "job" and data["id"] == job_id and data["state"] in FINISHED


def _states(events: list[tuple[str, dict]], job_id: int) -> list[str]:
    return [d["state"] for name, d in events if name == "job" and d["id"] == job_id]


async def _hub(rc: RunCore) -> EventHub:
    return await rc.app.state.dishka_container.get(EventHub)


async def _until(ready) -> None:
    async with asyncio.timeout(30):
        while not ready():
            await asyncio.sleep(0.02)


async def test_an_index_job_is_followed_from_queued_to_succeeded(served):
    rc = served
    folder = rc.courses / "demo"
    folder.mkdir(parents=True)
    (folder / "one.md").write_text("# One\n\nA circular wait.\n")
    async with follow(rc) as stream:
        assert stream.response.headers["content-type"].startswith("text/event-stream")
        r = await rc.client.post("/api/subjects/demo/index", json={"path": str(folder)})
        job_id = r.json()["id"]
        events = await stream.until(_ends(job_id))
    # One event per change of state, and one for the file it recorded.
    assert _states(events, job_id) == ["queued", "running", "running", "succeeded"]
    assert events[0] == (
        "job",
        {"id": job_id, "kind": "index", "subject": "demo", "state": "queued"},
    )


async def test_a_run_reports_its_steps_and_its_summary(served):
    rc = served
    await rc.course()
    rc.script(SEARCH, summary="Looked it up.")
    async with follow(rc) as stream:
        job_id = await rc.start("map")
        events = await stream.until(_ends(job_id))
    runs = [data for name, data in events if name == "run"]
    nothing = {"tool": None, "state": None, "summary": None}
    assert runs == [
        nothing | {"id": job_id, "tool": "search", "state": "started"},
        nothing | {"id": job_id, "tool": "search", "state": "finished"},
        nothing | {"id": job_id, "summary": "Looked it up."},
    ]
    assert _states(events, job_id) == ["queued", "running", "succeeded"]
    assert events[-1][0] == "job", "the summary comes before the run's end"


async def test_a_client_that_reconnects_reads_the_state_and_misses_nothing(served):
    rc = served
    await rc.course()
    rc.script(SEARCH, {"sleep": 1}, SEARCH, summary="Twice.")
    async with follow(rc) as stream:
        job_id = await rc.start("map")
        await stream.until(lambda name, data: name == "run" and data["state"] == "finished")
    async with follow(rc) as stream:
        read = (await rc.client.get(f"/api/jobs/{job_id}")).json()
        later = await stream.until(_ends(job_id))
    assert read["state"] == "running" and len(read["run"]["steps"]) == 2, read
    steps = [(d["tool"], d["state"]) for n, d in later if n == "run" and d["tool"]]
    ended = (await rc.client.get(f"/api/jobs/{job_id}")).json()
    assert [(s["tool"], s["state"]) for s in read["run"]["steps"]] + steps == [
        (s["tool"], s["state"]) for s in ended["run"]["steps"]
    ]
    assert later[-1][1]["state"] == "succeeded"


async def test_what_is_published_once_the_headers_arrive_is_not_missed(served):
    hub = await _hub(served)
    for number in range(20):
        async with follow(served) as stream:
            hub.publish("run", RunEvent(id=number, summary="now"))
            assert (await stream.event())[1]["id"] == number


async def test_the_stream_carries_no_token_prompt_or_path(served, monkeypatch):
    rc = served
    tokens: list[str] = []
    issue = RunTokens.issue

    def keep(self, scope):
        tokens.append(issue(self, scope))
        return tokens[-1]

    monkeypatch.setattr(RunTokens, "issue", keep)
    folder = await rc.course()
    rc.script(SEARCH)
    async with follow(rc) as stream:
        job_id = await rc.start("map")
        said = json.dumps(await stream.until(_ends(job_id)))
    prompt = rc.seen["prompts"][0]
    assert tokens and prompt
    for secret in (tokens[0], json.dumps(prompt)[1:-1][:40], str(folder), str(rc.home)):
        assert secret not in said


@pytest.mark.parametrize(
    ("headers", "status"),
    [
        ({"Origin": "http://evil.example"}, 403),
        ({"Sec-Fetch-Site": "cross-site"}, 403),
        ({"Sec-Fetch-Site": "same-site"}, 403),
        ({"Host": "evil.example"}, 400),
        ({"Host": "mac.tailnet.ts.net"}, 400),
    ],
)
async def test_a_foreign_origin_is_refused(served, headers, status):
    r = await served.client.get("/api/events", headers=headers)
    assert r.status_code == status, r.text
    assert (await _hub(served)).listeners == 0


async def test_the_pages_own_request_is_accepted(served):
    """An EventSource on the page sends no Origin."""
    headers = {"Sec-Fetch-Site": "same-origin"}
    async with served.client.stream("GET", "/api/events", headers=headers) as r:
        assert r.status_code == 200
        assert r.headers["cache-control"] == "no-store"


async def test_a_disconnect_frees_the_subscription(served):
    hub = await _hub(served)
    async with follow(served), follow(served):
        assert hub.listeners == 2
    await _until(lambda: hub.listeners == 0)


async def test_a_quiet_stream_gets_keep_alive_comments(served, monkeypatch):
    assert api.PING_SECONDS == 15
    monkeypatch.setattr(api, "PING_SECONDS", 0.05)
    async with follow(served) as stream, asyncio.timeout(10):
        async for line in stream.lines:
            if line.startswith(":"):
                return


def _never_reads(url: str) -> socket.socket:
    """A client that asks for the stream and reads none of it."""
    address = urlsplit(url)
    client = socket.socket()
    client.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
    client.connect((address.hostname, address.port))
    request = f"GET /api/events HTTP/1.1\r\nHost: {address.netloc}\r\n\r\n"
    client.sendall(request.encode())
    client.setblocking(False)
    return client


async def _closed_by_core(client: socket.socket) -> bytes:
    """What was left, read until Core closes the connection."""
    loop, left = asyncio.get_running_loop(), bytearray()
    async with asyncio.timeout(10):
        while chunk := await loop.sock_recv(client, 65536):
            left += chunk
    return bytes(left)


async def _flood(hub: EventHub, stuck: int) -> int:
    """Publish large events until only `stuck` fewer listen; how many were published."""
    listening = hub.listeners
    for number in range(3000):
        hub.publish("run", RunEvent(id=number, summary="x" * 2000))
        await asyncio.sleep(0.001)
        if hub.listeners == listening - stuck:
            return number + 1
    raise AssertionError("the client that never reads is still subscribed")


async def test_a_client_that_never_reads_is_let_go_and_delays_nothing(served, monkeypatch):
    monkeypatch.setattr(api, "SEND_SECONDS", 0.5)
    rc = served
    hub = await _hub(rc)
    with _never_reads(rc.url) as stuck:
        await _until(lambda: hub.listeners == 1)
        async with follow(rc) as healthy:
            read = asyncio.create_task(healthy.until(lambda name, data: name == "job"))
            published = await _flood(hub, stuck=1)
            await rc.course()  # a job runs to its end while the stuck client is still there
            await read
            assert [d["id"] for n, d in healthy.events if n == "run"] == list(range(published))
        await asyncio.sleep(1)  # past the send timeout
        # The send gave up and the response was cut: a stream that ran out ends with a last chunk.
        assert not (await _closed_by_core(stuck)).endswith(b"0\r\n\r\n")


async def test_stopping_with_a_client_that_never_reads_is_bounded(tmp_path, cached_models):
    clients: list[socket.socket] = []
    async with run_core(tmp_path, cached_models) as rc:
        hub = await _hub(rc)
        clients.append(_never_reads(rc.url))
        await _until(lambda: hub.listeners == 1)
        for number in range(200):  # fills the connection, not yet the queue
            hub.publish("run", RunEvent(id=number, summary="x" * 2000))
            await asyncio.sleep(0.001)
        assert hub.listeners == 1
        started = asyncio.get_running_loop().time()
    assert asyncio.get_running_loop().time() - started < 5
    for client in clients:
        client.close()


async def test_stopping_ends_an_open_stream_cleanly(tmp_path, cached_models):
    started = 0.0
    async with httpx.AsyncClient(timeout=30) as client:
        async with run_core(tmp_path, cached_models) as rc:
            stream = client.build_request("GET", f"{rc.url}/api/events")
            response = await client.send(stream, stream=True)
            reading = asyncio.create_task(response.aread())
            started = asyncio.get_running_loop().time()
        await reading  # raises if the body is cut short
        await response.aclose()
    assert asyncio.get_running_loop().time() - started < 3
