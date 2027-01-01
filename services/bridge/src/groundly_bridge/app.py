"""The bridge service's HTTP app: list the agents, read what one offers, start a run, follow and
stop it. Reached only over loopback, with the bearer token Core generated at spawn."""

import asyncio
import contextlib
import os
import sys
import time
from collections.abc import Callable, Sequence
from typing import Any

import httpx
from fastapi import FastAPI, HTTPException, Query, Request
from groundly_contracts.acp import (
    Address,
    AgentOptions,
    AgentUsage,
    BridgeEvents,
    BridgeHealth,
    BridgeRunRequest,
    OptionsRequest,
    Provider,
    Providers,
)
from groundly_telemetry import FASTAPI_TELEMETRY_OFF, TracingMiddleware
from groundly_telemetry.service import BearerToken

from groundly_bridge.codex import codex_profile
from groundly_bridge.options import Reading, Unread, UsageReading
from groundly_bridge.profiles import Launch, Profile, claude_profile, installed, provider
from groundly_bridge.session import Run
from groundly_bridge.signin import Checks

_WAIT = 25.0  # how long one events request waits for something new
_KEEP = 60.0  # how long an ended run's events stay readable
_STOP_SECONDS = 4.0  # from the stop's beginning; Core kills the service after 5


def _sandbox_client(address: Address) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        base_url=address.url,
        headers={"Authorization": f"Bearer {address.token}"},
        trust_env=False,
        timeout=httpx.Timeout(5, read=40),
    )


