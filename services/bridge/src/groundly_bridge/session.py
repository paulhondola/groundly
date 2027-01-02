"""One run: launch the agent confined, speak ACP v2 to it, answer its permission requests and
turn what it does into neutral events.

What the agent writes is data. It reaches an event only as a tool name from the run's list, a
stop reason the protocol names, the capped summary or, in a cause, the model or effort the run
asked for, and no trace at all. A log takes it only as the name of a tool its profile lists, at a
violation."""

import asyncio
import contextlib
import json
import logging
from collections.abc import Callable, Coroutine, Sequence
from datetime import UTC, datetime
from typing import Any, Literal, TypeVar

import httpx
from acp.exceptions import RequestError
from acp.experimental import v2
from acp.experimental.v2 import schema
from groundly_contracts.acp import AgentUsage, BridgeEvent, BridgeRunRequest, Option
from groundly_contracts.sandbox import Launched, LaunchRequest, Output
from groundly_contracts.skills import skill_text
from groundly_contracts.usage import reached
from groundly_telemetry import inject_headers, traced

from groundly_bridge.forward import SocketFailed, forwarding
from groundly_bridge.profiles import AnySignIn, Failure, Launch, Profile, Talk
from groundly_bridge.signin import Checks, NotSignedIn
from groundly_bridge.usage import has_limit, pools_of

_log = logging.getLogger(__name__)
# The SDK logs a failed handler with its input, which is the agent's text.
logging.getLogger("acp").setLevel(logging.CRITICAL + 1)

_MAX_LINE = 1 << 20
_PREFIX = "mcp__groundly__"
_SUMMARY = 2000
_CAUSE = 200
_MODELS = 50  # offered models that are read
_NAME = 100
_STOPPED = "the agent stopped unexpectedly"
_NOT_ACP = "the agent sent something that is not ACP"
_NO_SANDBOX = "the sandbox did not answer"
_NO_MODE = "the agent did not accept the permission mode"
_LEFT_MODE = "the agent left the permission mode"
_NO_TOOLS = "Groundly's tools did not start in the agent — try again"
# The cause for each of the protocol's own stop reasons. The field is free text, so any other is
# the agent's writing.
_REASONS = {
    "cancelled": "the agent cancelled its turn",
    "max_tokens": "the agent ran out of tokens",
    "max_turn_requests": "the agent ran out of turns",
    "refusal": "the agent refused the task",
}
_FINAL = {"completed": "finished", "failed": "failed", "cancelled": "failed"}
_PROVIDER_FAILED = "the agent's request to its provider failed"
_T = TypeVar("_T")


async def settled(work: Coroutine[Any, Any, _T], event: asyncio.Event) -> asyncio.Task[_T]:
    """`work`'s finished task. It was cancelled if `event` came first."""
    task = asyncio.create_task(work)
    waiting = asyncio.create_task(event.wait())
    try:
        await asyncio.wait([task, waiting], return_when=asyncio.FIRST_COMPLETED)
    finally:
        task.cancel()  # nothing, when it has finished
        waiting.cancel()
        await asyncio.gather(task, waiting, return_exceptions=True)
    return task


class _Fault(Exception):
    """A run's end with a cause of the bridge's own wording."""


def _whole(text: str) -> str:
    """The agent's text as it can be sent on: the halves of a surrogate pair joined, a lone half
    replaced. An event refuses a half, and its error would quote the text."""
    return text.encode("utf-16", "surrogatepass").decode("utf-16", "replace")


def _failure(exc: RequestError) -> Failure:
    return Failure(exc.code, exc.data, str(exc))


def greeting(talk: Talk) -> dict[str, Any]:
    """What `initialize` is sent for that agent."""
    said: dict[str, Any] = {
        "protocol_version": 2,
        "info": schema.Implementation(name="groundly-bridge", version="2.0.0"),
    }
    if talk.capabilities:
        said["capabilities"] = talk.capabilities
    return said


