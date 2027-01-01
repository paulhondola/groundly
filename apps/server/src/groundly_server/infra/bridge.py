"""The bridge service as Core supervises and drives it. Core validates every reply against the
contract models, and no reply's content enters an error message or a log."""

import contextlib
import sys
from collections.abc import AsyncIterator

import httpx
from groundly_contracts.acp import (
    Address,
    AgentOptions,
    AgentUsage,
    BridgeEvent,
    BridgeEvents,
    BridgeHealth,
    BridgeRunRequest,
    OptionsRequest,
    Provider,
    Providers,
)
from groundly_telemetry import inject_headers

from groundly_server.infra.supervisor import ManagedService, Supervisor, WorkerProtocol
from groundly_server.infra.workers import BridgeUnavailable, SandboxUnavailable
from groundly_server.modules.runs import OptionsUnread
from groundly_server.modules.runs.ports import AgentRun, RunSpec
from groundly_server.settings import Settings

_IDLE_SECONDS = 300
_REQUEST_DEADLINE = 30.0
# Longer than the bridge gives a reading, so that its cause arrives.
_OPTIONS_DEADLINE = 40.0
# Longer too: a reading of the limit may wait behind one of the models.
_USAGE_DEADLINE = 45.0
# For telling a bridge that is already failing to stop, before the failure is recorded.
_GIVE_UP_DEADLINE = 5.0
# Longer than the bridge holds a request for something new.
_EVENTS_TIMEOUT = httpx.Timeout(5, read=40)
_MAX_CAUSE = 200
_UNREADABLE = "the agent bridge sent a reply Core can't read"

BRIDGE_PROTOCOL = WorkerProtocol[BridgeHealth](
    name="bridge",
    token_env="GROUNDLY_BRIDGE_TOKEN",
    parse_health=BridgeHealth.model_validate_json,
    unavailable=BridgeUnavailable,
    crashed=lambda cause: BridgeUnavailable(f"the agent bridge isn't answering ({cause})"),
    start_failed=lambda cause, log: BridgeUnavailable(
        f"the agent bridge isn't answering ({cause}) — see {log}"
    ),
    busy=lambda _work: BridgeUnavailable("the agent bridge is working"),
)


def bridge_supervisor(settings: Settings) -> Supervisor[BridgeHealth]:
    return Supervisor(
        protocol=BRIDGE_PROTOCOL,
        argv=[sys.executable, "-P", "-m", "groundly_bridge"],
        env={"GROUNDLY_HOME": str(settings.home)},
        log_path=settings.home / "logs" / "bridge.log",
        idle_seconds=_IDLE_SECONDS,
    )


def _sandbox_address(client: httpx.AsyncClient) -> Address:
    return Address(
        url=str(client.base_url).rstrip("/"),
        token=client.headers["authorization"].removeprefix("Bearer "),
    )


def _ended(cause: str) -> BridgeEvent:
    """A failure Core saw itself. A long cause keeps both ends: the log's path comes last."""
    if len(cause) > _MAX_CAUSE:
        cause = f"{cause[:99]}…{cause[-100:]}"
    return BridgeEvent(seq=0, type="ended", outcome="failed", cause=cause)


class _Run:
    """A run the bridge accepted."""

    def __init__(self, client: httpx.AsyncClient, run_id: int) -> None:
        self._client = client
        self._path = f"/runs/{run_id}"

    async def events(self) -> AsyncIterator[BridgeEvent]:
        after = 0
        while True:
            try:
                response = await self._client.get(
                    f"{self._path}/events",
                    params={"after": after},
                    headers=inject_headers({}),
                    timeout=_EVENTS_TIMEOUT,
                )
                response.raise_for_status()
                events = BridgeEvents.model_validate_json(response.content).events
            except ValueError:
                await self._give_up()
                yield _ended(_UNREADABLE)
                return
            except (httpx.HTTPError, RuntimeError):  # RuntimeError: the client was closed
                await self._give_up()
                yield _ended(str(BridgeUnavailable()))
                return
            for event in events:
                yield event
                if event.type == "ended":
                    return
            after += len(events)

    async def stop(self, deadline: float = _REQUEST_DEADLINE) -> None:
        """A run that already ended is no error; a bridge that can't be told is."""
        await self._client.post(f"{self._path}/stop", headers=inject_headers({}), timeout=deadline)

    async def _give_up(self) -> None:
        """Stop a run Core can no longer follow, if the bridge can still hear it."""
        with contextlib.suppress(httpx.HTTPError, RuntimeError):
            await self.stop(_GIVE_UP_DEADLINE)


