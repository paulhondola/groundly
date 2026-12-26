"""The bridge service's HTTP app: list the agents, start a run, follow and stop it. Reached only
over loopback, with the bearer token Core generated at spawn."""

import asyncio
import contextlib
import os
import sys
import time
from collections.abc import Callable, Sequence

import httpx
from fastapi import FastAPI, HTTPException, Query
from groundly_contracts.acp import (
    Address,
    BridgeEvents,
    BridgeHealth,
    BridgeRunRequest,
    Provider,
    Providers,
)
from groundly_telemetry import FASTAPI_TELEMETRY_OFF, TracingMiddleware
from groundly_telemetry.service import BearerToken

from groundly_bridge.profiles import Profile, claude_profile, installed, provider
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
) -> FastAPI:
    known = {p.id: p for p in (profiles if profiles is not None else (claude_profile(),))}
    connect = sandbox or _sandbox_client
    relay = relay_argv or (sys.executable, "-m", "groundly_mcp")
    sign_ins = checks or Checks()
    runs: dict[int, Run] = {}
    starting: dict[int, bool] = {}  # ids whose agent is being looked for: was one stopped?
    tasks: set[asyncio.Task[None]] = set()
    refused: dict[tuple[str, str], str] = {}  # an installed adapter to why it is not offered

    def path_env() -> str:
        return os.environ.get("PATH", os.defpath)

    def offered(profile: Profile) -> Provider:
        listed = provider(profile, path_env())
        if listed.available and (cause := refused.get(installed(profile.resolve(path_env())))):
            listed = listed.model_copy(update={"available": False, "cause": cause})
        return listed

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):
        try:
            yield
        finally:
            stopped = app.state.stopped_at
            until = (time.monotonic() if stopped is None else stopped) + _STOP_SECONDS
            for run in runs.values():
                run.kill()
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
        if (profile := known.get(request.agent)) is None:
            raise HTTPException(503, f"there is no agent named {request.agent}")
        # Held from before the first wait: a second request is refused, and a stop is kept.
        starting[request.run_id] = False
        try:
            # Finding an agent can start a program, so the loop is left to the other runs.
            listed = await asyncio.to_thread(offered, profile)
            if not listed.available:
                raise HTTPException(503, listed.cause)
            launch = await asyncio.to_thread(profile.resolve, path_env())
        finally:
            stopped = starting.pop(request.run_id)
        # Core has given up on a stopped run and revoked its token: nothing is launched.
        if stopped:
            raise HTTPException(409, f"run {request.run_id} was stopped")
        started = installed(launch)  # an update during the run is not what answered

        def refuse(cause: str) -> None:
            refused[started] = cause

        sandbox_client = connect(request.sandbox)
        run = Run(request, profile, launch, sandbox_client, relay, stop_grace, refuse, sign_ins)
        runs[request.run_id] = run
        task = asyncio.create_task(run.drive())
        tasks.add(task)
        task.add_done_callback(lambda done: finished(request.run_id, done))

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
# trial