def _mode(options):
    return next((o for o in options if o.config_id == "mode"), None)


def select_option(options, category: str) -> schema.SelectSessionConfigOption | None:
    """The first `select` option of that category."""
    return next(
        (
            o
            for o in options or []
            if isinstance(o, schema.SelectSessionConfigOption) and o.category == category
        ),
        None,
    )


def _listed(option: schema.SelectSessionConfigOption | None, limit: int) -> list[Option]:
    """An option's choices, groups flattened. `default` sets nothing, so it is not one."""
    found: dict[str, Option] = {}
    for entry in option.options if option else []:
        for choice in getattr(entry, "options", [entry]):
            value = choice.value
            # An id is sent back to the agent as it is, so one that can't be is left out.
            if value == "default" or not 0 < len(value) <= _NAME or _whole(value) != value:
                continue
            label = _whole(choice.name)[:_NAME]
            found.setdefault(value, Option(id=value, label=label if label.strip() else value))
    return list(found.values())[:limit]


def _holds(options, category: str, value: str) -> bool:
    option = select_option(options, category)
    return option is not None and option.current_value == value


def _cancelled() -> schema.RequestPermissionResponse:
    return schema.RequestPermissionResponse(
        outcome=schema.CancelledPermissionOutcome(outcome="cancelled")
    )


def _unasked() -> schema.CancelElicitationResponse:
    """The answer to a question for the student: nobody is there to read it."""
    return schema.CancelElicitationResponse(action="cancel")


class AgentTransport:
    """ACP's message transport over a sandbox's stdio routes. Unlike the SDK's, it does not skip
    a line it cannot read: that ends the run."""

    def __init__(self, sandbox: httpx.AsyncClient, sandbox_id: str) -> None:
        self._sandbox = sandbox
        self._url = f"/sandboxes/{sandbox_id}"
        self._buffer = ""
        self._lines: list[dict] = []
        self._next = 0
        self._over = False
        self._sending = asyncio.Lock()
        self.gone = asyncio.Event()  # nothing more will come
        self.fault: str | None = None
        self.version: int | None = None  # the protocol version the agent answered

    async def send(self, message: dict) -> None:
        line = json.dumps(message, separators=(",", ":")) + "\n"
        async with self._sending:
            try:
                r = await self._sandbox.post(
                    f"{self._url}/stdin", json={"data": line}, headers=inject_headers({})
                )
            except httpx.HTTPError as exc:
                self.fault = _NO_SANDBOX
                raise ConnectionError(_NO_SANDBOX) from exc
        if r.status_code != 204:
            raise ConnectionError("the agent has gone")

    async def receive(self) -> dict | None:
        while not self._lines and not self._over:
            await self._pull()
        if self._lines:
            return self._lines.pop(0)
        # What was already dispatched runs first, so a turn's end wins over the agent's exit.
        await asyncio.sleep(0)
        self.gone.set()
        return None

    async def close(self) -> None:
        pass

    async def _pull(self) -> None:
        try:
            r = await self._sandbox.get(
                f"{self._url}/stdout", params={"after": self._next}, headers=inject_headers({})
            )
            r.raise_for_status()
        except httpx.HTTPError:
            self.fault, self._over = _NO_SANDBOX, True
            return
        output = Output.model_validate_json(r.content)
        self._next = output.next
        # Only "\n" ends a line: JSON may hold other line separators inside a string.
        *lines, self._buffer = (self._buffer + output.data).split("\n")
        for line in lines:
            if not line.strip():
                continue
            if not self._accept(line):
                return
        if len(self._buffer) > _MAX_LINE:
            self.fault, self._over = _NOT_ACP, True
        elif output.exit_code is not None:
            self._over = True

    def _accept(self, line: str) -> bool:
        message = None
        if len(line.encode()) <= _MAX_LINE:
            with contextlib.suppress(ValueError, RecursionError):
                message = json.loads(line)
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
            self.fault, self._over = _NOT_ACP, True
            return False
        result = message.get("result")
        if self.version is None and isinstance(result, dict):
            version = result.get("protocolVersion")
            if isinstance(version, int) and 0 <= version <= 0xFFFF:
                self.version = version
        self._lines.append(message)
        return True