class _Unstarted:
    """A run that never started, told as one that ended at once."""

    def __init__(self, cause: str) -> None:
        self._cause = cause

    async def events(self) -> AsyncIterator[BridgeEvent]:
        yield _ended(self._cause)

    async def stop(self) -> None:
        pass


async def _start(client: httpx.AsyncClient, request: BridgeRunRequest) -> AgentRun:
    run = _Run(client, request.run_id)
    try:
        response = await client.post(
            "/runs",
            content=request.model_dump_json(),
            headers=inject_headers({"Content-Type": "application/json"}),
            timeout=_REQUEST_DEADLINE,
        )
    except httpx.HTTPError:
        with contextlib.suppress(httpx.HTTPError):
            await run.stop()  # it may have started all the same
        return _Unstarted(str(BridgeUnavailable()))
    if response.status_code == 202:
        return run
    try:
        detail = response.json()["detail"]
    except (ValueError, KeyError, TypeError):
        detail = None
    if not isinstance(detail, str):
        detail = f"the agent bridge refused the run (HTTP {response.status_code})"
    return _Unstarted(detail)


class HttpBridge:
    def __init__(self, bridge: ManagedService, sandbox: ManagedService, settings: Settings) -> None:
        self._bridge = bridge
        self._sandbox = sandbox
        self._core = f"http://127.0.0.1:{settings.port}/mcp"

    async def providers(self) -> list[Provider]:
        try:
            async with self._bridge.use("listing agents") as client:
                response = await client.get(
                    "/providers", headers=inject_headers({}), timeout=_REQUEST_DEADLINE
                )
            response.raise_for_status()
            return Providers.model_validate_json(response.content).providers
        except (httpx.HTTPError, ValueError):
            raise BridgeUnavailable() from None

    async def options(self, agent: str, deny: tuple[str, ...]) -> AgentOptions:
        """Both services stay in use for the whole reading."""
        work = f"reading {agent}'s models"
        try:
            async with self._sandbox.use(work) as sandbox, self._bridge.use(work) as bridge:
                request = OptionsRequest(sandbox=_sandbox_address(sandbox), deny=list(deny))
                response = await bridge.post(
                    f"/providers/{agent}/options",
                    content=request.model_dump_json(),
                    headers=inject_headers({"Content-Type": "application/json"}),
                    timeout=_OPTIONS_DEADLINE,
                )
            if response.status_code == 200:
                return AgentOptions.model_validate_json(response.content)
            detail = response.json()["detail"]
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            # A validation error quotes the agent's words: it goes no further.
            raise BridgeUnavailable() from None
        if not isinstance(detail, str):
            raise BridgeUnavailable()
        raise OptionsUnread(detail[:_MAX_CAUSE])

    async def usage(self, agent: str, deny: tuple[str, ...]) -> AgentUsage:
        """Both services stay in use for the whole reading."""
        work = f"reading {agent}'s limit"
        try:
            async with self._sandbox.use(work) as sandbox, self._bridge.use(work) as bridge:
                request = OptionsRequest(sandbox=_sandbox_address(sandbox), deny=list(deny))
                response = await bridge.post(
                    f"/providers/{agent}/usage",
                    content=request.model_dump_json(),
                    headers=inject_headers({"Content-Type": "application/json"}),
                    timeout=_USAGE_DEADLINE,
                )
            if response.status_code == 200:
                return AgentUsage.model_validate_json(response.content)
        except (BridgeUnavailable, SandboxUnavailable, httpx.HTTPError, ValueError):
            pass  # a validation error quotes the agent's words: it goes no further
        return AgentUsage()

    @contextlib.asynccontextmanager
    async def run(self, spec: RunSpec) -> AsyncIterator[AgentRun]:
        """Both services stay in use for the whole run, so neither idles out under it."""
        work = f"run {spec.scope.job_id}"
        async with contextlib.AsyncExitStack() as stack:
            try:
                sandbox = await stack.enter_async_context(self._sandbox.use(work))
                bridge = await stack.enter_async_context(self._bridge.use(work))
                run = await _start(bridge, self._request(spec, sandbox))
            except (BridgeUnavailable, SandboxUnavailable) as exc:
                run = _Unstarted(str(exc))
            yield run

    def _request(self, spec: RunSpec, sandbox: httpx.AsyncClient) -> BridgeRunRequest:
        # Validated as data: the model, not this code, names the skills there are.
        return BridgeRunRequest.model_validate(
            {
                "run_id": spec.scope.job_id,
                "agent": spec.agent,
                "skill": spec.skill,
                "prompt": spec.prompt,
                "tools": list(spec.tools),
                "core": Address(url=self._core, token=spec.token),
                "sandbox": _sandbox_address(sandbox),
                "deny": list(spec.deny),
                "model": spec.model,
                "effort": spec.effort,
            }
        )
