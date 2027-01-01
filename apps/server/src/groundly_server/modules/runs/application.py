"""Ask for a run, carry it out, and hold every message its agent sends to the run's scope.

A run's token lives in memory only, for as long as the run, and is in no message or error."""

import asyncio
import contextlib
import logging
import secrets
import threading
from collections import deque
from collections.abc import Awaitable, Callable, Iterator
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Generic, TypeVar

from groundly_contracts.acp import AgentOptions, AgentUsage, Flow, Option, Provider, ToolState
from groundly_contracts.api import GateWrites, QuestionResult, ReviewsRecorded, TreeResult
from groundly_contracts.usage import reached
from mediary import Next, behavior
from mediary.cqrs import Command, Query, command, query
from mediary.cqrs import event as notification

from groundly_server.infra.withdrawal import withdrawn
from groundly_server.modules.grounding import GetTopic, GetTopics, SubmitQuestions, SubmitTree
from groundly_server.modules.jobs import Job, RunOutcome
from groundly_server.modules.practice import GetAnswersToReview, GetProgress, ReviewAnswers
from groundly_server.modules.retrieval import (
    GetHeadings,
    GetPage,
    InvalidCitation,
    Search,
    parse_citation_uri,
)
from groundly_server.modules.runs.domain import (
    AGENT,
    SKILLS,
    TOOLS,
    ChoiceNotOffered,
    InvalidRunRequest,
    LimitReached,
    NoAgent,
    NotEligible,
    OutsideRunScope,
    RunScope,
    RunTokenRefused,
    RunTopic,
    UnknownRunTopic,
    check_room,
    prompt,
)
from groundly_server.modules.runs.ports import (
    AgentRun,
    Agents,
    RunFeed,
    RunJobs,
    RunSpec,
    SandboxSupport,
    SubjectFacts,
)
from groundly_server.modules.subjects import (
    Outline,
    SourcesFileInvalid,
    SubjectName,
    SubjectNotFound,
)

log = logging.getLogger(__name__)

# The token of the request being dispatched; the MCP host sets it.
run_token: ContextVar[str | None] = ContextVar("run_token", default=None)

# The messages each MCP tool dispatches.
_DISPATCHES: dict[str, tuple[type, ...]] = {
    "outline": (Outline, GetTopics, GetHeadings),
    "search": (Search,),
    "get_page": (GetPage,),
    "submit_tree": (SubmitTree,),
    "topic": (GetTopic,),
    "progress": (GetProgress,),
    "submit_questions": (SubmitQuestions,),
    "answers_to_review": (GetAnswersToReview,),
    "review_answers": (ReviewAnswers,),
}
_GATES = (SubmitTree, SubmitQuestions, ReviewAnswers)
_STEPS_KEPT, _RUNS_KEPT = 50, 10
_SETTLE_SECONDS = 5.0
_LEFT_RULES = "the agent left its sandbox rules"
# How long a click waits for the limit, and how long a reading of it counts.
_LIMIT_WAIT = 10.0
_USAGE_HELD = timedelta(seconds=60)

T = TypeVar("T")


@dataclass
class _Grant:
    scope: RunScope
    writes: dict[str, int] = field(default_factory=lambda: GateWrites().model_dump())
    isolation: str = "held"
    revoked: bool = False
    in_flight: int = 0
    violated: asyncio.Event = field(default_factory=asyncio.Event)
    # One event per gate call in flight; setting it forbids that call to commit.
    gates: set[threading.Event] = field(default_factory=set)
    idle: asyncio.Event = field(default_factory=asyncio.Event)

    def __post_init__(self) -> None:
        self.idle.set()