def cause_of(
    transport: AgentTransport,
    exc: Exception,
    checked: bool,
    refuse: Callable[[str], None],
    talk: Talk,
) -> str:
    """The sentence for what ended a talk with the agent. An agent of another protocol version
    is refused from then on."""
    if transport.version not in (None, 2):
        cause = f"the agent speaks ACP v{transport.version} — update {talk.adapter}"
        refuse(cause)
        return cause
    if transport.fault:
        return transport.fault
    # Never the error's message: the agent wrote it.
    if isinstance(exc, RequestError):
        return talk.cause(_failure(exc), checked) or "the agent refused a request"
    return _STOPPED


async def launch_agent(sandbox: httpx.AsyncClient, launch: Launch, deny: list[str]) -> Launched:
    # A sign-in check takes long enough for an update to finish: nothing untested may start.
    if launch.recheck and (cause := launch.recheck()):
        raise _Fault(cause)
    body = LaunchRequest(
        argv=list(launch.argv),
        env=launch.env,
        read=list(launch.read),
        write=list(launch.write),
        deny=deny,
        hosts=list(launch.hosts),
        links=launch.links,
    )
    try:
        r = await sandbox.post("/sandboxes", json=body.model_dump(), headers=inject_headers({}))
    except httpx.HTTPError as exc:
        raise _Fault(_NO_SANDBOX) from exc
    if r.status_code != 201:
        detail = None
        with contextlib.suppress(ValueError, AttributeError):
            detail = r.json().get("detail")
        raise _Fault(detail if isinstance(detail, str) else "the sandbox refused the launch")
    return Launched.model_validate_json(r.content)


async def delete_sandbox(sandbox: httpx.AsyncClient, launched: Launched) -> None:
    """Idempotent: a sandbox already gone answers 404."""
    with contextlib.suppress(httpx.HTTPError):
        await sandbox.delete(f"/sandboxes/{launched.id}", headers=inject_headers({}))