def create_app(
    *,
    token: str,
    profiles: Sequence[Profile] | None = None,
    sandbox: Callable[[Address], httpx.AsyncClient] | None = None,
    relay_argv: Sequence[str] | None = None,
    stop_grace: float = 5.0,
    checks: Checks | None = None,
    options_limit: float = 30.0,
    usage_limit: float = 10.0,
) -> FastAPI:
    if profiles is None:
        # With no agent chosen, the page takes the first one that can run.
        profiles = (claude_profile(), codex_profile())
    known = {p.id: p for p in profiles}
    connect = sandbox or _sandbox_client
    relay = relay_argv or (sys.executable, "-P", "-m", "groundly_mcp")
    sign_ins = checks or Checks()
    runs: dict[int, Run] = {}
    starting: dict[int, bool] = {}  # ids whose agent is being looked for: was one stopped?
    tasks: set[asyncio.Task] = set()
    readings: set[Reading] = set()
    turns = {agent: asyncio.Lock() for agent in known}  # one reading of an agent at a time
    refused: dict[tuple[str, str], str] = {}  # an installed adapter to why it is not offered

    def path_env() -> str:
        return os.environ.get("PATH", os.defpath)

    def offered(profile: Profile) -> Provider:
        listed = provider(profile, path_env())
        if listed.available and (cause := refused.get(installed(profile.resolve(path_env())))):
            update = {"available": False, "cause": cause, "install": None}
            listed = listed.model_copy(update=update)
        return listed

    async def found_agent(agent: str) -> tuple[Profile, Launch]:
        if (profile := known.get(agent)) is None:
            raise HTTPException(503, f"there is no agent named {agent}")
        # Finding an agent can start a program, so the loop is left to the other runs.
        listed = await asyncio.to_thread(offered, profile)
        if not listed.available:
            raise HTTPException(503, listed.cause)
        return profile, await asyncio.to_thread(profile.resolve, path_env())

    def refusing(launch: Launch) -> Callable[[str], None]:
        started = installed(launch)  # an update while it runs is not what answered

        def refuse(cause: str) -> None:
            refused[started] = cause

        return refuse

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):
        try:
            yield
        finally:
            stopped = app.state.stopped_at
            until = (time.monotonic() if stopped is None else stopped) + _STOP_SECONDS
            for run in runs.values():
                run.kill()
            for reading in readings:
                reading.give_up()
            # Together: a run still in a slow launch must not use up the check's time.
            await asyncio.gather(end_runs(until), sign_ins.close(until))

    async def end_runs(until: float) -> None:
        if not (ending := list(tasks)):
            return
        _, late = await asyncio.wait(ending, timeout=max(0.0, until - time.monotonic()))
        for task in late:
            task.cancel()
        await asyncio.gather(*ending, return_exceptions=True)

    app = FastAPI(lifespan=lifespan, telemetry=FASTAPI_TELEMETRY_OFF)
    app.state.stopped_at = None  # when a signal began the stop
    app.state.checks = sign_ins

    def found(run_id: int) -> Run:
        if (run := runs.get(run_id)) is None:
            raise HTTPException(404, f"no run {run_id}")
        return run

    def refuse_taken(run_id: int) -> None:
        if run_id in runs or run_id in starting:
            raise HTTPException(409, f"run {run_id} is already here")

    def finished(run_id: int, task: asyncio.Task[None]) -> None:
        tasks.discard(task)
        asyncio.get_running_loop().call_later(_KEEP, runs.pop, run_id, None)

    @app.get("/health")
    async def health() -> BridgeHealth:
        return BridgeHealth(working=[str(key) for key, run in runs.items() if not run.ended])

    @app.get("/providers")
    async def providers() -> Providers:
        listed = [await asyncio.to_thread(offered, profile) for profile in known.values()]
        return Providers(providers=listed)

    @app.post("/runs", status_code=202)
    async def start(request: BridgeRunRequest) -> None:
        refuse_taken(request.run_id)
        # Held from before the first wait: a second request is refused, and a stop is kept.
        starting[request.run_id] = False
        try:
            profile, launch = await found_agent(request.agent)
        finally:
            stopped = starting.pop(request.run_id)
        # Core has given up on a stopped run and revoked its token: nothing is launched.
        if stopped:
            raise HTTPException(409, f"run {request.run_id} was stopped")
        refuse = refusing(launch)
        sandbox_client = connect(request.sandbox)
        run = Run(
            request,
            profile,
            launch,
            sandbox_client,
            relay,
            stop_grace,
            refuse,
            sign_ins,
            usage_limit,
        )
        runs[request.run_id] = run
        task = asyncio.create_task(run.drive())
        tasks.add(task)
        task.add_done_callback(lambda done: finished(request.run_id, done))

    async def gone(client: Request) -> None:
        # A server does not cancel a handler whose client has gone: it says so here.
        while (await client.receive())["type"] != "http.disconnect":
            pass

    async def answered(
        reading: Reading, agent: str, client: Request, limit: float, late: str
    ) -> Any:
        """The reading's answer, within `limit`; a client that leaves gives it up."""
        # A task of its own: it outlives this request, to delete what it launched.
        task = asyncio.create_task(reading.read(turns[agent]))
        readings.add(reading)
        tasks.add(task)
        task.add_done_callback(tasks.discard)
        task.add_done_callback(lambda _: readings.discard(reading))
        left = asyncio.create_task(gone(client))
        try:
            await asyncio.wait([task, left], timeout=limit, return_when=asyncio.FIRST_COMPLETED)
        finally:
            left.cancel()
            if not task.done():
                reading.give_up()
        if not task.done():
            raise HTTPException(504, late)
        if isinstance(read := task.result(), Unread):
            raise HTTPException(read.status, read.cause)
        return read

    async def reading_of(agent: str, request: OptionsRequest):
        """What a reading of that agent is made with."""
        profile, launch = await found_agent(agent)
        sandbox_client = connect(request.sandbox)
        return request, profile, launch, sandbox_client, refusing(launch), sign_ins

    @app.post("/providers/{agent}/options")
    async def options(agent: str, request: OptionsRequest, client: Request) -> AgentOptions:
        reading = Reading(*await reading_of(agent, request))
        late = f"{reading.profile.label} did not list its models in {options_limit:g} seconds"
        return await answered(reading, agent, client, options_limit, late)

    @app.post("/providers/{agent}/usage")
    async def usage(agent: str, request: OptionsRequest, client: Request) -> AgentUsage:
        reading = UsageReading(*await reading_of(agent, request), limit=usage_limit)
        late = f"{reading.profile.label} did not give its limit in time"
        # It may wait for a reading of the models first.
        return await answered(reading, agent, client, options_limit + usage_limit, late)

    @app.get("/runs/{run_id}/events")
    async def events(run_id: int, after: int = Query(0, ge=0)) -> BridgeEvents:
        run = found(run_id)
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(_WAIT):
                while not run.ended and len(run.events) <= after:
                    await run.changed.wait()
        return BridgeEvents(events=run.events[after:])

    @app.post("/runs/{run_id}/stop", status_code=204)
    async def stop(run_id: int) -> None:
        if run_id in starting:
            starting[run_id] = True
        else:
            found(run_id).stop()

    app.add_middleware(BearerToken, token=token, name="Bridge")
    app.add_middleware(TracingMiddleware)
    return app