class RunTokens:
    """The tokens of the working runs, one instance per Core. A revoked token keeps its counts
    until it is forgotten."""

    def __init__(self) -> None:
        self._grants: dict[str, _Grant] = {}
        self._calls: set[asyncio.Task[object]] = set()

    def issue(self, scope: RunScope) -> str:
        token = secrets.token_urlsafe(32)
        self._grants[token] = _Grant(scope)
        return token

    def _live(self, token: str) -> _Grant:
        grant = self._grants.get(token)
        if grant is None or grant.revoked:
            raise RunTokenRefused()
        return grant

    def resolve(self, token: str) -> RunScope:
        return self._live(token).scope

    def tools(self, token: str) -> tuple[str, ...]:
        return TOOLS[self._live(token).scope.flow]

    def revoke(self, token: str) -> None:
        if grant := self._grants.get(token):
            grant.revoked = True

    def violate(self, token: str, code: str) -> None:
        """The first code stands."""
        if grant := self._grants.get(token):
            grant.revoked = True
            if grant.isolation == "held":
                grant.isolation = code
            grant.violated.set()

    def violated(self, token: str) -> asyncio.Event:
        return self._grants[token].violated

    def isolation(self, token: str) -> str:
        return self._grants[token].isolation

    def writes(self, token: str) -> dict[str, int]:
        return dict(self._grants[token].writes)

    def count(self, token: str, name: str, n: int) -> None:
        if grant := self._grants.get(token):
            grant.writes[name] += n

    @contextlib.contextmanager
    def flight(self, token: str, gate: threading.Event | None = None) -> Iterator[None]:
        """A message is being handled under the token; `gate` is a gate call's own event."""
        grant = self._grants[token]
        grant.in_flight += 1
        grant.idle.clear()
        if gate is not None:
            grant.gates.add(gate)
        try:
            yield
        finally:
            if gate is not None:
                grant.gates.discard(gate)
            grant.in_flight -= 1
            if not grant.in_flight:
                grant.idle.set()

    def keep(self, call: "asyncio.Task[object]") -> None:
        """Hold a call that may outlive its caller until it ends; its error is its caller's."""
        self._calls.add(call)
        call.add_done_callback(self._calls.discard)
        call.add_done_callback(lambda done: done.cancelled() or done.exception())

    def withdraw(self, token: str) -> None:
        """Forbid the gate calls still in flight to commit."""
        if grant := self._grants.get(token):
            for gate in grant.gates:
                gate.set()

    async def settled(self, token: str) -> None:
        if grant := self._grants.get(token):
            await grant.idle.wait()

    def so_far(self, job_id: int) -> tuple[dict[str, int], str] | None:
        for grant in self._grants.values():
            if grant.scope.job_id == job_id:
                return dict(grant.writes), grant.isolation
        return None

    def forget(self, token: str) -> None:
        self._grants.pop(token, None)


def _allows(scope: RunScope, message: object) -> bool:
    if not any(isinstance(message, kind) for t in TOOLS[scope.flow] for kind in _DISPATCHES[t]):
        return False
    if isinstance(message, GetPage):
        try:
            return parse_citation_uri(message.uri).subject == scope.subject
        except InvalidCitation:
            return True  # its handler refuses it
    return getattr(message, "subject", None) == scope.subject