class Run:
    """A run and the ACP client its agent talks to. The first of the result, a stop and a
    violation decides the outcome. The handlers must not await: the SDK runs each in a task of
    its own, and only so do they act in the order the agent wrote."""

    def __init__(
        self,
        request: BridgeRunRequest,
        profile: Profile,
        launch: Launch,
        sandbox: httpx.AsyncClient,
        relay_argv: Sequence[str],
        stop_grace: float,
        refuse: Callable[[str], None],
        checks: Checks,
        usage_limit: float,
    ) -> None:
        self.request = request
        self.profile = profile
        self.launch = launch
        self.sandbox = sandbox
        self.relay_argv = relay_argv
        self.stop_grace = stop_grace
        self.refuse = refuse  # makes the agent unavailable, with a cause
        self.checks = checks
        self.usage_limit = usage_limit  # how long the question about the limit may take
        self.checked = launch.sign_in is not None
        self.events: list[BridgeEvent] = []
        self.changed = asyncio.Event()
        self.ended = False
        self._decided = asyncio.Event()
        self._outcome = ""
        self._cause: str | None = None
        self._violated = False
        self._session: str | None = None
        self._prompted = False
        self._idle = asyncio.Event()
        self._names: dict[str, str] = {}
        self._statuses: dict[str, str | None] = {}
        self._reported: dict[str, str] = {}  # a call's last reported state
        self._message: str | None = None
        self._summary = ""

    def _emit(self, type: Literal["started", "tool", "violation", "ended"], **fields: Any) -> None:
        self.events.append(BridgeEvent(seq=len(self.events) + 1, type=type, **fields))
        self.changed.set()
        self.changed = asyncio.Event()

    def _decide(self, outcome: str, cause: str | None = None) -> None:
        if not self._decided.is_set():
            self._outcome, self._cause = outcome, cause[:_CAUSE] if cause else None
            self._decided.set()

    def stop(self) -> None:
        self._decide("stopped")

    def kill(self) -> None:
        """Stop without waiting for the agent: the service is going."""
        self.stop_grace = 0
        self.stop()

    async def drive(self) -> None:
        with traced("run", run_id=self.request.run_id, agent=self.request.agent) as span:
            try:
                await self._run()
            except (_Fault, NotSignedIn) as exc:
                self._decide("failed", str(exc))
            except Exception as exc:  # noqa: BLE001 - every run ends with an event
                _log.error("run %s failed: %s", self.request.run_id, type(exc).__name__)
                self._decide("failed", "the bridge could not run the agent")
            finally:
                self._decide("stopped")
                span.set_attribute("groundly.outcome", self._outcome)
                span.set_attribute(
                    "groundly.isolation", "foreign_tool" if self._violated else "held"
                )
                self._emit(
                    "ended",
                    outcome=self._outcome,
                    cause=self._cause,
                    summary=_whole(self._summary) or None,
                )
                self.ended = True

    async def _check(self, sign_in: AnySignIn) -> None:
        """Wait for the sign-in check, or for the run to be stopped, which leaves a check that
        has started to finish."""
        check = await settled(self.checks.check(sign_in), self._decided)
        if not check.cancelled() and (refused := check.exception()):
            raise refused

    async def _run(self) -> None:
        async with self.sandbox:
            if self.launch.sign_in and not self._decided.is_set():
                await self._check(self.launch.sign_in)
            if self._decided.is_set():
                return
            # Not cut short by a stop: a launch that is under way has to be deleted.
            launched = await launch_agent(self.sandbox, self.launch, self.request.deny)
            try:
                if self._decided.is_set():
                    return
                try:
                    async with forwarding(launched.socket, self.request.core):
                        try:
                            await self._converse(launched)
                        finally:
                            await delete_sandbox(self.sandbox, launched)
                except SocketFailed as exc:
                    raise _Fault("the bridge could not open the run's socket") from exc
            finally:
                await delete_sandbox(self.sandbox, launched)

    async def _converse(self, launched: Launched) -> None:
        transport = AgentTransport(self.sandbox, launched.id)
        connection = v2.connect_to_agent(self, transport)
        talk = asyncio.create_task(self._talk(connection, transport, launched))
        try:
            await self._decided.wait()
            if self._outcome == "stopped" and self._prompted and self._session:
                await self._cancel(connection, self._session, talk)
        finally:
            talk.cancel()
            await asyncio.gather(talk, return_exceptions=True)
            await connection.close()

    async def _cancel(self, connection, session: str, talk: asyncio.Task) -> None:
        """Ask the agent to stop, and give it the grace to end its turn."""
        idle = asyncio.create_task(self._idle.wait())
        with contextlib.suppress(Exception):
            async with asyncio.timeout(self.stop_grace):
                await connection.cancel_session(session_id=session)
                await asyncio.wait([idle, talk], return_when=asyncio.FIRST_COMPLETED)
        idle.cancel()

    async def _talk(self, connection, transport: AgentTransport, launched: Launched) -> None:
        try:
            greeted = await connection.initialize(**greeting(self.profile.talk))
            page = self.request.core.url.removesuffix("/mcp")
            prompt = skill_text(self.request.skill).replace("http://127.0.0.1:8765", page)
            if advice := self.profile.talk.advice:
                prompt = f"{prompt}\n\n{advice}"
            session = await connection.new_session(
                cwd=launched.folder,
                mcp_servers=[
                    schema.StdioMcpServer(
                        type="stdio",
                        name="groundly",
                        command=self.relay_argv[0],
                        args=list(self.relay_argv[1:]),
                        env=[schema.EnvVariable(name="GROUNDLY_MCP_SOCKET", value=launched.socket)],
                    )
                ],
                system_prompt=schema.SystemPrompt(
                    mode="append",
                    content=[schema.TextContentBlock(type="text", text=prompt)],
                ),
                **self.profile.session_meta,
            )
            self._session = session.session_id
            # Before the choice is confirmed: nothing is awaited between that and the prompt.
            if has_limit(greeted):
                await self._refuse_at_limit(connection, session.config_options)
            await self._settle(connection, session.session_id, session.config_options)
            self._emit("started")
            # Set first: updates may arrive before the reply to the prompt.
            self._prompted = True
            await connection.prompt(
                session_id=session.session_id,
                prompt=[schema.TextContentBlock(type="text", text=self.request.prompt)],
            )
            await transport.gone.wait()
            self._decide("failed", transport.fault or _STOPPED)
        except _Fault as exc:
            self._decide("failed", str(exc))
        except Exception as exc:  # noqa: BLE001 - the SDK's errors have no common base
            cause = cause_of(transport, exc, self.checked, self.refuse, self.profile.talk)
            self._decide("failed", cause)

    async def _refuse_at_limit(self, connection, options) -> None:
        """Fail a run whose limit is reached. A limit that can't be read stops nothing."""
        try:
            async with asyncio.timeout(self.usage_limit):
                answer = await connection.quota_status()
            offered = _listed(select_option(options, "model"), _MODELS)
            pools = pools_of(answer, self.profile.talk, offered, datetime.now(UTC))
            usage = AgentUsage(pools=pools)
            refusal = reached(usage, self.profile.label, self.request.model)
        except Exception as exc:  # noqa: BLE001 - its text quotes the agent
            _log.warning("run %s: limit not read: %s", self.request.run_id, type(exc).__name__)
            return
        if refusal:
            raise _Fault(refusal)

    async def _settle(self, connection, session: str, options) -> None:
        """Set the model and the effort the run asks for, then the permission mode, last because
        a change of model may change it. The agent has to ask before each call, and no prompt is
        sent unless it confirms all of it: "no error" confirms nothing, as an adapter may take a
        name for another."""
        model, effort = self.request.model, self.request.effort
        label = self.profile.label
        no_model = f"{label} no longer offers {model.label} — choose another" if model else ""
        no_effort = f"{label} no longer offers the effort {effort} — choose another"

        async def choose(category: str, value: str, gone: str):
            """The options as the agent answers them."""
            if (option := select_option(options, category)) is None:
                raise _Fault(gone)
            return await self._set(connection, session, option.config_id, value, gone)

        if model:
            options = await choose("model", model.id, no_model)
            # Before the effort is looked up, so that a model replaced by one without efforts
            # fails by the model's name.
            if not _holds(options, "model", model.id):
                raise _Fault(no_model)
        if effort:
            options = await choose("thought_level", effort, no_effort)
        options = await self._set(connection, session, "mode", self.profile.talk.mode, _NO_MODE)
        if getattr(_mode(options), "current_value", None) != self.profile.talk.mode:
            raise _Fault(_NO_MODE)
        if model and not _holds(options, "model", model.id):
            raise _Fault(no_model)
        if effort and not _holds(options, "thought_level", effort):
            raise _Fault(no_effort)

    async def _set(self, connection, session: str, config_id: str, value: str, refused: str):
        try:
            answer = await connection.set_config_option(
                config_id=config_id, session_id=session, value=value, type="id"
            )
        except RequestError as exc:
            cause = self.profile.talk.cause(_failure(exc), self.checked)
            raise _Fault(cause or refused) from exc
        return answer.config_options

    # The ACP client.

    async def session_update(self, session_id: str, update, **kwargs) -> None:
        kind = getattr(update, "session_update", None)
        if kind == "tool_call_update":
            self._name(update)
            status = update.status if "status" in update.model_fields_set else None
            call = update.tool_call_id
            startup = self.profile.talk.startup
            if (
                startup
                and update.title == startup
                and status == "failed"
                and call not in self._names
            ):
                # A report, not a call: it is neither judged nor counted as unnamed.
                self._decide("failed", _NO_TOOLS)
                return
            self._statuses[call] = status or self._statuses.get(call)
            self._judge(call)
        elif kind == "config_option_update" and self._prompted:
            # Before the prompt the agent may still report the mode it started in.
            mode = _mode(update.config_options)
            if mode is not None and getattr(mode, "current_value", None) != self.profile.talk.mode:
                self._decide("failed", _LEFT_MODE)
        elif kind in ("agent_message_chunk", "agent_message"):
            self._said(kind, update)
        elif kind == "state_update" and getattr(update, "state", None) == "idle" and self._prompted:
            self._idle.set()
            # A call that was reported and never named cannot be shown to be on the list.
            if self._statuses.keys() - self._names.keys():
                self._violate("unnamed at idle")
            reason = update.stop_reason
            if reason == "end_turn":
                self._decide("completed")
            elif reason in _REASONS:
                self._decide("failed", _REASONS[reason])
            elif reason == "error" and (error := getattr(update, "error", None)) is not None:
                failure = Failure(error.code, error.data, error.message, update.field_meta)
                cause = self.profile.talk.cause(failure, self.checked)
                self._decide("failed", cause or _PROVIDER_FAILED)
            else:
                self._decide("failed", "the agent ended its turn without a known reason")

    async def request_permission(
        self, session_id: str, title: str, options, subject=None, **kwargs
    ) -> schema.RequestPermissionResponse:
        if not isinstance(subject, schema.ToolCallPermissionSubjectVariant):
            self._violate("permission")
            return _cancelled()
        call = subject.tool_call.tool_call_id
        self._name(subject.tool_call)
        if not self._allowed(self._names.get(call)):
            self._violate("permission", self._names.get(call))
            return _cancelled()
        if call in self._statuses:
            self._judge(call)
        once = next((o for o in options if o.kind == "allow_once"), None)
        if once is None or self._decided.is_set():
            return _cancelled()
        return schema.RequestPermissionResponse(
            outcome=schema.SelectedPermissionOutcomeVariant(
                outcome="selected", option_id=once.option_id
            )
        )

    async def create_elicitation(self, message: str, mode: str, **kwargs):
        return _unasked()

    def _name(self, call) -> None:
        if (name := self.profile.talk.call_name(call)) is not None:
            self._names[call.tool_call_id] = name

    def _allowed(self, name: str | None) -> bool:
        return (
            name is not None
            and name.startswith(_PREFIX)
            and name.removeprefix(_PREFIX) in self.request.tools
        )

    def _judge(self, call: str) -> None:
        if (name := self._names.get(call)) is None:
            return
        if not self._allowed(name):
            self._violate("update", name)
            return
        if self._decided.is_set():
            return
        tool = name.removeprefix(_PREFIX)
        if call not in self._reported:
            self._reported[call] = "started"
            self._emit("tool", tool=tool, state="started")
        state = _FINAL.get(self._statuses.get(call) or "")
        if state and self._reported[call] == "started":
            self._reported[call] = state
            self._emit("tool", tool=tool, state=state)

    def _violate(self, path: str, name: str | None = None) -> None:
        if not self._violated and not self.ended:
            self._violated = True
            known = name if name in self.profile.talk.tools else "other"
            _log.warning("run %s violated: %s, tool %s", self.request.run_id, path, known)
            self._emit("violation", code="foreign_tool")
        self._decide("violated", "the agent reached for a tool this run does not allow")

    def _said(self, kind: str, update) -> None:
        """Keep the last message the agent wrote, up to the summary's length."""
        if kind == "agent_message" and "content" not in update.model_fields_set:
            return
        content = update.content
        blocks = content if isinstance(content, list) else [content]
        text = "".join(b.text for b in blocks if isinstance(b, schema.TextContentBlock))
        if kind == "agent_message_chunk" and update.message_id == self._message:
            text = self._summary + text
        self._message = update.message_id
        self._summary = text[:_SUMMARY]