@behavior(order=-900, kinds={"command", "query"})
class RunScopeBehavior:
    """Under a run's token, only the flow's messages for the run's subject pass, and gate writes
    are counted. Only the message a tool sent is checked: what its handler sends or schedules
    carries no token."""

    def __init__(self, tokens: RunTokens) -> None:
        self._tokens = tokens

    async def handle(self, message: object, next: Next[object]) -> object:
        token = run_token.get()
        if token is None:
            return await next()
        scope = self._tokens.resolve(token)
        with self._tokens.flight(token):
            if isinstance(message, GetRunScope):
                return await next()
            if not _allows(scope, message):
                self._tokens.violate(token, "outside_scope")
                raise OutsideRunScope()
            reset = run_token.set(None)
            try:
                if isinstance(message, _GATES):
                    return await self._gate(token, next)
                return await next()
            finally:
                run_token.reset(reset)

    async def _gate(self, token: str, next: Next[object]) -> object:
        """A gate call runs in a task of its own, so that a caller who gives up, as a stopped
        agent does, cannot lose the count of a write already committed. Giving up still stops a
        commit that has not happened."""
        given_up = threading.Event()

        async def call() -> object:
            withdrawn.set(given_up)
            with self._tokens.flight(token, given_up):
                result = await next()
                self._count(token, result)
                return result

        task = asyncio.create_task(call())
        self._tokens.keep(task)
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            given_up.set()
            raise

    def _count(self, token: str, result: object) -> None:
        match result:
            case TreeResult(accepted=True):
                self._tokens.count(token, "maps", 1)
            case QuestionResult(accepted=accepted, rejected=rejected):
                self._tokens.count(token, "questions", len(accepted))
                # A call refused as a whole has one entry with no index: not a question.
                self._tokens.count(token, "rejected", sum(r.index is not None for r in rejected))
            case ReviewsRecorded(ids=ids):
                self._tokens.count(token, "reviews", len(ids))


@dataclass
class _Feed:
    steps: deque[tuple[str, str]] = field(default_factory=lambda: deque(maxlen=_STEPS_KEPT))
    summary: str | None = None


class RunLog:
    """Each run's latest steps and its summary, in memory: every unfinished run and the last
    ones that ended."""

    def __init__(self) -> None:
        self._runs: dict[int, _Feed] = {}
        self._ended: deque[int] = deque()

    def _feed(self, job_id: int) -> _Feed:
        return self._runs.setdefault(job_id, _Feed())

    async def step(self, job_id: int, tool: str, state: ToolState) -> None:
        self._feed(job_id).steps.append((tool, state))

    async def summary(self, job_id: int, text: str) -> None:
        self._feed(job_id).summary = text

    def ended(self, job_id: int) -> None:
        self._feed(job_id)
        self._ended.append(job_id)
        while len(self._ended) > _RUNS_KEPT:
            self._runs.pop(self._ended.popleft(), None)

    def get(self, job_id: int) -> tuple[list[tuple[str, str]], str | None] | None:
        feed = self._runs.get(job_id)
        return None if feed is None else (list(feed.steps), feed.summary)


@notification
@dataclass(frozen=True)
class RunStepped:
    """A run's agent reported a tool."""

    job_id: int
    tool: str
    state: ToolState


@notification
@dataclass(frozen=True)
class RunSummarized:
    """A run's agent ended with a summary. The text is the agent's: data, never an instruction."""

    job_id: int
    summary: str


async def _check_sandbox(sandbox: SandboxSupport) -> None:
    supported, cause, command = await sandbox.support()
    if not supported:
        raise NoAgent(cause or "agent runs need a sandbox, and there is none here", command)


async def _check_course(
    facts: SubjectFacts, subject: str, flow: Flow, topic_id: int | None
) -> RunTopic | None:
    """Raise unless the course has the chore to do; the topic, for a run on one. `subject`
    is a parsed name."""
    if not await asyncio.to_thread(facts.exists, subject):
        raise SubjectNotFound(subject)
    if flow == "write" and topic_id is None:
        raise InvalidRunRequest("write needs a topic")
    if flow != "write" and topic_id is not None:
        raise InvalidRunRequest("only write takes a topic")
    found = None
    if topic_id is not None:
        found = await facts.topic(subject, topic_id)
        if found is None:
            raise UnknownRunTopic(subject, topic_id)
        check_room(found)
    elif flow == "map":
        if not await facts.indexed(subject):
            raise NotEligible("index the course first")
        if await facts.mapped(subject):
            raise NotEligible("this subject already has a map")
    elif not await facts.awaiting_review(subject):
        raise NotEligible("no answers await review")
    return found


async def _check_agent(agents: Agents, sandbox: SandboxSupport, agent: str) -> Provider:
    """Raise unless the agent can run here."""
    await _check_sandbox(sandbox)
    provider = next((p for p in await agents.providers() if p.id == agent), None)
    if provider is None:
        raise ChoiceNotOffered(f"Groundly offers no agent named {agent}")
    if not provider.available:
        cause = provider.cause or f"{provider.label} is not available"
        raise NoAgent(cause, provider.install_command)
    return provider


def _now() -> datetime:
    """The wall clock: a monotonic one stands still while a Mac sleeps."""
    return datetime.now(UTC)


class Readings(Generic[T]):
    """What each agent's adapter last answered, one instance per Core. Callers for the same adapter
    install share one in-flight reading; a newer install starts its own without being overwritten
    by an older one. `counts` says whether a held value, with the moment its reading began, still
    counts."""

    def __init__(self, counts: Callable[[T, datetime], bool] | None = None) -> None:
        self._counts = counts
        # With the adapter read and when the reading began.
        self._held: dict[str, tuple[str | None, T, datetime]] = {}
        self._reading: dict[str, tuple[str | None, asyncio.Task[T]]] = {}
        self._tasks: set[asyncio.Task[T]] = set()

    async def get(
        self, provider: Provider, read: Callable[[], Awaitable[T]], refresh: bool = False
    ) -> T:
        agent = provider.id
        reading = self._reading.get(agent)
        if reading is not None and reading[0] == provider.install:
            task = reading[1]
        else:
            held = self._held.get(agent)
            if (
                held
                and not refresh
                and held[0] == provider.install
                and (self._counts is None or self._counts(held[1], held[2]))
            ):
                return held[1]
            self._held.pop(agent, None)
            task = asyncio.create_task(self._read(agent, provider.install, read))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)
            # Retrieved even if everyone left: asyncio would log it with the agent's words.
            task.add_done_callback(lambda done: done.cancelled() or done.exception())
            self._reading[agent] = provider.install, task
        # Not awaited itself: a caller who leaves must not cancel the others' reading.
        await asyncio.wait([task])
        return task.result()

    async def _read(self, agent: str, install: str | None, read: Callable[[], Awaitable[T]]) -> T:
        current = (install, asyncio.current_task())
        began = _now()
        try:
            found = await read()
            if self._reading.get(agent) == current:
                self._held[agent] = install, found, began
            return found
        finally:
            if self._reading.get(agent) == current:
                del self._reading[agent]

    def drop(self, agent: str) -> None:
        self._held.pop(agent, None)


class OptionLists(Readings[AgentOptions]):
    """Each agent's models: a list counts until a refresh or a new adapter."""

    def __init__(self) -> None:
        super().__init__()


def _usage_counts(usage: AgentUsage, began: datetime) -> bool:
    """For a minute, unless the clock went back or a limit has reset meanwhile."""
    now = _now()
    return timedelta(0) <= now - began < _USAGE_HELD and all(
        meter.resets_at is None or meter.resets_at > now
        for pool in usage.pools
        for meter in pool.meters
    )


class UsageReadings(Readings[AgentUsage]):
    """Each agent's limit."""

    def __init__(self) -> None:
        super().__init__(_usage_counts)


async def _options(
    lists: OptionLists,
    agents: Agents,
    facts: SubjectFacts,
    provider: Provider,
    refresh: bool = False,
) -> AgentOptions:
    async def read() -> AgentOptions:
        deny = tuple(await asyncio.to_thread(facts.closed_paths))
        return await agents.options(provider.id, deny)

    return await lists.get(provider, read, refresh)


async def _usage(
    readings: UsageReadings, agents: Agents, facts: SubjectFacts, provider: Provider
) -> AgentUsage:
    """The agent's limit; one without pools if it can't be read."""

    async def read() -> AgentUsage:
        deny = tuple(await asyncio.to_thread(facts.closed_paths))
        return await agents.usage(provider.id, deny)

    try:
        return await readings.get(provider, read)
    except (SourcesFileInvalid, OSError):
        # No agent starts without the closed folders, and nothing is held: a run says why.
        return AgentUsage()


def _chosen(options: AgentOptions, label: str, model: str | None, effort: str | None) -> str | None:
    """Raise unless the list has the choice; the chosen model's label."""
    efforts, name = options.efforts, None
    if model is not None:
        found = next((m for m in options.models if m.id == model), None)
        if found is None:
            raise ChoiceNotOffered(f"{label} does not offer the model {model}")
        efforts, name = found.efforts, found.label
    if effort is not None and all(e.id != effort for e in efforts):
        raise ChoiceNotOffered(f"{label} does not offer the effort {effort} for this model")
    return name


@command
@dataclass(frozen=True)
class RequestRun(Command[Job]):
    subject: str
    flow: Flow
    topic_id: int | None
    agent: str = AGENT
    model: str | None = None  # None leaves the agent's default, as for the effort
    effort: str | None = None


class RequestRunHandler:
    def __init__(
        self,
        jobs: RunJobs,
        facts: SubjectFacts,
        agents: Agents,
        sandbox: SandboxSupport,
        lists: OptionLists,
        readings: UsageReadings,
    ) -> None:
        self._jobs = jobs
        self._facts = facts
        self._agents = agents
        self._sandbox = sandbox
        self._lists = lists
        self._readings = readings

    async def handle(self, cmd: RequestRun) -> Job:
        """The subject's admission is held only to read the course: the agent service may be
        slow to start, and nothing of the subject waits for it. A course replaced meanwhile
        is refused: its topic ids name other topics."""
        subject = SubjectName.parse(cmd.subject)
        async with self._jobs.admission(subject):
            await _check_course(self._facts, subject, cmd.flow, cmd.topic_id)
            created = await asyncio.to_thread(self._facts.created, subject)
        provider = await _check_agent(self._agents, self._sandbox, cmd.agent)
        label = None
        if cmd.model is not None or cmd.effort is not None:
            options = await _options(self._lists, self._agents, self._facts, provider)
            label = _chosen(options, provider.label, cmd.model, cmd.effort)
        try:
            # Giving up leaves the reading to go on: others may be waiting for it.
            usage = await asyncio.wait_for(
                _usage(self._readings, self._agents, self._facts, provider), _LIMIT_WAIT
            )
        except TimeoutError:
            usage = AgentUsage()
        chosen = Option(id=cmd.model, label=label) if cmd.model and label else None
        if sentence := reached(usage, provider.label, chosen):
            raise LimitReached(sentence)
        async with self._jobs.admission(subject):
            await _check_course(self._facts, subject, cmd.flow, cmd.topic_id)
            if await asyncio.to_thread(self._facts.created, subject) != created:
                raise NotEligible(
                    "the course was replaced or changed while the agent started; try again"
                )
            return await self._jobs.enqueue_run(
                subject,
                cmd.flow,
                cmd.topic_id,
                cmd.agent,
                model=cmd.model,
                model_label=label,
                effort=cmd.effort,
            )


@command
@dataclass(frozen=True)
class StartRun(Command[RunOutcome]):
    """Carry out a queued run; setting `cancel` stops its agent. Core's own: no host sends it."""

    job_id: int
    subject: str
    flow: Flow
    topic_id: int | None
    agent: str
    model: Option | None
    effort: str | None
    cancel: asyncio.Event


@dataclass
class _End:
    """How the agent's run ended, as far as it said."""

    outcome: str | None = None
    cause: str | None = None
    broke: bool = False  # the agent service raised
    started: bool = False  # the agent confirmed its choice and was given the prompt


class StartRunHandler:
    def __init__(
        self,
        facts: SubjectFacts,
        agents: Agents,
        sandbox: SandboxSupport,
        tokens: RunTokens,
        feed: RunFeed,
        log: RunLog,
        lists: OptionLists,
    ) -> None:
        self._facts = facts
        self._agents = agents
        self._sandbox = sandbox
        self._tokens = tokens
        self._feed = feed
        self._log = log
        self._lists = lists

    async def handle(self, cmd: StartRun) -> RunOutcome:
        try:
            try:
                subject = SubjectName.parse(cmd.subject)
                topic = await _check_course(self._facts, subject, cmd.flow, cmd.topic_id)
                await _check_agent(self._agents, self._sandbox, cmd.agent)
            except (
                SubjectNotFound,
                InvalidRunRequest,
                UnknownRunTopic,
                NotEligible,
                NoAgent,
                ChoiceNotOffered,
            ) as exc:
                if cmd.model or cmd.effort:
                    self._lists.drop(cmd.agent)
                return RunOutcome("failed", str(exc), GateWrites().model_dump(), "held")
            deny = tuple(await asyncio.to_thread(self._facts.closed_paths))
            scope = RunScope(cmd.job_id, subject, cmd.flow)
            token = self._tokens.issue(scope)
            try:
                spec = RunSpec(
                    scope,
                    cmd.agent,
                    SKILLS[cmd.flow],
                    prompt(
                        cmd.flow,
                        subject,
                        None if topic is None else topic.id,
                        topic is not None and topic.big,
                    ),
                    TOOLS[cmd.flow],
                    token,
                    deny,
                    cmd.model,
                    cmd.effort,
                )
                return await self._run(spec, cmd.cancel)
            finally:
                self._tokens.revoke(token)
                self._tokens.forget(token)
        finally:
            self._log.ended(cmd.job_id)

    async def _run(self, spec: RunSpec, cancel: asyncio.Event) -> RunOutcome:
        """The outcome, counted after the token is revoked and its gate calls have returned."""
        token, end = spec.token, _End()
        try:
            await self._follow(spec, cancel, end)
        except Exception as exc:  # noqa: BLE001 - every break is a failed run with its counts
            # The message may quote the agent's text, which is never stored or logged.
            log.warning("run %s broke off: %s", spec.scope.job_id, type(exc).__name__)
            end.broke = True
        self._tokens.revoke(token)
        try:
            await asyncio.wait_for(self._tokens.settled(token), _SETTLE_SECONDS)
        except TimeoutError:
            self._tokens.withdraw(token)  # nothing may be stored once it is counted
        isolation = self._tokens.isolation(token)
        error: str | None = None
        state = "failed"
        if isolation != "held":
            error = _LEFT_RULES
        elif end.outcome == "completed":
            state = "succeeded"
        elif end.outcome == "stopped" and cancel.is_set():
            state = "cancelled"
        elif end.outcome is not None:
            error = end.cause or "the agent failed"
        elif end.broke:
            error = "the agent service failed before the run finished"
        else:
            error = "the agent run ended without a result"
        if state == "failed" and not end.started and (spec.model or spec.effort):
            self._lists.drop(spec.agent)  # it may hold a choice the agent has withdrawn
        return RunOutcome(state, error, self._tokens.writes(token), isolation)

    async def _follow(self, spec: RunSpec, cancel: asyncio.Event, end: _End) -> None:
        """Forward the run's events until it ends, stopping the agent on a cancel or a
        violation."""
        async with self._agents.run(spec) as agent:
            events = asyncio.create_task(self._forward(spec, agent, end))
            stop = asyncio.create_task(
                self._stop_when(agent, cancel, self._tokens.violated(spec.token))
            )
            try:
                await asyncio.wait({events, stop}, return_when=asyncio.FIRST_COMPLETED)
                if not events.done():
                    stop.result()  # a stop that failed ends the wait
                await events
            finally:
                events.cancel()
                stop.cancel()
                await asyncio.gather(events, stop, return_exceptions=True)
                if end.outcome is None:
                    self._tokens.revoke(spec.token)
                    with contextlib.suppress(Exception):
                        await agent.stop()

    async def _forward(self, spec: RunSpec, agent: AgentRun, end: _End) -> None:
        job_id = spec.scope.job_id
        async for event in agent.events():
            if event.type == "started":
                end.started = True
            elif event.type == "tool" and event.tool and event.state:
                await self._feed.step(job_id, event.tool, event.state)
            elif event.type == "violation":
                self._tokens.violate(spec.token, event.code or "foreign_tool")
            elif event.type == "ended":
                end.outcome, end.cause = event.outcome or "failed", event.cause
                if event.outcome == "violated":
                    self._tokens.violate(spec.token, "foreign_tool")
                # A write run's last message can hold an answer key, and no test came first.
                if event.summary and spec.scope.flow != "write":
                    await self._feed.summary(job_id, event.summary)

    @staticmethod
    async def _stop_when(agent: AgentRun, *signals: asyncio.Event) -> None:
        waits = [asyncio.create_task(s.wait()) for s in signals]
        try:
            await asyncio.wait(waits, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for wait in waits:
                wait.cancel()
        await agent.stop()


@query
@dataclass(frozen=True)
class ListAgents(Query[list[Provider]]):
    pass


class ListAgentsHandler:
    def __init__(self, agents: Agents, sandbox: SandboxSupport) -> None:
        self._agents = agents
        self._sandbox = sandbox

    async def handle(self, _query: ListAgents) -> list[Provider]:
        """Without a sandbox no agent is available, whatever is installed."""
        try:
            await _check_sandbox(self._sandbox)
        except NoAgent as exc:
            unavailable = {
                "available": False,
                "cause": str(exc),
                "install_command": exc.install_command,
            }
            return [p.model_copy(update=unavailable) for p in await self._agents.providers()]
        return await self._agents.providers()


@query
@dataclass(frozen=True)
class GetRunScope(Query[RunScope | None]):
    """The scope of the current request's token; None for a request without one."""


class GetRunScopeHandler:
    def __init__(self, tokens: RunTokens) -> None:
        self._tokens = tokens

    async def handle(self, _query: GetRunScope) -> RunScope | None:
        token = run_token.get()
        return None if token is None else self._tokens.resolve(token)


@query
@dataclass(frozen=True)
class GetRunLog(Query[tuple[list[tuple[str, str]], str | None] | None]):
    """A run's steps and summary; None when Core holds neither."""

    job_id: int


class GetRunLogHandler:
    def __init__(self, log: RunLog) -> None:
        self._log = log

    async def handle(self, q: GetRunLog) -> tuple[list[tuple[str, str]], str | None] | None:
        return self._log.get(q.job_id)


@query
@dataclass(frozen=True)
class GetAgentOptions(Query[AgentOptions]):
    """The models and efforts an agent offers: the held list, unless `refresh`."""

    agent: str
    refresh: bool


class GetAgentOptionsHandler:
    def __init__(
        self, agents: Agents, sandbox: SandboxSupport, facts: SubjectFacts, lists: OptionLists
    ) -> None:
        self._agents = agents
        self._sandbox = sandbox
        self._facts = facts
        self._lists = lists

    async def handle(self, q: GetAgentOptions) -> AgentOptions:
        provider = await _check_agent(self._agents, self._sandbox, q.agent)
        return await _options(self._lists, self._agents, self._facts, provider, q.refresh)


@query
@dataclass(frozen=True)
class GetAgentUsage(Query[AgentUsage]):
    """An agent's limit: the held reading, if it still counts."""

    agent: str


class GetAgentUsageHandler:
    def __init__(
        self,
        agents: Agents,
        sandbox: SandboxSupport,
        facts: SubjectFacts,
        readings: UsageReadings,
    ) -> None:
        self._agents = agents
        self._sandbox = sandbox
        self._facts = facts
        self._readings = readings

    async def handle(self, q: GetAgentUsage) -> AgentUsage:
        provider = await _check_agent(self._agents, self._sandbox, q.agent)
        return await _usage(self._readings, self._agents, self._facts, provider)
